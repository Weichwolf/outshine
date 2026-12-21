"""Project vector tile geometry into the local metric frame."""

from collections import defaultdict
from itertools import chain

import numpy as np
import shapely
from shapely.geometry import shape

from .tile_rings import TileRings
from .tiles import tile_geography

_COORDINATE_DEPTH = {"LineString": 1, "MultiLineString": 2, "Polygon": 2, "MultiPolygon": 3}


def tile_shapes(geometries):
    """Construct tile features together, preserving part, ring and feature order."""
    groups = defaultdict(list)
    result = np.empty(len(geometries), dtype=object)
    for i, geometry in enumerate(geometries):
        kind = geometry["type"]
        if isinstance(geometry.get("coordinates"), TileRings):
            result[i] = geometry["coordinates"].shape()
        elif kind in _COORDINATE_DEPTH and geometry["coordinates"] is not None:
            groups[kind].append(i)
        else:
            result[i] = shape(geometry)
    for kind, indices in groups.items():
        parts = [geometries[i]["coordinates"] for i in indices]
        offsets = []
        for _ in range(_COORDINATE_DEPTH[kind]):
            sizes = np.fromiter(map(len, parts), dtype=np.int64, count=len(parts))
            if not sizes.all():
                break
            offsets.append(np.cumsum(np.r_[0, sizes]))
            parts = list(chain.from_iterable(parts))
        else:
            try:
                result[indices] = shapely.from_ragged_array(
                    shapely.GeometryType[kind.upper()],
                    np.asarray(parts, dtype=float),
                    tuple(reversed(offsets)),
                )
                continue
            except (ValueError, shapely.errors.GEOSException):
                pass
        # Preserve the scalar constructor's treatment of empty or irregular parts.
        for i in indices:
            result[i] = shape(geometries[i])
    return result


def metric_tile_features(features, extent, nw, se):
    """Pair projected shapes with their original feature objects in tile order."""
    delta = se - nw
    for start in range(0, len(features), 256):
        batch = features[start:start + 256]
        shapes = tile_shapes([f["geometry"] for f in batch])
        projected = shapely.transform(shapes, lambda xy: nw + xy / extent * delta)
        yield from zip(projected, batch, strict=True)


def tile_rect(source, tile):
    lat, lon = tile_geography([[0, 0], [1, 1]], 1, tile)
    span = 360 / (1 << tile[0])
    west = lon[0] + 360 * np.floor((source.lon - lon[0] - span / 2 + 180) / 360)
    lon = west + span * np.arange(2)
    return (np.column_stack((lon, lat)) - [source.lon, source.lat]) * source.metres


def metric_polygons(group, nw, se, key, *, preserve_ids=False, project=None):
    shapes, values = [], []
    for f in group.get("features", []):
        prop = f["properties"]
        if preserve_ids and "id" not in prop and f.get("id"):
            prop = prop | {"id": f["id"]}
        value = key(prop)
        if value is not None and f["geometry"]["type"] in ("Polygon", "MultiPolygon"):
            shapes.append(f["geometry"])
            values.append(value)
    if not shapes:
        return np.empty(0, dtype=object), np.empty(0)
    geoms = shapely.transform(
        tile_shapes(shapes),
        project or (lambda xy: nw + xy / group["extent"] * (se - nw)),
    )
    return geoms, np.asarray(values)
