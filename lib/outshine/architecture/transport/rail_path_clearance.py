"""Resolve ground paths that would interrupt an operating railway."""

from functools import cache

import shapely

from outshine.terrain.ground_surface import at_grade_width

from .rail_parameters import BALLAST_WIDTH, RAIL_CONTACT_TOLERANCE_M, TRACK_HALF_WIDTH
from .route_graph import NON_PUBLIC, _attributes


def _unserved_steps(geometry, tracks, connections):
    for flight in shapely.get_parts(geometry):
        ends = shapely.get_parts(flight.boundary)
        hits, _ = tracks.query(ends, "dwithin", distance=BALLAST_WIDTH / 2)
        for i in hits:
            paths = connections()
            nearby = paths.query(ends[i], "dwithin", distance=RAIL_CONTACT_TOLERANCE_M)
            if not any(paths.geometries[j] != flight for j in nearby):
                yield shapely.normalize(shapely.set_precision(flight, 1e-6))
                break


def fit_railside_paths(paved, rail_courses):
    """Leave public crossings and connected station access to their own planners."""

    @cache
    def connections():
        return shapely.STRtree(
            shapely.get_parts(
                [g for g, tags in paved if at_grade_width(tags) is not None]
            )
        )

    tracks = shapely.STRtree([axis for _, axis in rail_courses])
    retained, omitted_steps = [], set()
    for geometry, tags in paved:
        kind = tags.get("class")
        steps = kind == "path" and tags.get("subclass") == "steps"
        closed = (
            kind == "path"
            and tags.get("access") in NON_PUBLIC
            and tags.get("subclass") != "platform"
            and not _attributes(tags).public_modes
        )
        if (
            (kind == "path_construction" or closed or steps)
            and (width := at_grade_width(tags)) is not None
            and geometry.geom_type in ("LineString", "MultiLineString")
        ):
            if steps:
                omitted_steps.update(_unserved_steps(geometry, tracks, connections))
            else:
                reach = TRACK_HALF_WIDTH + width / 2
                nearby = tracks.query(geometry, "dwithin", distance=reach)
                if nearby.size:
                    clearance = shapely.union_all(
                        shapely.buffer(tracks.geometries[nearby], reach)
                    )
                    geometry = geometry.difference(clearance)
                    if geometry.is_empty:
                        continue
        retained.append((geometry, tags))
    return retained, omitted_steps
