"""Project vector tile geometry into the local metric frame."""

from collections import defaultdict
from itertools import chain

import numpy as np
import shapely
from shapely.geometry import shape

from .tile_rings import TileRings
from .tiles import tile_geography

_COORDINATE_DEPTH = {"Point": 0, "LineString": 1, "MultiLineString": 2, "Polygon": 2, "MultiPolygon": 3}


def _coordinates(points):
    # MVT pairs have a known width. Avoid NumPy inferring it for every vertex.
    try:
        if min(map(len, points)) == max(map(len, points)) == 2:
            return np.fromiter(chain.from_iterable(points), float, 2 * len(points)).reshape(-1, 2)
    except (TypeError, ValueError):
        pass
    return None


def tile_shapes(geometries, *, project=None):
    """Apply an optional pointwise XY projection and preserve feature and part order."""
    groups = defaultdict(list)
    fallback = []
    result = np.empty(len(geometries), dtype=object)
    for i, geometry in enumerate(geometries):
        kind = geometry["type"]
        if isinstance(geometry.get("coordinates"), TileRings):
            fallback.append(i)
            result[i] = geometry["coordinates"].shape()
        elif kind in _COORDINATE_DEPTH and geometry["coordinates"] is not None:
            groups[kind].append(i)
        else:
            fallback.append(i)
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
            xy = _coordinates(parts)
            if xy is not None:
                # Project ordinary tile coordinates before GEOS builds the
                # shapes so we never have to extract and rebuild them.
                if project is not None:
                    xy = project(xy)
                try:
                    result[indices] = shapely.from_ragged_array(
                        shapely.GeometryType[kind.upper()], xy, tuple(reversed(offsets))
                    )
                    continue
                except (ValueError, shapely.errors.GEOSException):
                    pass
        # Preserve the scalar constructor's treatment of empty or irregular parts.
        fallback.extend(indices)
        for i in indices:
            result[i] = shape(geometries[i])
    if project is not None and fallback:
        result[fallback] = shapely.transform(result[fallback], project)
    return result


def metric_tile_features(features, extent, nw, se):
    """Pair projected shapes with their original feature objects in tile order."""
    delta = se - nw
    for start in range(0, len(features), 256):
        batch = features[start:start + 256]
        projected = tile_shapes([f["geometry"] for f in batch], project=lambda xy: nw + xy / extent * delta)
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
    geoms = tile_shapes(
        shapes,
        project=project or (lambda xy: nw + xy / group["extent"] * (se - nw)),
    )
    return geoms, np.asarray(values)
