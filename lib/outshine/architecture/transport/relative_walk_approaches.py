from collections import defaultdict
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    at_grade_width,
    ground_route_source,
    path_material,
    path_width,
    route_area,
)

from .road_grade_contacts import pavement_route_profile, profile_grade, surface_index
from .route_class import route_storey
from .route_graph import NON_PUBLIC

ROUND_SEGMENTS = 16


@dataclass(frozen=True, slots=True)
class RelativeWalkApproach:
    source: int | str | shapely.LineString
    source_layer: int
    course: shapely.LineString
    footprint: shapely.Polygon
    material: str
    width: float
    axis: shapely.LineString
    terminal: shapely.Point
    walking_profile: shapely.LineString | None = None

    @property
    def centreline_grade(self):
        if self.walking_profile is None:
            return None
        return profile_grade(self.walking_profile)

    def frontage_space(self):
        return self.course.buffer(
            _clearance_radius(self.width) + 4 * CONTACT_TOLERANCE_M,
            cap_style="flat",
            quad_segs=ROUND_SEGMENTS,
        )


def relative_walk_layer(tags):
    layer = str(tags.get("layer", 0))
    if (
        layer.startswith("-")
        and layer[1:].isdecimal()
        and int(layer) < 0
        and tags.get("class") == "path"
        and tags.get("subclass") in {"footway", "pedestrian", "path"}
        and not tags.get("brunnel")
        and not any(route_storey(tags))
    ):
        return int(layer)
    return None


def _walk_bypass(gap, start, stop, centre_space, free, width):
    if not free.covers(gap):
        return None
    vicinity = gap.buffer(width)
    border = shapely.line_merge(centre_space.boundary.intersection(vicinity))
    ends = shapely.points([start, stop])
    options = []
    for line in shapely.get_parts(border):
        if line.geom_type != "LineString" or not np.all(
            shapely.dwithin(ends, line, CONTACT_TOLERANCE_M)
        ):
            continue
        first, last = shapely.line_locate_point(line, ends)
        piece = substring(line, first, last)
        if piece.geom_type == "LineString":
            options.append(piece)
        if line.is_closed and first != last:
            lower, higher = sorted((first, last))
            tail = substring(line, higher, line.length)
            head = substring(line, 0, lower)
            other = shapely.LineString([*tail.coords, *list(head.coords)[1:]])
            options.append(other if first > last else other.reverse())
    if not options:
        return None
    shortest = min(options, key=lambda part: (part.length, part.wkb))
    return (*shortest.coords[1:-1],)


def _clearance_radius(width):
    # Chords of the polygonal buffer must clear the swept half-width.
    return width / (2 * np.cos(np.pi / (4 * ROUND_SEGMENTS)))


def _reachable_courses(axis, joined, centre_space, free, width):
    parts = []
    for part in shapely.get_parts(axis.intersection(centre_space)):
        if part.geom_type != "LineString" or part.length <= CONTACT_TOLERANCE_M:
            continue
        start, stop = shapely.line_locate_point(axis, shapely.get_point(part, [0, -1]))
        parts.append((min(start, stop), part if start < stop else part.reverse()))
    ordered = [part for _, part in sorted(parts, key=lambda row: row[0])]
    for port in joined:
        forward = shapely.dwithin(port, shapely.get_point(axis, 0), CONTACT_TOLERANCE_M)
        runs = ordered if forward else [run.reverse() for run in reversed(ordered)]
        if not runs or not shapely.dwithin(
            port, shapely.get_point(runs[0], 0), CONTACT_TOLERANCE_M
        ):
            continue
        points = list(runs[0].coords)
        for run in runs[1:]:
            start, stop = points[-1], run.coords[0]
            first, last = shapely.line_locate_point(axis, shapely.points([start, stop]))
            gap = substring(axis, first, last)
            bypass = _walk_bypass(gap, start, stop, centre_space, free, width)
            if bypass is None:
                break
            points.extend(bypass)
            points.extend(run.coords)
        course = shapely.LineString(points)
        yield course, port
        if shapely.dwithin(
            joined, shapely.get_point(course, -1), CONTACT_TOLERANCE_M
        ).any():
            return


def relative_walk_approaches(routes, roads, extent, reserved):
    walks = shapely.union_all([roads[name] for name in PAVED_WALK_MATERIALS])
    if walks.is_empty:
        return ()
    accessible = [
        (geometry, tags)
        for geometry, tags in routes
        if geometry.intersects(extent)
        and tags.get("access") not in NON_PUBLIC
        and tags.get("foot") not in NON_PUBLIC
    ]
    port_index = shapely.STRtree(
        [
            route_area(geometry.intersection(extent), width)
            for geometry, tags in accessible
            if tags.get("class") == "path"
            and tags.get("subclass") in {"footway", "pedestrian", "path"}
            and (width := at_grade_width(tags)) is not None
            and geometry.geom_type.endswith("LineString")
        ]
    )
    contacts = walks.buffer(CONTACT_TOLERANCE_M)
    shapely.prepare(contacts)
    free = extent.difference(reserved)
    centre_space = {}
    approaches = []
    for geometry, tags in accessible:
        layer = relative_walk_layer(tags)
        if layer is None:
            continue
        width = path_width(tags)
        if width not in centre_space:
            centre_space[width] = extent.difference(
                reserved.buffer(_clearance_radius(width), quad_segs=ROUND_SEGMENTS)
            )
        for axis in shapely.get_parts(shapely.line_merge(geometry)):
            if axis.geom_type != "LineString" or axis.is_empty or axis.is_closed:
                continue
            ports = shapely.points([axis.coords[0], axis.coords[-1]])
            hits, _ = port_index.query(ports, "dwithin", distance=CONTACT_TOLERANCE_M)
            mapped = ports[np.unique(hits)]
            joined = mapped[shapely.covers(contacts, mapped)]
            if not len(joined):
                continue
            observed_axis = shapely.normalize(axis)
            for run, port in _reachable_courses(
                axis, joined, centre_space[width], free, width
            ):
                if not run.is_simple:
                    continue
                footprint = shapely.union_all(
                    [
                        run.buffer(
                            width / 2, cap_style="flat", quad_segs=ROUND_SEGMENTS
                        ),
                        port.buffer(width / 2),
                    ]
                ).intersection(free)
                if footprint.geom_type != "Polygon" or not footprint.intersects(
                    contacts
                ):
                    continue
                approaches.append(
                    RelativeWalkApproach(
                        ground_route_source(observed_axis, tags),
                        layer,
                        shapely.normalize(run),
                        footprint,
                        path_material(tags),
                        width,
                        observed_axis,
                        shapely.get_point(run, -1),
                    )
                )
    return tuple(approaches)


def relative_walk_crossing_paths(routes, approaches, pavement):
    by_axis = defaultdict(list)
    for approach in approaches:
        if approach.material in PAVED_WALK_MATERIALS:
            by_axis[approach.source, approach.axis].append(approach.terminal)
    paired = {key: ends for key, ends in by_axis.items() if len(ends) == 2}
    if not paired:
        return

    for geometry, tags in routes:
        if relative_walk_layer(tags) is None or not geometry.intersects(pavement):
            continue
        width = path_width(tags)
        for line in shapely.get_parts(shapely.line_merge(geometry)):
            if line.geom_type != "LineString" or line.is_empty:
                continue
            axis = shapely.normalize(line)
            source = ground_route_source(axis, tags)
            ends = paired.get((source, axis))
            if not ends:
                continue
            if not np.all(
                shapely.dwithin(
                    ends, pavement, _clearance_radius(width) + CONTACT_TOLERANCE_M
                )
            ):
                continue
            start, stop = sorted(shapely.line_locate_point(axis, ends))
            if start < width / 2 or stop + width / 2 > axis.length:
                continue
            course = substring(axis, start - width / 2, stop + width / 2)
            if course.is_simple:
                yield course, tags, width, source


def measure_relative_walks(approaches, ground_mesh):
    if not approaches:
        return
    points, triangles = [], []
    offset = 0
    for material in (*PAVED_WALK_MATERIALS, "unpaved path"):
        vertices, faces = ground_mesh(material)
        if not len(faces):
            continue
        used, local = np.unique(faces, return_inverse=True)
        points.append(vertices[used])
        triangles.append(local.reshape(-1, 3) + offset)
        offset += len(used)
    if not points:
        yield from approaches
        return
    mesh = Mesh(np.concatenate(points), np.concatenate(triangles))
    index = surface_index(mesh)
    for approach in approaches:
        profile = pavement_route_profile(mesh, index, approach.course)
        yield replace(approach, walking_profile=profile)
