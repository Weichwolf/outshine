"""Fit a walk into nearby pavement while preserving the upstream ramp seam."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.polygons import polygons
from outshine.geometry.route_sections import route_sections
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    at_grade_width,
    cut_terrain,
    replace_terrain_patch,
)

from .bridge_junctions import patch_mesh
from .passage_pavement import MAXIMUM_GRADE
from .paved_walk_routes import find_paved_walk
from .pavement_crossing_fit import CROSSING_CROSSFALL
from .pavement_junction_fit import JUNCTION_BUDGET, fit_walk_grades
from .relative_walk_approaches import ROUND_SEGMENTS, _clearance_radius
from .retaining_contacts import pavement_retaining_contacts, split_retaining_edges
from .road_grade_contacts import (
    pavement_edge_profile,
    pavement_seam_step,
    surface_index,
)
from .road_grades import SHOULDER_GRADE
from .route_graph import _attributes
from .walk_approach_grades import PASSAGE_WIDTH_M

_RECEIVING_REACH = 1.25


@dataclass(frozen=True, slots=True)
class ReceivingWalkLayout:
    axis: shapely.LineString
    footprint: shapely.Polygon
    seam: shapely.LineString
    retained: shapely.LineString
    width: float
    branch: shapely.LineString | None = None


@dataclass(frozen=True, slots=True)
class ReceivingWalkFit:
    layout: ReceivingWalkLayout
    floor: Mesh
    walls: tuple


def _receiving_strips(receiving, section):
    """Measure usable width across pavement seams before selecting a centre."""
    spans = []
    for part in shapely.get_parts(receiving.intersection(section)):
        if part.geom_type == "LineString" and not part.is_empty:
            ends = shapely.get_point(part, [0, -1])
            spans.append(sorted(shapely.line_locate_point(section, ends)))
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1] + CONTACT_TOLERANCE_M:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    for start, end in merged:
        if end - start > PASSAGE_WIDTH_M:
            yield section.interpolate((start + end) / 2).coords[0]


def _receiving_ports(origin, receiving, routes, width, reach):
    candidates = []
    for axis, tags in routes:
        if (
            tags.get("class") != "path"
            or at_grade_width(tags) is None
            or "walk" not in _attributes(tuple(tags.items())).public_modes
        ):
            continue
        for line in shapely.get_parts(axis):
            if line.geom_type != "LineString" or not line.dwithin(origin, width):
                continue
            station = line.project(origin)
            for direction in (-1, 1):
                target = station + direction * reach
                if not 0 <= target <= line.length:
                    continue
                position = np.asarray(line.interpolate(target).coords[0])
                forward = position - np.asarray(line.interpolate(station).coords[0])
                length = np.linalg.norm(forward)
                if length <= CONTACT_TOLERANCE_M:
                    continue
                unit = forward / length
                lateral = unit[::-1] * [-1, 1]
                section = shapely.LineString(
                    position + np.array([[-1], [1]]) * width * lateral
                )
                for goal in _receiving_strips(receiving, section):
                    candidates.append(
                        (
                            float(np.linalg.norm(np.subtract(goal, origin.coords[0]))),
                            goal,
                            unit,
                            line.length - target if direction > 0 else target,
                        )
                    )
    # Prefer the longer continuation when the exits are equally close.
    if not candidates:
        return []
    nearest = min(row[0] for row in candidates)
    candidates.sort(
        key=lambda row: (
            round((row[0] - nearest) / (2 * CONTACT_TOLERANCE_M)),
            -row[3],
            row[1],
        ),
    )
    return [row[:3] for row in candidates]


def _receiving_turn(toe, direction, goal, forward, width):
    """Continue the ramp axis to the receiver before turning onto it."""
    axes = np.column_stack((direction, -forward))
    if abs(np.linalg.det(axes)) <= 1e-8:
        return None
    run, reach = np.linalg.solve(axes, toe - goal)
    if PASSAGE_WIDTH_M / 2 <= run <= width and reach >= PASSAGE_WIDTH_M / 2:
        return toe - run * direction
    return None


def receiving_walk_layouts(floor, routes, walks, occupied, reverse, *, previous=None):
    route = floor.route
    line = route.line.reverse() if reverse else route.line
    sections = route.sections[::-1, ::-1] if reverse else route.sections
    stations = route.station[-1] - route.station[::-1] if reverse else route.station
    width = float(np.linalg.norm(sections[0, 1] - sections[0, 0]))
    if width <= PASSAGE_WIDTH_M or line.length < 6 * width:
        return
    origin = shapely.Point(line.coords[0])
    local = origin.buffer(8 * width)
    available = walks.intersection(local).difference(floor.footprint, grid_size=1e-6)
    receiving = shapely.union_all(
        [p for p in polygons(available) if p.dwithin(origin, width / 2)]
    )
    if receiving.is_empty:
        return
    depths = (1,) if previous is None else (4, 3, 2)
    ports = [
        port
        for depth in depths
        for port in _receiving_ports(
            origin, receiving, routes, width, depth * _RECEIVING_REACH * width
        )[:4]
    ]
    if not ports:
        return
    levels = route.level_intervals
    limit = (
        line.length - levels[-1][1]
        if reverse and levels
        else levels[0][0]
        if levels
        else line.length
    )
    seats = np.flatnonzero((stations >= 4 * width) & (stations + width < limit))
    if not len(seats):
        return
    toe = np.asarray(origin.coords[0])
    direction = np.asarray(line.coords[1]) - toe
    direction /= np.linalg.norm(direction)
    preferred = width * np.array([5, 6, 7])
    if previous is not None:
        preferred = np.r_[line.project(previous.seam.centroid), preferred]
        former_port = shapely.Point(previous.axis.coords[-1])
        receiving_direction = np.asarray(former_port.coords[0]) - toe
        ports = [
            port
            for port in ports
            if (np.asarray(port[1]) - toe) @ receiving_direction > 0
        ]
        former_sweep = former_port.buffer(_clearance_radius(PASSAGE_WIDTH_M))
    for row in dict.fromkeys(
        seats[np.argmin(abs(stations[seats, None] - preferred), axis=0)]
    ):
        seat = shapely.LineString(sections[row])
        prefix = substring(line, 2 * width, stations[row]).reverse()
        tail = substring(line, stations[row], line.length)
        former = shapely.union_all(
            shapely.polygons(
                np.concatenate((sections[:row], sections[1 : row + 1, ::-1]), axis=1)
            ),
            grid_size=1e-6,
        )
        for _, goal, forward in ports:
            throats = (
                toe - width / 2 * direction,
                toe + width * (0.65 * direction + 0.12 * forward),
            )
            # Keep the intersection of both walking axes accessible when
            # a diagonal shortcut would bypass the adjoining footway.
            turn = _receiving_turn(toe, direction, goal, forward, width)
            if turn is not None:
                throats = (turn, *throats)
            neighbour = receiving.intersection(origin.buffer(3 * width)).buffer(0)
            retained = floor.footprint.difference(former, grid_size=1e-6)
            if occupied.intersection(former).area > 1e-6:
                continue
            for throat in throats:
                axis = shapely.LineString([*prefix.coords, throat, goal])
                extension = axis.buffer(width / 2, quad_segs=ROUND_SEGMENTS).difference(
                    retained
                )
                area = shapely.union_all([former, extension, neighbour], grid_size=1e-6)
                area = area.difference(occupied, grid_size=1e-6).buffer(0)
                if area.geom_type != "Polygon" or (
                    previous is not None and not area.covers(former_sweep)
                ):
                    continue
                domain = area.union(floor.footprint)
                if domain.buffer(CONTACT_TOLERANCE_M).covers(
                    axis.buffer(_clearance_radius(PASSAGE_WIDTH_M))
                ):
                    yield ReceivingWalkLayout(axis, area, seat, tail, width)


def receiving_fork(layout, walks, occupied):
    """Continue the receiving pavement across the turn while it stays clear."""
    turn, goal = np.asarray(layout.axis.coords[-2:])
    direction = turn - goal
    length = np.linalg.norm(direction)
    if length < PASSAGE_WIDTH_M:
        return None
    direction /= length
    incoming = shapely.LineString(layout.axis.coords[:-1])
    clearance = _clearance_radius(PASSAGE_WIDTH_M)
    available = walks.buffer(CONTACT_TOLERANCE_M)
    for depth in (4, 3, 2, 1):
        reach = depth * _RECEIVING_REACH * layout.width
        branch = shapely.LineString([turn, turn + reach * direction])
        if not branch.intersection(incoming).equals(shapely.Point(turn)):
            continue
        if not available.covers(branch.buffer(clearance)):
            continue
        panel = branch.buffer(layout.width / 2, quad_segs=ROUND_SEGMENTS)
        if panel.intersects(occupied):
            continue
        area = layout.footprint.union(panel, grid_size=1e-6)
        return replace(layout, footprint=area, branch=branch)
    return None


def fit_receiving_floor(layout, ramp, ground, retained_walks):
    axis, area, seam = layout.axis, layout.footprint, layout.seam
    native = ramp.surface.mesh
    native_edges = shapely.boundary(
        shapely.polygons(native.vertices[native.triangles, :2])
    )
    profile = pavement_edge_profile(native, surface_index(native), seam)
    if profile is None:
        return None
    start, end = np.asarray(seam.coords)
    along = (end - start) / seam.length
    frame = np.stack((along, along[::-1] * [-1, 1]))

    def local(geometry):
        return shapely.transform(
            geometry,
            lambda xy: (
                (xy[:, :1] - start[0]) * frame[:, 0]
                + (xy[:, 1:] - start[1]) * frame[:, 1]
            ),
        )

    supports = local(native_edges[shapely.intersects(native_edges, seam)])
    seam, area = local(seam), local(area)
    xy = np.asarray(local(axis).coords)
    directions = np.diff(xy, axis=0)
    directions /= np.linalg.norm(directions, axis=1)[:, None]
    legs = shapely.linestrings(np.stack((xy[:-1], xy[1:]), axis=1))
    if layout.branch is not None:
        branch = local(layout.branch)
        legs = np.append(legs, branch)
        directions = np.vstack(
            (directions, np.diff(branch.coords, axis=0) / branch.length)
        )
    sweeps = shapely.buffer(
        legs, _clearance_radius(PASSAGE_WIDTH_M) + 0.015, quad_segs=ROUND_SEGMENTS
    )
    # A coarse triangle can couple incompatible slopes across a turn.
    # At a fork also try four cells across the shared landing.
    origin = xy[0]
    breaks = (seam, *supports, *shapely.boundary(sweeps))
    pitches = (0.3, 0.25, 0.15) if layout.branch is not None else (0.3, 0.15)
    for pitch in pitches:
        lattice = patch_mesh(
            area,
            lambda xy: np.zeros(len(xy)),
            origin,
            pitch * layout.width,
            breaks=breaks,
        )
        if not 0 < len(lattice.vertices) <= JUNCTION_BUDGET.max_vertices:
            return None
        xy = lattice.vertices[:, :2]
        points = shapely.points(xy)
        on_seam = shapely.dwithin(points, seam, 4 * CONTACT_TOLERANCE_M)
        contact = shapely.dwithin(points, area.boundary, CONTACT_TOLERANCE_M)
        world = xy @ frame + start
        outside = retained_walks.difference(ramp.footprint, grid_size=1e-6).buffer(-0.1)
        on_walk = shapely.intersects_xy(outside, *world.T)
        swept = shapely.intersects_xy(shapely.union_all(sweeps), *xy.T)
        ramp_height = ramp.surface.partition_heights(world)
        on_ramp = np.isfinite(ramp_height)
        retained_ramp = ramp.footprint.difference(layout.footprint, grid_size=1e-6)
        joins_retained = shapely.dwithin(
            shapely.points(world), retained_ramp, 4 * CONTACT_TOLERANCE_M
        )
        pinned = on_seam | (contact & (on_walk | joins_retained) & ~swept)
        prior = ground.heights(world)
        prior[on_ramp] = ramp_height[on_ramp]
        if not on_seam.any():
            return None
        knots = np.asarray(profile.coords)
        prior[on_seam] = np.interp(
            xy[on_seam, 0], (knots[:, :2] - start) @ along, knots[:, 2]
        )
        if not np.isfinite(prior).all():
            return None
        mesh = Mesh(np.c_[xy, prior], lattice.triangles)
        frames = np.stack((directions, directions[:, ::-1] * [-1, 1]), axis=1)
        dz = fit_walk_grades(
            mesh,
            area,
            tuple(zip(sweeps, frames, strict=True)),
            pinned,
            layout.width,
            MAXIMUM_GRADE - 0.0002,
            CROSSING_CROSSFALL - 0.0002,
            surface_grade=SHOULDER_GRADE,
            # Bound diagonal falls in the verge between the three arms.
            surface_frames=2 if layout.branch is not None else 1,
        )
        if dz is not None:
            return Mesh(np.c_[world, prior + dz], mesh.triangles)
    return None


def _approach_walk(layout, surfaces, *, origin=None, destination=None):
    if origin is None:
        origin = layout.retained.interpolate(2 * layout.width)
    if destination is None:
        destination = layout.axis.coords[-1]
    retained = substring(layout.retained, 0, 3 * layout.width)
    envelope = layout.axis.union(retained).buffer(layout.width)
    panels = []
    for name in PAVED_WALK_MATERIALS:
        vertices, faces = crop_triangles(*surfaces[name], envelope.bounds)
        panels.append(vertices[faces])
    panels = np.concatenate(panels)
    geometry = shapely.polygons(panels[:, :, :2])
    domain = shapely.union_all(geometry[shapely.area(geometry) > 1e-10])
    points = panels.reshape(-1, 3)
    return find_paved_walk(
        Mesh(points, np.arange(len(points)).reshape(-1, 3)),
        domain.intersection(envelope),
        origin.coords[0],
        destination,
        width=PASSAGE_WIDTH_M,
        maximum_grade=MAXIMUM_GRADE,
        maximum_crossfall=CROSSING_CROSSFALL,
        maximum_sites=1024,
        maximum_traces=96,
        guides=(retained, layout.axis),
    )


def stage_receiving_walk(layout, ramp, ground, walks, surfaces, *, previous=None):
    floor = fit_receiving_floor(layout, ramp, ground, walks)
    if floor is None:
        return None
    step = pavement_seam_step(floor, ramp.surface.mesh, layout.seam)
    if step is None or step > CONTACT_TOLERANCE_M:
        return None
    area = layout.footprint
    material = ramp.route.material
    staged = {
        name: cut_terrain(vertices, faces, area)
        for name, (vertices, faces) in surfaces.items()
        if name in (*PAVED_WALK_MATERIALS, *SOIL_MATERIALS) and name != material
    }
    staged[material] = replace_terrain_patch(
        *surfaces[material], floor.vertices, floor.triangles, footprint=area
    )
    assembled = surfaces | staged
    if (
        _approach_walk(layout, assembled) is None
        or _approach_walk(layout, surfaces) is not None
    ):
        return None
    if (
        previous is not None
        and _approach_walk(
            layout,
            assembled,
            origin=previous.retained.interpolate(2 * previous.width),
            destination=previous.axis.coords[-1],
        )
        is None
    ):
        return None
    if layout.branch is not None:
        arm = replace(
            layout,
            axis=shapely.LineString(
                [*layout.axis.coords[:-1], layout.branch.coords[-1]]
            ),
        )
        if _approach_walk(arm, assembled) is None:
            return None
    bounds = area.buffer(layout.width).bounds
    panels = []
    for name, mesh in surfaces.items():
        if name in ("road", *PAVED_WALK_MATERIALS, *SOIL_MATERIALS):
            v, f = crop_triangles(*mesh, bounds)
            panels.append(v[f])
    p = np.concatenate(panels)
    valid = shapely.area(shapely.polygons(p[:, :, :2])) > 1e-10
    points = p[valid].reshape(-1, 3)
    native = Mesh(points, np.arange(len(points)).reshape(-1, 3))
    contact = area.boundary.difference(layout.seam.buffer(4 * CONTACT_TOLERANCE_M))
    walls = pavement_retaining_contacts(
        floor, native, contact.buffer(CONTACT_TOLERANCE_M)
    )
    if walls is None:
        return None
    return ReceivingWalkFit(layout, floor, walls)


def join_receiving_ramp(ramp, walls, fit, extent, reverse):
    layout = fit.layout
    line = shapely.LineString([*layout.axis.coords[::-1], *layout.retained.coords[1:]])
    seat = ramp.route.line.project(layout.seam.centroid)
    shift = layout.axis.length
    levels = ramp.route.level_intervals
    if reverse:
        levels = tuple(
            (shift + seat - b, shift + seat - a) for a, b in reversed(levels)
        )
    else:
        levels = tuple((shift + a - seat, shift + b - seat) for a, b in levels)
    section = route_sections(
        line,
        layout.width,
        spread_miters=True,
        fixed_stations=tuple(s for interval in levels for s in interval),
    )
    if section is None:
        return None
    station, sections, _, _ = section
    old = ramp.surface.mesh
    vertices, faces = replace_terrain_patch(
        old.vertices,
        old.triangles,
        fit.floor.vertices,
        fit.floor.triangles,
        footprint=layout.footprint,
    )
    used, topology = np.unique(faces, return_inverse=True)
    mesh = Mesh(vertices[used], topology.reshape(-1, 3))
    surface = SurfaceSampler(mesh, xy_tolerance_m=CONTACT_TOLERANCE_M)
    route = replace(
        ramp.route,
        line=line,
        station=station,
        sections=sections,
        footprint=ramp.footprint.union(layout.footprint, grid_size=1e-6).buffer(0),
        floor=np.full(len(station), -np.inf),
        level_intervals=levels,
    )
    opening = ramp.joined_edge if reverse else next(iter(ramp.side_openings), None)
    revised = replace(
        ramp,
        route=route,
        surface=surface,
        breaks=shapely.boundary(shapely.polygons(mesh.vertices[mesh.triangles, :2])),
        joined_edge=opening,
        side_openings=(),
        receiving_branch=layout.branch,
    )
    outside = extent.difference(layout.footprint.buffer(CONTACT_TOLERANCE_M))
    retained = []
    index = shapely.STRtree([])
    for edges, heights in walls:
        quad = np.concatenate((edges, heights[..., None]), axis=2)
        clipped = split_retaining_edges(quad, index, outside)
        retained.append((clipped[..., :3], clipped[..., 3]))
    return revised, (*retained, fit.walls)
