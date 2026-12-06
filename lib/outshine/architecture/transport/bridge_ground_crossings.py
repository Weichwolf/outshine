"""Prepare shared ground contacts on mapped carriageway approaches."""

from dataclasses import dataclass

import shapely

from outshine.terrain.ground_surface import ROAD_AXIS_SNAP_M, at_grade_width, route_area

from .route_graph import NON_PUBLIC


@dataclass(frozen=True, slots=True)
class GroundCrossings:
    paths: dict[shapely.Geometry, shapely.Geometry]
    seams: tuple[shapely.LineString, ...]

    @property
    def footprint(self):
        return shapely.union_all(tuple(self.paths.values()))


def ground_crossings(footprint, replacements, paths, separated):
    if not replacements:
        return GroundCrossings({}, ())
    ground = shapely.line_merge(shapely.union_all([row.axis for row in replacements]))
    axes = shapely.get_parts(ground)
    index = shapely.STRtree(axes)
    boundary = footprint.boundary
    shared, seams = {}, []
    for axis, tags in paths:
        if (
            tags.get("class") != "path"
            or tags.get("subclass") not in {"footway", "path", "pedestrian"}
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or (width := at_grade_width(tags)) is None
        ):
            continue
        for part in shapely.get_parts(axis):
            if part.geom_type != "LineString" or not part.crosses(footprint):
                continue
            matches = index.query(part, "crosses")
            if len(matches) != 1:
                continue
            crossing = part.intersection(axes[matches[0]])
            if crossing.geom_type != "Point" or not footprint.contains(crossing):
                continue
            centre = part.intersection(footprint)
            if centre.geom_type != "LineString" or part.boundary.intersects(footprint):
                continue
            strip = route_area(part, width)
            area = strip.intersection(footprint)
            if area.is_empty or area.intersects(separated):
                continue
            edges = shapely.get_parts(shapely.line_merge(boundary.intersection(strip)))
            if len(edges) != 2 or any(
                edge.geom_type != "LineString" or edge.length <= ROAD_AXIS_SNAP_M
                for edge in edges
            ):
                continue
            shared[axis] = shared[axis].union(area) if axis in shared else area
            seams.extend(edges)
    return GroundCrossings(shared, tuple(seams))
