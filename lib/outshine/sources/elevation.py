"""Verified lossless Terrarium rasters and highest-declared-resolution sampling."""

import io

import numpy as np
from PIL import Image

from .tiles import MERCATOR_LATITUDE_LIMIT, mercator_samples, receipt_bytes, tile_tuple

DETAIL_FEATHER_FRACTION = 1 / 32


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
        pixels = np.asarray(image, dtype=np.float64)
    height = pixels[..., 0] * 256 + pixels[..., 1] + pixels[..., 2] / 256 - 32768
    if np.any((height < -11500) | (height > 9500)):
        raise ValueError("Terrarium height lies outside the declared Earth domain")
    return np.frombuffer(height.tobytes(), dtype=np.float64).reshape(height.shape)


def _tile_groups(coordinates, side):
    """Group in-range samples once instead of scanning the whole batch for each tile."""
    cells = coordinates.astype(np.int64)
    keys = cells[:, 0] * side + cells[:, 1]
    if np.all(keys == keys[0]):
        yield divmod(int(keys[0]), side), slice(None)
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
            self._rasters[tile] = decode_terrarium(receipt_bytes(self.receipts[tile]))
        return self._rasters[tile]

    def _tile_heights(self, tile, fraction):
        raster = self.raster(tile)
        height, width = raster.shape
        # Keep interpolation on single axes. Only edge samples need paired
        # pixel coordinates to reach the adjacent rasters.
        px = fraction[:, 0] * width - 0.5
        py = fraction[:, 1] * height - 0.5
        u = np.clip(px, 0, width - 1)
        v = np.clip(py, 0, height - 1)
        edge = (px != u) | (py != v)
        x = np.minimum(u.astype(int), width - 2)
        y = np.minimum(v.astype(int), height - 2)
        u -= x
        v -= y
        result = (1 - v) * ((1 - u) * raster[y, x] + u * raster[y, x + 1]) + v * (
            (1 - u) * raster[y + 1, x] + u * raster[y + 1, x + 1]
        )
        if edge.any():
            pixels = np.column_stack((px[edge], py[edge]))
            result[edge] = self._edge_heights(tile, raster.shape, pixels, result[edge])
        return result

    def _edge_heights(self, tile, shape, pixels, fallback):
        zoom, tile_x, tile_y = tile
        side = 1 << zoom
        height, width = shape
        size = np.array((width, height))
        base = np.floor(pixels).astype(int)
        fraction = pixels - base
        values = np.zeros(len(base))
        total = np.zeros(len(base))
        for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):
            corner = np.array((dx, dy))
            cell, pixel = np.divmod(base + corner, size)
            weight = np.prod(np.where(corner, fraction, 1 - fraction), axis=1)
            # Pack the observed offset range, including rounded world edges.
            low = int(cell[:, 1].min())
            stride = int(cell[:, 1].max()) - low + 1
            codes = cell[:, 0] * stride + (cell[:, 1] - low)
            for code in np.unique(codes):
                east, row = divmod(int(code), stride)
                neighbor = zoom, (tile_x + east) % side, tile_y + low + row
                if neighbor not in self.receipts:
                    continue
                raster = self.raster(neighbor)
                if raster.shape != shape:
                    continue
                hit = codes == code
                x, y = pixel[hit].T
                values[hit] += raster[y, x] * weight[hit]
                total[hit] += weight[hit]
        return np.divide(values, total, out=fallback, where=total > 0)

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
                            tile, xy[selected] - cell
                        )
                        used_zoom[pending[selected]] = zoom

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
        world = mercator_samples(latitude, longitude)
        result, used_zoom = self._sample_world(world)
        if self.detail is not None:
            self.detail.blend(world, result, used_zoom)
        if not allow_missing and not np.isfinite(result).all():
            raise ValueError(
                f"DEM does not cover {int(np.count_nonzero(~np.isfinite(result)))} requested samples"
            )
        return result.reshape(shape), used_zoom.reshape(shape)

    def _sample_world(self, world):
        result = np.full(len(world), np.nan)
        used_zoom = np.full(len(world), -1, dtype=np.int16)
        zooms = sorted({tile[0] for tile in self.receipts}, reverse=True)
        if not len(world) or not zooms:
            return result, used_zoom
        # The first level owns the complete batch. Gather indices only for
        # samples that need a lower resolution fallback.
        unresolved = None
        for zoom in zooms:
            side = 1 << zoom
            coordinates = (world if unresolved is None else world[unresolved]) * side
            longitude = coordinates[:, 0]
            if longitude.min() < 0 or longitude.max() >= side:
                longitude %= side
            coordinates[:, 1] = np.clip(
                coordinates[:, 1], 0, np.nextafter(float(side), 0)
            )
            for (x, y), selected in _tile_groups(coordinates, side):
                tile = zoom, x, y
                if tile not in self.receipts:
                    continue
                indices = selected if unresolved is None else unresolved[selected]
                result[indices] = self._tile_heights(tile, coordinates[selected] - (x, y))
                used_zoom[indices] = zoom
            unresolved = np.flatnonzero(~np.isfinite(result))
            if not len(unresolved):
                return result, used_zoom
        self._sample_covered_boundaries(world, zooms, result, used_zoom)
        return result, used_zoom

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
