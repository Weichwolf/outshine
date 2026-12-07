"""Join walking crossings and street ends to carried ground approaches."""

from dataclasses import dataclass

import shapely

from outshine.terrain.ground_surface import (
    MINIMUM_CARRIED_AXIS_OVERLAP_M,
    ROAD_AXIS_SNAP_M,
    at_grade_width,
    ground_route_source,
    route_area,
)

from .road_grades import GRADE_LIMITS, carriageway_width
from .route_graph import NON_PUBLIC, _attributes


@dataclass(frozen=True, slots=True)
class GroundRoadContact:
    inside: shapely.LineString
    outside: shapely.LineString
    seam: shapely.LineString
    width: float
    grade: float


@dataclass(frozen=True, slots=True)
class GroundWalkCrossing:
    source: shapely.Geometry
    pavement: shapely.Geometry
    approaches: shapely.Geometry
    seams: tuple[shapely.LineString, shapely.LineString]
    course: shapely.LineString
    span: shapely.LineString
    width: float
    replaceable_source: int | str | shapely.LineString | None


@dataclass(frozen=True, slots=True)
class GroundCrossings:
    joins: dict[shapely.Geometry, shapely.Geometry]
    seams: tuple[shapely.LineString, ...]
    road_ends: tuple[GroundRoadContact, ...] = ()
    walks: tuple[GroundWalkCrossing, ...] = ()

    @property
    def footprint(self):
        return shapely.union_all(tuple(self.joins.values()))

    def separate(self, below):
        joins = self.joins.copy()
        for walk in below:
            joins[walk.source] = joins[walk.source].difference(walk.pavement)
        walks = tuple(walk for walk in self.walks if walk not in below)
        seams = {end.seam for end in self.road_ends}
        seams.update(edge for walk in walks for edge in walk.seams)
        return GroundCrossings(
            joins,
            tuple(edge for edge in self.seams if edge in seams),
            self.road_ends,
            walks,
        )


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


def _crosses_carried_road(part, footprint, index):
    matches = index.query(part, "crosses")
    if len(matches) != 1 or part.boundary.intersects(footprint):
        return False
    crossing = part.intersection(index.geometries[matches[0]])
    return crossing.geom_type == "Point" and footprint.contains(crossing)


def _road_ports(part, centre, footprint, seams, width, grade):
    leads = shapely.get_parts(part.difference(footprint))
    if len(leads) != len(seams) or any(g.geom_type != "LineString" for g in leads):
        return ()
    ports = []
    for lead in leads:
        first, last = shapely.get_point(lead, [0, -1])
        matches = [
            seam
            for seam in seams
            if first.dwithin(seam, ROAD_AXIS_SNAP_M)
            != last.dwithin(seam, ROAD_AXIS_SNAP_M)
        ]
        if len(matches) != 1:
            return ()
        (seam,) = matches
        if last.dwithin(seam, ROAD_AXIS_SNAP_M):
            lead = shapely.reverse(lead)
        ports.append(GroundRoadContact(centre, lead, seam, width, grade))
    return tuple(ports) if len({port.seam for port in ports}) == len(seams) else ()


def ordinary_crosswalk(tags):
    return (
        tags.get("class") == "path"
        and tags.get("subclass") == "footway"
        and tags.keys() <= {"class", "subclass", "surface", "id", "footway"}
    )


def ground_crossings(
    footprint, replacements, paths, separated, *, vehicle_mode, through_streets=False
):
    if not replacements:
        return GroundCrossings({}, ())
    ground = shapely.line_merge(shapely.union_all([row.axis for row in replacements]))
    axes = shapely.get_parts(ground)
    index = shapely.STRtree(axes)
    boundary = footprint.boundary
    shared, seams, road_ends, walks = {}, [], [], []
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
            road_end = driving and _ground_road_end(part, footprint, index, width)
            if not road_end and (
                (driving and not through_streets)
                or not _crosses_carried_road(part, footprint, index)
            ):
                continue
            centre = part.intersection(footprint)
            if centre.geom_type != "LineString":
                continue
            strip = route_area(part, width)
            area = strip.intersection(footprint)
            if area.is_empty or area.intersects(separated):
                continue
            edges = shapely.get_parts(shapely.line_merge(boundary.intersection(strip)))
            if len(edges) != (1 if road_end else 2) or any(
                edge.geom_type != "LineString" or edge.length <= ROAD_AXIS_SNAP_M
                for edge in edges
            ):
                continue
            if driving:
                ports = _road_ports(
                    part, centre, footprint, edges, width, GRADE_LIMITS[kind]
                )
                if not ports:
                    continue
                road_ends.extend(ports)
            else:
                approaches = strip.intersection(footprint.buffer(width))
                owner = (
                    ground_route_source(part, tags)
                    if ordinary_crosswalk(tags)
                    else None
                )
                walks.append(
                    GroundWalkCrossing(
                        axis, area, approaches, tuple(edges), part, centre, width, owner
                    )
                )
            shared[axis] = shared[axis].union(area) if axis in shared else area
            seams.extend(edges)
    return GroundCrossings(shared, tuple(seams), tuple(road_ends), tuple(walks))
