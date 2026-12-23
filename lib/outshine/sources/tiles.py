"""Explicit bounded ZXY acquisition and lossless retention of provider semantics."""

import hashlib
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.request import Request, urlopen

import numpy as np

SOURCE_WINDOW_TILE_LIMIT = 4096
MERCATOR_LATITUDE_LIMIT = 85.05112878


def tile_source(kind, tile, snapshot=None):
    z, x, y = tile
    path = f"{z}/{x}/{y}"
    if kind == "elevation":
        url = f"https://tiles.mapterhorn.com/{path}.webp"
    elif kind == "vector" and snapshot:
        url = f"https://tiles.openfreemap.org/planet/{snapshot}/{path}.pbf"
    else:
        raise ValueError("Tile sources require a known kind and vector snapshot")
    return kind, tile, url


def tile_tuple(value):
    if (
        not isinstance(value, (tuple, list))
        or len(value) != 3
        or any(type(n) is not int for n in value)
        or not 0 <= value[0] <= 22
        or any(not 0 <= n < (1 << value[0]) for n in value[1:])
    ):
        raise ValueError("bounded integer Web-Mercator ZXY required")
    return tuple(value)


def tile_geography(points, extent, tile):
    zoom, x, y = tile_tuple(tile)
    if type(extent) is not int or not 1 <= extent <= 2**24:
        raise ValueError("positive bounded MVT extent required")
    points = np.asarray(points, dtype=float)
    if points.ndim != 2 or points.shape[1] != 2 or not np.isfinite(points).all():
        raise ValueError("finite Nx2 MVT coordinates required")
    world = (points / extent + (x, y)) / (1 << zoom)
    longitude = (world[:, 0] * 360) % 360 - 180
    try:
        with np.errstate(over="raise", invalid="raise"):
            latitude = np.rad2deg(np.arctan(np.sinh(np.pi * (1 - 2 * world[:, 1]))))
    except FloatingPointError as error:
        raise ValueError("MVT latitude cannot be represented") from error
    return latitude, longitude


def _mercator_y(latitude, *, out=None):
    """Allow packed probes to reuse their latitude buffer throughout projection."""
    radians = np.deg2rad(latitude, out=out)
    tangent = np.tan(radians, out=out)
    scaled = np.divide(np.arcsinh(tangent, out=out), np.pi, out=out)
    return np.divide(np.subtract(1, scaled, out=out), 2, out=out)


def _probe_rows(rows):
    """Reuse identical latitudes in narrow batches of terrain probes."""
    first = rows[:, 0]
    # Regular grids can repeat entire rows. The prefix only chooses a
    # strategy. Compare every column before sharing projected coordinates.
    prefix = first[:128]
    if np.count_nonzero(prefix[1:] != prefix[:-1]) < 32:
        changed = rows[1:] != rows[:-1]
        changes = np.flatnonzero(changed if rows.shape[1] == 1 else changed.any(axis=1)) + 1
        starts = np.r_[0, changes]
        return np.repeat(_mercator_y(rows[starts]), np.diff(np.r_[starts, len(rows)]), axis=0)
    if rows.shape[1] == 1:
        return _mercator_y(rows)
    # East and west probes share their centre's latitude even on irregular terrain.
    if np.count_nonzero(rows[0] == first[0]) > 1:
        projected = np.empty_like(rows)
        centre = _mercator_y(first)
        for values, column in zip(rows.T, projected.T, strict=True):
            column[:] = centre if np.array_equal(values, first) else _mercator_y(values)
        return projected
    return _mercator_y(rows)


def mercator_samples(latitude, longitude, *, row_width=1):
    # Flattened tile interiors also have long latitude runs. Local cutouts
    # and shared edge profiles can interrupt them at arbitrary positions.
    if (
        isinstance(latitude, np.ndarray) and latitude.ndim == 1
        and latitude.size >= 4096 and latitude.dtype == np.float64
    ):
        south = _probe_rows(latitude.reshape(-1, row_width)).ravel()
    else:
        south = _mercator_y(latitude)
    return np.column_stack(((longitude + 180) / 360, south))


def covering_tiles(
    latitude, longitude, radius_m, zoom, *, max_tiles=SOURCE_WINDOW_TILE_LIMIT
):
    if (
        not np.isfinite((latitude, longitude, radius_m)).all()
        or abs(latitude) >= MERCATOR_LATITUDE_LIMIT
        or abs(longitude) >= 180
        or not 0 <= radius_m <= 500000
        or type(zoom) is not int
        or not 0 <= zoom <= 22
        or type(max_tiles) is not int
        or not 1 <= max_tiles <= 65536
    ):
        raise ValueError("bounded geographic source window and tile budget required")
    latitude_margin = np.rad2deg(radius_m / (6378137 * (1 - 6.6943799901413165e-3)))
    furthest_latitude = abs(latitude) + latitude_margin
    longitude_margin = (
        180
        if furthest_latitude >= 90
        else min(
            180,
            np.rad2deg(radius_m / (6378137 * np.cos(np.deg2rad(furthest_latitude)))),
        )
    )
    return _tile_rectangle(
        longitude - longitude_margin,
        latitude - latitude_margin,
        longitude + longitude_margin,
        latitude + latitude_margin,
        zoom,
        max_tiles,
    )


def tiles_in_bounds(bounds, zoom):
    west, south, east, north = bounds
    if (
        not np.isfinite(bounds).all()
        or not -360 <= west <= east <= 360
        or east - west > 360
        or not -90 <= south <= north <= 90
        or type(zoom) is not int
        or not 0 <= zoom <= 22
    ):
        raise ValueError("bounded geographic rectangle and tile zoom required")
    return _tile_rectangle(west, south, east, north, zoom, SOURCE_WINDOW_TILE_LIMIT)


def _tile_rectangle(west, south, east, north, zoom, max_tiles):
    side = 1 << zoom
    latitudes = np.clip(
        (north, south), -MERCATOR_LATITUDE_LIMIT, MERCATOR_LATITUDE_LIMIT
    )
    x = (np.array([west, east]) + 180) / 360
    y = (1 - np.arcsinh(np.tan(np.deg2rad(latitudes))) / np.pi) / 2
    bounds = np.column_stack((x, y))
    lower, upper = np.floor(bounds * side).astype(int)
    lower[1], upper[1] = np.clip((lower[1], upper[1]), 0, side - 1)
    nx = min(side, int(upper[0] - lower[0] + 1))
    ny = int(upper[1] - lower[1] + 1)
    if nx * ny > max_tiles:
        raise ValueError("source tile budget exceeded before tile allocation")
    return tuple(
        (zoom, x % side, y)
        for y in range(int(lower[1]), int(upper[1]) + 1)
        for x in range(int(lower[0]), int(lower[0]) + nx)
    )


def _retain(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=path.stem + ".", suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        try:
            os.link(temporary, path)
        except FileExistsError:
            if path.read_bytes() != data:
                raise ValueError(
                    "retained source differs at the same URI; use an explicit new snapshot"
                ) from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def archive_range(url, packed_offset, packed_size):
    """Fetch a bounded byte range, rejecting full or shifted responses."""
    if packed_offset < 0 or not 0 < packed_size <= 16 * 1024**2:
        raise ValueError("invalid archive range")
    interval = f"{packed_offset}-{packed_offset + packed_size - 1}"
    request = Request(
        url,
        headers={
            "Range": f"bytes={interval}",
            "User-Agent": "Outshine reference renderer/1.0",
        },
    )
    with urlopen(request, timeout=45) as stream:
        if stream.status != 206 or not stream.headers.get(
            "Content-Range", ""
        ).startswith(f"bytes {interval}/"):
            raise ValueError("pinned archive server returned a different byte range")
        block = stream.read(packed_size + 1)
    if len(block) != packed_size:
        raise ValueError("pinned archive block length changed")
    return block


def lzma2_file_range(url, *, packed_offset, packed_size, offset, size, dict_size):
    """Read a bounded member from a known LZMA2 block in a published archive."""
    import lzma

    bounds = packed_offset, packed_size, offset, size, dict_size
    if (
        any(type(value) is not int for value in bounds)
        or min(packed_offset, offset) < 0
        or not 0 < packed_size <= 16 * 1024**2
        or not 0 < size <= 16 * 1024**2
        or offset + size > 64 * 1024**2
        or not 4096 <= dict_size <= 16 * 1024**2
    ):
        raise ValueError("expected bounded archive member offsets and sizes")
    block = archive_range(url, packed_offset, packed_size)
    decoder = lzma.LZMADecompressor(
        format=lzma.FORMAT_RAW,
        filters=[{"id": lzma.FILTER_LZMA2, "dict_size": dict_size}],
    )
    return decoder.decompress(block, max_length=offset + size)[offset:]


def pinned_snapshot(
    recipe, root, *, max_bytes=16 * 1024**2, extract=None, normalize=None
):
    url, digest = recipe["url"], recipe["sha256"]
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("a pinned snapshot requires a SHA-256 digest")
    path = Path(root) / "surveys" / digest
    cached = path.is_file()
    if cached:
        with path.open("rb") as stream:
            data = stream.read(max_bytes + 1)
    elif extract is not None:
        data = extract(url)
    else:
        request = Request(
            url, headers={"User-Agent": "Outshine reference renderer/1.0"}
        )
        with urlopen(request, timeout=45) as stream:
            data = stream.read(max_bytes + 1)
    if not cached and normalize is not None and 0 < len(data) <= max_bytes:
        data = normalize(data)
    if not 0 < len(data) <= max_bytes or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"invalid pinned survey payload: {url}")
    if not path.is_file():
        _retain(path, data)
    return data


def tile_cache_path(kind, url, root):
    suffix = ".pbf" if kind == "vector" else ".webp"
    return (
        Path(root)
        / ("openfreemap" if kind == "vector" else "mapterhorn")
        / (hashlib.sha256(url.encode()).hexdigest() + suffix)
    )


def acquire(
    source,
    root,
    *,
    fetch=False,
    optional=False,
    pins=None,
    max_bytes=16 * 1024**2,
    timeout_s=60,
):
    kind, tile, url = source
    tile = tile_tuple(tile)
    if kind not in ("vector", "elevation") or not isinstance(url, str) or not url:
        raise ValueError("explicit vector/elevation source URI required")
    if (
        type(max_bytes) is not int
        or not 1 <= max_bytes <= 64 * 1024**2
        or not 0 < timeout_s <= 120
    ):
        raise ValueError("bounded source payload and timeout required")
    if pins is not None and url in pins and pins[url] is None:
        return {
            "kind": kind,
            "tile": list(tile),
            "url": url,
            "missing": True,
            "reason": "Pinned source is unavailable",
        }
    path = tile_cache_path(kind, url, root)
    if path.is_file():
        if not (0 if kind == "vector" else 1) <= path.stat().st_size <= max_bytes:
            raise ValueError("retained source exceeds the payload budget or is empty")
        data, origin = path.read_bytes(), "existing-source-cache"
    elif fetch:
        encoded = subprocess.check_output(
            [
                "curl",
                "--silent",
                "--show-error",
                "--location",
                "--max-time",
                str(timeout_s),
                "--max-filesize",
                str(max_bytes),
                "--write-out",
                "\n%{http_code}\n%{content_type}",
                url,
            ]
        )
        fields = encoded.rsplit(b"\n", 2)
        if len(fields) != 3:
            raise ValueError("provider did not return an HTTP status")
        data, status, content_type = fields
        if status == b"404" and (kind == "elevation" or optional):
            return {
                "kind": kind,
                "tile": list(tile),
                "url": url,
                "missing": True,
                "reason": f"Preferred {kind} provider returns HTTP 404",
            }
        empty_vector = (
            kind == "vector"
            and content_type.partition(b";")[0] == b"application/vnd.mapbox-vector-tile"
        )
        if status != b"200" or len(data) > max_bytes or not (data or empty_vector):
            raise ValueError(
                "provider returned invalid status, size or an empty payload"
            )
        _retain(path, data)
        origin = "network"
    else:
        raise FileNotFoundError(str(path) + "; acquisition requires fetch=True")
    return {
        "kind": kind,
        "tile": list(tile),
        "url": url,
        "path": str(path),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "origin": origin,
    }


def receipt_bytes(receipt, *, max_bytes=16 * 1024**2):
    if receipt.get("missing"):
        raise ValueError("missing source has no payload")
    path = Path(receipt["path"])
    if (
        not (0 if receipt["kind"] == "vector" else 1)
        <= path.stat().st_size
        <= max_bytes
    ):
        raise ValueError("source exceeds decode byte budget or is empty")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != receipt["sha256"]:
        raise ValueError("pinned source bytes changed")
    return data


def decode_vector(receipt, *, layers=None, filters=None, compact_paths=False, packed_polygons=()):
    """Decode selected layers, allowing opted-in polygon layers to return TileRings."""
    import mapbox_vector_tile

    if receipt["kind"] != "vector":
        raise ValueError("vector source receipt required")
    data = receipt_bytes(receipt)
    options = {"y_coord_down": True}
    if layers is None and not filters and not compact_paths and not packed_polygons:
        return mapbox_vector_tile.decode(data, default_options=options)
    decoder = mapbox_vector_tile.decoder.TileData(data, default_options=options)
    names = None if layers is None else set(layers)
    return {
        layer.name: _vector_layer(
            decoder, layer, (filters or {}).get(layer.name), compact_paths, layer.name in packed_polygons,
        )
        for layer in decoder.tile.layers if names is None or layer.name in names
    }


def _tile_path(commands, kind, compact):
    """Expand standard MVT lines and closed rings in downward tile coordinates."""
    if kind not in (2, 3) or not commands:
        return None
    x = y = 0
    parts = []
    exterior = None
    words = iter(commands)
    for move in words:
        if move != 9:  # MoveTo(1)
            return None
        dx, dy, line = next(words), next(words), next(words)
        if line & 7 != 2 or line < 8:
            return None
        x += (dx >> 1) ^ -(dx & 1)
        y += (dy >> 1) ^ -(dy & 1)
        # Scene layers live through several passes. CPython can stop tracing
        # tuples of integers and their enclosing paths for reference cycles.
        points = [(x, y) if compact else [x, y]]
        area = 0
        for _ in range(line >> 3):
            dx, dy = next(words), next(words)
            dx = (dx >> 1) ^ -(dx & 1)
            dy = (dy >> 1) ^ -(dy & 1)
            if kind == 3:
                area += x * dy - y * dx
            x += dx
            y += dy
            points.append((x, y) if compact else [x, y])
        if kind == 2:
            parts.append(tuple(points) if compact else points)
        else:
            if next(words) != 15:  # ClosePath(1) leaves the cursor at the last encoded vertex.
                return None
            if points[-1] != points[0]:
                area += x * points[0][1] - y * points[0][0]
                points.append(points[0])
            if not area:
                continue
            if exterior is None:
                exterior = area > 0
            if (area > 0) == exterior:
                parts.append([])
            parts[-1].append(tuple(points) if compact else points)
    name = "Polygon" if kind == 3 else "LineString"
    if len(parts) == 1:
        return {"type": name, "coordinates": parts[0]}
    return {"type": "Multi" + name, "coordinates": parts}


@dataclass(frozen=True)
class AnyTag:
    """Match a feature if any listed key has one of its accepted values."""

    rules: tuple[tuple[str, frozenset], ...]

    def __call__(self, tags):
        return any(key in tags and tags[key] in accepted for key, accepted in self.rules)

    def possible(self, keys, values):
        # The dictionaries give no key/value pairing. Only absence is conclusive.
        present = set(values)
        return any(key in keys and not accepted.isdisjoint(present) for key, accepted in self.rules)


def _vector_layer(decoder, layer, select, compact_paths, packed=False):
    """Resolve the shared tag table once and reject unwanted geometry before expansion."""
    if packed:
        from .tile_rings import tile_rings

    keys = tuple(layer.keys)
    values = tuple(map(decoder.parse_value, layer.values))
    features = []
    result = {
        "extent": layer.extent, "version": layer.version, "features": features,
        "type": "FeatureCollection",
    }
    if isinstance(select, AnyTag) and not select.possible(keys, values):
        return result
    for feature in layer.features:
        tags = iter(feature.tags)
        properties = {keys[key]: values[value] for key, value in zip(tags, tags, strict=True)}
        if select is not None and not select(properties):
            continue
        try:
            rings = tile_rings(feature.geometry) if packed and feature.type == 3 else None
            geometry = (
                {"type": "MultiPolygon", "coordinates": rings}
                if rings is not None else _tile_path(feature.geometry, feature.type, compact_paths)
            )
        except StopIteration:
            geometry = None
        if geometry is None:
            geometry = decoder.parse_geometry(feature.geometry, feature.type, layer.extent, True, None)
        features.append({
            "geometry": geometry, "properties": properties, "id": feature.id, "type": "Feature",
        })
    return result
