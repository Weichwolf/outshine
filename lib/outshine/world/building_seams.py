"""Recover buffered outlines when vector tiles regroup buildings under new IDs."""

import numpy as np
import shapely

from outshine.sources.tiles import tile_geography


def _matching_strip(a, b, axis, seam, cell):
    low, high = b.bounds[axis], a.bounds[axis + 2]
    if not (a.bounds[axis] < low < seam < high < b.bounds[axis + 2]):
        return False
    if high - low < 2 * cell or abs(high + low - 2 * seam) > cell:
        return False
    # Opposing tile cuts must both be edges, not isolated polygon tips.
    bounds = np.array(shapely.total_bounds([a, b])).reshape(2, 2)
    bounds[:, axis] = [low, high]
    strip = shapely.box(*bounds.ravel())
    left, right = a.intersection(strip), b.intersection(strip)
    if min(left.area, right.area) < (high - low) * cell:
        return False
    for shape, edge in ((left, high), (right, low)):
        bounds[:, axis] = edge
        if shape.intersection(shapely.LineString(bounds)).length < cell:
            return False
    if left.boundary is None or right.boundary is None:
        return False
    return (
        shapely.hausdorff_distance(left.boundary, right.boundary, densify=0.5) <= cell
    )


def _crossing_rows(scene, tile, axis, edge, select):
    """Project only the polygon parts that straddle this tile edge."""
    layer = scene.road_terrain.vectors[tile]["building"]
    features = []
    for feature in layer["features"]:
        geometry = feature["geometry"]
        parts = geometry["coordinates"]
        if geometry["type"] == "Polygon":
            parts = [parts]
        elif geometry["type"] != "MultiPolygon":
            continue
        for part in parts:
            if not part:
                continue
            values = [point[axis] for point in part[0]]
            if values and min(values) < edge < max(values):
                features.append(
                    feature | {"geometry": {"type": "Polygon", "coordinates": part}}
                )
    data = {"building": layer | {"features": features}}
    return [
        (g, t)
        for g, t in scene._tile_building_rows(tile, data, select=select)
        if t.get("id")
    ]


def _join(rows, left, right, axis, seam, cell):
    tree = shapely.STRtree([g for g, _ in right])
    matches = {}
    for a, ta in left:
        for j in tree.query(a):
            b, tb = right[j]
            if ta["id"] == tb["id"] or ta | {"id": tb["id"]} != tb:
                continue
            if not _matching_strip(a, b, axis, seam, cell):
                continue
            pair = (a, ta["id"]), (b, tb["id"])
            for key in pair:
                matches[key] = None if key in matches else (pair, ta)
    if not matches:
        return rows
    seen = set()
    result = []
    for g, t in rows:
        match = matches.get((g, t.get("id")))
        if match:
            pair, tags = match
            if all(matches[key] for key in pair):
                if pair in seen:
                    continue
                merged = pair[0][0].union(pair[1][0])
                if merged.geom_type == "Polygon" and merged.is_valid:
                    seen.add(pair)
                    g, t = merged, tags
        result.append((g, t))
    return tuple(result)


def recover_seams(scene, rows, select):
    vectors = scene.road_terrain.vectors
    bounds = shapely.bounds([g for g, _ in rows])
    if not len(rows):
        return rows
    for tile, data in sorted(vectors.items()):
        z, x, y = tile
        if "building" not in data:
            continue
        size = data["building"]["extent"]
        lat, lon = tile_geography(np.array([[0, 0], [size, size]]), size, tile)
        corners = scene.metric(lon, lat)
        for axis, neighbour in enumerate(((z, x + 1, y), (z, x, y - 1))):
            if "building" not in vectors.get(neighbour, {}):
                continue
            seam = corners[:, axis].max()
            cell = np.ptp(corners[:, axis]) / size
            crosses = (bounds[:, axis] < seam) & (bounds[:, axis + 2] > seam)
            along = 1 - axis
            crosses &= bounds[:, along] < corners[:, along].max()
            crosses &= bounds[:, along + 2] > corners[:, along].min()
            if not crosses.any():
                continue
            other_size = vectors[neighbour]["building"]["extent"]
            # Tile Y grows southwards, metric Y northwards.
            left = _crossing_rows(scene, tile, axis, 0 if axis else size, select)
            right = _crossing_rows(
                scene, neighbour, axis, other_size if axis else 0, select
            )
            rows = _join(rows, left, right, axis, seam, cell)
    return rows
