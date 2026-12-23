"""Verified lossless Terrarium rasters and highest-declared-resolution sampling."""

import io
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar

import numpy as np
from PIL import Image

from .tiles import MERCATOR_LATITUDE_LIMIT, mercator_samples, receipt_bytes, tile_tuple

DETAIL_FEATHER_FRACTION = 1 / 32
SAMPLE_BLOCK = 65_536
COMPUTE_BLOCK = 4 * SAMPLE_BLOCK
terrarium_kernel = ContextVar("terrarium_kernel", default=None)
_recent_rasters = ContextVar("recent_rasters", default=None)


@contextmanager
def shared_terrain_rasters():
    """Share immutable samples across independent DEMs during one scene build."""
    token = _recent_rasters.set(OrderedDict())
    try:
        yield
    finally:
        _recent_rasters.reset(token)


def _verified_raster(receipt):
    # Even a cache hit must check the current file against its own receipt.
    data = receipt_bytes(receipt)
    recent = _recent_rasters.get()
    if recent is None:
        return decode_terrarium(data)
    key = receipt["sha256"]
    if key not in recent:
        recent[key] = decode_terrarium(data)
        # At most 16 ordinary 512² tiles or four maximum-size tiles.
        while len(recent) > 16 or sum(a.nbytes for a in recent.values()) > 16 << 20:
            recent.popitem(last=False)
    else:
        recent.move_to_end(key)
    return recent[key].view()


def dem_longitude(longitude):
    wrapped = np.where(longitude >= 180.0, longitude - 360.0, longitude)
    wrapped = np.where(wrapped < -180.0, wrapped + 360.0, wrapped)
    return np.clip(wrapped, np.nextafter(-180.0, 0.0), np.nextafter(180.0, 0.0))


def decode_terrarium(data):
    if not 12 <= len(data) <= 16 * 1024**2:
        raise ValueError("bounded complete Terrarium WebP payload required")
    data = bytes(data)
    if (
        data[:4] != b"RIFF"
        or data[8:12] != b"WEBP"
        or int.from_bytes(data[4:8], "little") + 8 != len(data)
    ):
        raise ValueError("one complete RIFF WebP container required")
    position, chunks = 12, []
    while position + 8 <= len(data):
        size = int.from_bytes(data[position + 4 : position + 8], "little")
        chunks.append(data[position : position + 4])
        position += 8 + size + (size & 1)
    if (
        position != len(data)
        or chunks.count(b"VP8L") != 1
        or any(c in chunks for c in (b"VP8 ", b"ALPH", b"ANIM", b"ANMF"))
    ):
        raise ValueError("opaque nonanimated lossless WebP required")
    with Image.open(io.BytesIO(data)) as image:
        if (
            image.format != "WEBP"
            or image.mode != "RGB"
            or image.n_frames != 1
            or not all(2 <= n <= 1024 for n in image.size)
        ):
            raise ValueError("bounded opaque RGB Terrarium raster required")
        pixels = np.asarray(image)
    # A Terrarium sample is a 24-bit integer scaled by 2**-8. Binary32
    # stores every code exactly. Only interpolation needs double precision.
    height = np.multiply(pixels[..., 0], 256, dtype=np.float32)
    height += pixels[..., 1]
    height += np.multiply(pixels[..., 2], 1 / 256, dtype=np.float32)
    height -= 32768
    if np.any((height < -11500) | (height > 9500)):
        raise ValueError("Terrarium height lies outside the declared Earth domain")
    return np.frombuffer(height.tobytes(), dtype=np.float32).reshape(height.shape)


def _tile_groups(east, south, side, tiles):
    """Match small tile sets directly and sort larger ones by tile key."""
    keys = east.astype(np.int64)
    keys *= side
    keys += south.astype(np.int64)
    if np.all(keys == keys[0]):
        yield divmod(int(keys[0]), side), slice(None)
        return
    if len(tiles) <= 12:
        # Local pyramids often supply only a few cells per level. Leave
        # missing cells for the coarser resolution without sorting them.
        for x, y in tiles:
            rows = np.flatnonzero(keys == x * side + y)
            if len(rows):
                yield (x, y), rows
        return
    order = np.argsort(keys, kind="stable")
    ordered = keys[order]
    stops = np.flatnonzero(ordered[1:] != ordered[:-1]) + 1
    start = 0
    for stop in np.append(stops, len(order)):
        yield divmod(int(ordered[start]), side), order[start:stop]
        start = stop


class Elevation:
    def __init__(self, receipts, *, detail=None):
        if not isinstance(receipts, (list, tuple)) or len(receipts) > 65536:
            raise ValueError("bounded explicit source receipts required")
        self.receipts, self._rasters = {}, {}
        self.detail = detail
        for row in receipts:
            if row["kind"] != "elevation" or row.get("missing"):
                continue
            tile = tile_tuple(row["tile"])
            if tile in self.receipts and self.receipts[tile]["sha256"] != row["sha256"]:
                raise ValueError(
                    "conflicting source snapshots at the same elevation tile"
                )
            self.receipts[tile] = dict(row)

    def raster(self, tile):
        tile = tile_tuple(tile)
        if tile not in self._rasters:
            if tile not in self.receipts:
                raise ValueError("requested DEM tile is not declared available")
            self._rasters[tile] = _verified_raster(self.receipts[tile])
        return self._rasters[tile]

    def _tile_heights(self, tile, east, south):
        raster = self.raster(tile)
        height, width = raster.shape
        # Keep interpolation on single axes. Only edge samples need paired
        # pixel coordinates to reach the adjacent rasters.
        px = east * width - 0.5
        py = south * height - 0.5
        u = np.clip(px, 0, width - 1)
        v = np.clip(py, 0, height - 1)
        edge = (px != u) | (py != v)
        x = np.minimum(u.astype(int), width - 2)
        y = np.minimum(v.astype(int), height - 2)
        u -= x
        v -= y
        origin = y * width + x
        west = 1 - u
        result = (1 - v) * (west * raster.take(origin) + u * raster.take(origin + 1)) + v * (
            west * raster.take(origin + width) + u * raster.take(origin + width + 1)
        )
        if edge.any():
            pixels = np.column_stack((px[edge], py[edge]))
            result[edge] = self._edge_heights(tile, raster.shape, pixels, result[edge])
        return result

    def _edge_heights(self, tile, shape, pixels, fallback):
        zoom, tile_x, tile_y = tile
        side = 1 << zoom
        height, width = shape
        # Group all four taps together so each contributing raster is
        # visited once, even across the antimeridian or a diagonal seam.
        base = np.floor(pixels).astype(int)
        u, v = (pixels - base).T
        weights = np.array(((1 - u) * (1 - v), u * (1 - v), (1 - u) * v, u * v))
        x, y = base.T
        east, cols = np.divmod(np.array((x, x + 1, x, x + 1)), width)
        south, rows = np.divmod(np.array((y, y, y + 1, y + 1)), height)
        # A half-pixel halo reaches at most one tile in each direction.
        codes = (east + 1) * 3 + (south + 1)
        values = np.zeros_like(weights)
        for code in np.unique(codes):
            dx, dy = divmod(int(code), 3)
            neighbor = zoom, (tile_x + dx - 1) % side, tile_y + dy - 1
            hit = codes == code
            if neighbor in self.receipts and (raster := self.raster(neighbor)).shape == shape:
                values[hit] = raster[rows[hit], cols[hit]]
            else:
                weights[hit] = 0
        total = weights.sum(axis=0)
        return np.divide((values * weights).sum(axis=0), total, out=fallback, where=total > 0)

    def _sample_covered_boundaries(self, world, zooms, result, used_zoom):
        for zoom in zooms:
            pending = np.flatnonzero(~np.isfinite(result))
            if not len(pending):
                break
            side = 1 << zoom
            xy = world[pending] * side
            boundary = np.rint(xy)
            tolerance = 4 * np.finfo(xy.dtype).eps * side
            shared = np.abs(xy - boundary) <= tolerance
            xy = np.where(shared, boundary, xy)
            base = np.floor(xy).astype(int)
            on_boundary = shared.any(axis=1)
            for offset in np.array(((0, 0), (-1, 0), (0, -1), (-1, -1))):
                eligible = on_boundary & ~np.isfinite(result[pending])
                eligible &= (shared | (offset == 0)).all(axis=1)
                positions = np.flatnonzero(eligible)
                cells, groups = np.unique(
                    base[positions] + offset, axis=0, return_inverse=True
                )
                for i, cell in enumerate(cells):
                    tile = zoom, int(cell[0]) % side, int(cell[1])
                    if tile in self.receipts:
                        selected = positions[groups == i]
                        result[pending[selected]] = self._tile_heights(
                            tile, *(xy[selected] - cell).T
                        )
                        used_zoom[pending[selected]] = zoom

    def cardinal_heights(self, world):
        """Sample centre, west/east and south/north pairs from packed axes."""
        if world.ndim != 3 or world.shape[1:] not in ((3, 2), (5, 2), (7, 2)):
            raise ValueError("Expected three, five or seven packed coordinate pairs per site")
        kernel = terrarium_kernel.get()
        if kernel is None or self.detail is not None or not self.receipts:
            return None
        levels = self._levels()
        width = 2 * world.shape[1] - 1
        block = COMPUTE_BLOCK // width
        # Large fields repeatedly scan one direction at a time for slope,
        # shelter and exposure. Transpose each GPU block while it is hot.
        staging = np.empty((block, width)) if len(world) > block else None
        result = np.empty((len(world), width), order="F" if staging is not None else "C")
        for first in range(0, len(world), block):
            batch = slice(first, first + block)
            values = result[batch] if staging is None else staging[:len(world) - first]
            if not kernel(world[batch], levels, self._rasters, values, width=width):
                return None
            # Expand only missing taps for edge and lower-level resolution.
            valid = np.isfinite(values)
            if not valid.all():
                row, col = np.nonzero(~valid)
                pair = np.maximum(col - 1, 0)
                offset = 1 + 2 * (pair // 4) + pair % 2
                x = np.where((col > 0) & (pair % 4 < 2), offset, 0)
                y = np.where(pair % 4 >= 2, offset, 0)
                points = np.column_stack((world[first + row, x, 0], world[first + row, y, 1]))
                values[row, col] = self._sample_world(points)[0]
            if staging is not None:
                result[batch] = values
        return result

    def sample_with_zoom(self, latitude, longitude, *, allow_missing=False):
        """Return the height and dominant zoom, with NaN and -1 for allowed misses."""
        latitude, longitude = np.broadcast_arrays(latitude, longitude)
        if (
            not np.isfinite(latitude).all()
            or not np.isfinite(longitude).all()
            or np.any(abs(latitude) >= MERCATOR_LATITUDE_LIMIT)
            or np.any(abs(longitude) >= 180)
        ):
            raise ValueError(
                "finite Web-Mercator coordinates required for DEM sampling"
            )
        shape = latitude.shape
        latitude, longitude = latitude.ravel(), longitude.ravel()
        if self.detail is not None:
            # A detail provider may need the entire query for blending.
            world = mercator_samples(latitude, longitude)
            result, used_zoom = self._sample_world(world)
            self.detail.blend(world, result, used_zoom)
        else:
            result = np.full(len(latitude), np.nan)
            used_zoom = np.full(len(latitude), -1, dtype=np.int16)
            levels = self._levels()
            # Keep short terrain probe rows together for latitude projection.
            width = shape[1] if len(shape) == 2 and 1 < shape[1] <= 16 else 1
            kernel = terrarium_kernel.get() if type(self) is Elevation and levels else None
            budget = COMPUTE_BLOCK if kernel is not None else SAMPLE_BLOCK
            block = budget - budget % width
            for first in range(0, len(latitude), block):
                batch = slice(first, first + block)
                world = mercator_samples(latitude[batch], longitude[batch], row_width=width)
                if (
                    kernel is not None and len(world) >= 32768
                    and kernel(world, levels, self._rasters, result[batch], used_zoom=used_zoom[batch])
                ):
                    # Missing taps must retain the exact edge and lower-level
                    # coverage rules, including points on retained boundaries.
                    missing = np.flatnonzero(~np.isfinite(result[batch]))
                    if len(missing):
                        result[first + missing], used_zoom[first + missing] = self._sample_world(world[missing])
                    continue
                self._fill_world(world, levels, result[batch], used_zoom[batch])
        if not allow_missing and not np.isfinite(result).all():
            raise ValueError(
                f"DEM does not cover {int(np.count_nonzero(~np.isfinite(result)))} requested samples"
            )
        return result.reshape(shape), used_zoom.reshape(shape)

    def _levels(self):
        # Receipts can grow as a route enters new tiles. Snapshot them
        # once per query, including when it spans several sample blocks.
        levels = {}
        for z, x, y in self.receipts:
            levels.setdefault(z, []).append((x, y))
        return sorted(levels.items(), reverse=True)

    def _sample_world(self, world):
        result = np.full(len(world), np.nan)
        used_zoom = np.full(len(world), -1, dtype=np.int16)
        self._fill_world(world, self._levels(), result, used_zoom)
        return result, used_zoom

    def _fill_world(self, world, levels, result, used_zoom):
        if not len(world) or not levels:
            return
        # The first level owns the complete batch. Gather indices only for
        # samples that need a lower resolution fallback.
        unresolved = None
        for zoom, tiles in levels:
            side = 1 << zoom
            if unresolved is None:
                east, south = (axis * side for axis in world.T)
            else:
                east, south = (axis[unresolved] * side for axis in world.T)
            if east.min() < 0 or east.max() >= side:
                east %= side
            south.clip(0, np.nextafter(float(side), 0), out=south)
            for (x, y), selected in _tile_groups(east, south, side, tiles):
                tile = zoom, x, y
                if tile not in self.receipts:
                    continue
                indices = selected if unresolved is None else unresolved[selected]
                result[indices] = self._tile_heights(
                    tile, east[selected] - np.int64(x), south[selected] - np.int64(y)
                )
                used_zoom[indices] = zoom
            unresolved = np.flatnonzero(~np.isfinite(result))
            if not len(unresolved):
                return
        self._sample_covered_boundaries(world, (z for z, _ in levels), result, used_zoom)

    def sample(self, latitude, longitude):
        return self.sample_with_zoom(latitude, longitude)[0]


class ElevationDetail:
    """Pinned finer tiles with a smooth transition to coarser coverage."""

    def __init__(self, receipts, *, dem=None, feather_fraction=DETAIL_FEATHER_FRACTION):
        if not 0 < feather_fraction <= 1:
            raise ValueError("terrain feather must be a positive fraction of a tile")
        zooms = {tile_tuple(row["tile"])[0] for row in receipts}
        if len(zooms) != 1:
            raise ValueError("terrain detail tiles must have one common zoom")
        self.zoom = zooms.pop()
        self.side = 1 << self.zoom
        self.dem = Elevation(receipts) if dem is None else dem
        self.feather_fraction = feather_fraction
        self.edges = {}
        for tile in self.dem.receipts:
            _, x, y = tile
            self.edges[x, y] = np.array(
                [
                    (dx, dy)
                    for dx in (-1, 0, 1)
                    for dy in (-1, 0, 1)
                    if (self.zoom, (x + dx) % self.side, y + dy)
                    not in self.dem.receipts
                ]
            ).reshape(-1, 2)

    def _weighted_tiles(self, world, eligible):
        coordinates = world * self.side
        for (x, y), exposed in self.edges.items():
            local = coordinates - (x, y)
            indices = np.flatnonzero(
                ((local >= 0) & (local < 1)).all(axis=1) & eligible
            )
            if not len(indices):
                continue
            detail, _ = self.dem._sample_world(world[indices])
            if len(exposed):
                # Distances to missing neighbour squares, including diagonal gaps.
                offset = local[indices, None, :] - exposed
                distance = np.hypot(*np.maximum(-offset, offset - 1).clip(0).T)
                t = np.clip(distance.min(axis=0) / self.feather_fraction, 0, 1)
                weight = t * t * (3 - 2 * t)
            else:
                weight = 1.0
            yield indices, detail, weight

    def coverage(self, longitude, latitude):
        """Return the same fine-tile weights used to blend the elevation."""
        latitude, longitude = np.broadcast_arrays(latitude, longitude)
        world = mercator_samples(latitude.ravel(), longitude.ravel())
        coverage = np.zeros(len(world))
        for indices, heights, weight in self._weighted_tiles(
            world, np.ones(len(world), dtype=bool)
        ):
            coverage[indices] = weight * np.isfinite(heights)
        return coverage.reshape(latitude.shape)

    def blend(self, world, heights, zooms):
        for indices, detail, weight in self._weighted_tiles(world, zooms < self.zoom):
            base = heights[indices]
            sampled = np.isfinite(detail)
            blended = np.where(
                np.isfinite(base), base + weight * (detail - base), detail
            )
            heights[indices[sampled]] = blended[sampled]
            finer = sampled & (~np.isfinite(base) | (weight >= 0.5))
            zooms[indices[finer]] = self.zoom
