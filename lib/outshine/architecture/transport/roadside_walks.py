"""Fit longitudinal footways that occupy the vehicle centreline."""

import shapely
from shapely.ops import substring


def _fit_walk(line, width, road, area, road_width, nodes):
    if line.intersects(road) or not line.is_simple or not road.is_simple:
        return None
    runs = [
        p
        for p in shapely.get_parts(line.intersection(area))
        if p.length > road_width and p.distance(road) < width / 2
    ]
    if len(runs) != 1:
        return None
    run = runs[0]
    first, last = shapely.Point(run.coords[0]), shapely.Point(run.coords[-1])
    a, b = road.project(first), road.project(last)
    if abs(b - a) < road_width:
        return None
    section = substring(road, a, b)
    distance = (road_width + width) / 2
    sides = [
        section.offset_curve(sign * distance, join_style="mitre") for sign in (-1, 1)
    ]
    if any(side.geom_type != "LineString" or side.is_empty for side in sides):
        return None
    curb = min(sides, key=lambda side: side.hausdorff_distance(run))
    if curb.distance(road) < distance - 1e-6:
        return None
    parts = [list(curb.coords)]
    for start, point, end in ((True, first, 0), (False, last, -1)):
        station = line.project(point)
        remaining = station if start else line.length - station
        if remaining == 0:
            if len(nodes.get(line.coords[end], ())) > 1:
                return None
            continue
        # Keep the original approach beyond the lateral displacement.
        blend = min(remaining, point.distance(shapely.Point(curb.coords[end])))
        if start:
            parts.insert(0, list(substring(line, 0, station - blend).coords))
        else:
            parts.append(list(substring(line, station + blend, line.length).coords))
    fitted = shapely.LineString([xy for part in parts for xy in part])
    if fitted.is_simple and fitted.distance(road) >= width / 2:
        return fitted
    return None


def fit_roadside_walks(paths, nodes, eligible, surfaces):
    """Return replacement axes only where existing junctions stay connected."""
    if not eligible:
        return {}
    roads = [
        (axis, area, width)
        for (_, width), group in surfaces.items()
        for axis, area in group
    ]
    if not roads:
        return {}
    index = shapely.STRtree([axis for axis, _, _ in roads])
    ids = sorted(eligible)
    pairs = index.query(
        [paths[i][1] for i in ids],
        predicate="dwithin",
        distance=[paths[i][2] / 2 for i in ids],
    )
    walks = None
    replacements = {}
    ambiguous = set()
    for i, j in pairs.T:
        path = ids[i]
        material, line, width, blocked = paths[path]
        axis, area, road_width = roads[j]
        fitted = _fit_walk(line, width, axis, area, road_width, nodes)
        if fitted is None:
            continue
        if walks is None:
            walks = shapely.STRtree([p[1] for p in paths])
        if any(
            other != path and fitted.disjoint(replacements.get(other, paths[other])[1])
            for other in walks.query(line, predicate="intersects")
        ):
            continue
        if set(index.query(line, predicate="intersects")) != set(
            index.query(fitted, predicate="intersects")
        ):
            continue
        if path in replacements:
            ambiguous.add(path)
        replacements[path] = material, fitted, width, blocked
    return {i: value for i, value in replacements.items() if i not in ambiguous}
