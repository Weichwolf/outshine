"""Project vector tile geometry into the local metric frame."""

import numpy as np
import shapely
from shapely.geometry import shape

from .tiles import tile_geography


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
            shapes.append(shape(f["geometry"]))
            values.append(value)
    if not shapes:
        return np.empty(0, dtype=object), np.empty(0)
    geoms = shapely.transform(
        np.asarray(shapes, dtype=object),
        project or (lambda xy: nw + xy / group["extent"] * (se - nw)),
    )
    return geoms, np.asarray(values)
