"""Join walking crossings and street ends to carried ground approaches."""

from dataclasses import dataclass

import shapely

from outshine.terrain.ground_surface import (
    MINIMUM_CARRIED_AXIS_OVERLAP_M,
    ROAD_AXIS_SNAP_M,
    at_grade_width,
    route_area,
)

from .road_grades import GRADE_LIMITS, carriageway_width
from .route_graph import NON_PUBLIC, _attributes


@dataclass(frozen=True, slots=True)
class GroundRoadContact:
    inside: shapely.LineString
    outside: shapely.LineString | None
    seam: shapely.LineString
    width: float
    grade: float


@dataclass(frozen=True, slots=True)
class GroundCrossings:
    joins: dict[shapely.Geometry, shapely.Geometry]
    seams: tuple[shapely.LineString, ...]
    road_ends: tuple[GroundRoadContact, ...] = ()

    @property
    def footprint(self):
        return shapely.union_all(tuple(self.joins.values()))


def _ground_road_end(part, footprint, index, width):
    ends = tuple(shapely.Point(xy) for xy in (part.coords[0], part.coords[-1]))
    joined = [end for end in ends if footprint.contains(end)]
    if len(joined) != 1 or sum(footprint.covers(end) for end in ends) != 1:
        return False
    end = joined[0]
    matches = index.query(end, "dwithin", distance=width / 2)
    if len(matches) != 1:
        return False
    carried = index.geometries[matches[0]]
    reach = min(width, part.length / 2)
    lead = part.interpolate(reach if end == ends[0] else -reach)
    if lead.distance(carried) <= end.distance(carried) + ROAD_AXIS_SNAP_M:
        return False
    band = carried.buffer(ROAD_AXIS_SNAP_M, cap_style="flat")
    return part.intersection(band).length < MINIMUM_CARRIED_AXIS_OVERLAP_M


def ground_crossings(footprint, replacements, paths, separated, *, vehicle_mode):
    if not replacements:
        return GroundCrossings({}, ())
    ground = shapely.line_merge(shapely.union_all([row.axis for row in replacements]))
    axes = shapely.get_parts(ground)
    index = shapely.STRtree(axes)
    boundary = footprint.boundary
    shared, seams, road_ends = {}, [], []
    for axis, tags in paths:
        kind = tags.get("class")
        walking = (
            kind == "path"
            and tags.get("subclass") in {"footway", "path", "pedestrian"}
            and tags.get("access") not in NON_PUBLIC
            and tags.get("foot") not in NON_PUBLIC
        )
        driving = (
            kind in GRADE_LIMITS and vehicle_mode in _attributes(tags).public_modes
        )
        if not (walking or driving) or (width := at_grade_width(tags)) is None:
            continue
        if driving:
            width = carriageway_width(tags)
        for part in shapely.get_parts(axis):
            if part.geom_type != "LineString" or not part.crosses(footprint):
                continue
            if driving:
                if not _ground_road_end(part, footprint, index, width):
                    continue
            else:
                matches = index.query(part, "crosses")
                if len(matches) != 1:
                    continue
                crossing = part.intersection(axes[matches[0]])
                if crossing.geom_type != "Point" or not footprint.contains(crossing):
                    continue
            centre = part.intersection(footprint)
            if centre.geom_type != "LineString" or (
                walking and part.boundary.intersects(footprint)
            ):
                continue
            strip = route_area(part, width)
            area = strip.intersection(footprint)
            if area.is_empty or area.intersects(separated):
                continue
            edges = shapely.get_parts(shapely.line_merge(boundary.intersection(strip)))
            if len(edges) != (1 if driving else 2) or any(
                edge.geom_type != "LineString" or edge.length <= ROAD_AXIS_SNAP_M
                for edge in edges
            ):
                continue
            shared[axis] = shared[axis].union(area) if axis in shared else area
            seams.extend(edges)
            if driving:
                lead = part.difference(footprint)
                if lead.geom_type != "LineString":
                    lead = None
                elif not shapely.get_point(lead, 0).dwithin(edges[0], ROAD_AXIS_SNAP_M):
                    lead = shapely.reverse(lead)
                road_ends.append(
                    GroundRoadContact(centre, lead, edges[0], width, GRADE_LIMITS[kind])
                )
    return GroundCrossings(shared, tuple(seams), tuple(road_ends))
