"""A shared underground room with three matching bore ends."""

from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.ops import split, substring

from outshine.contracts import Mesh
from outshine.geometry.route_sections import PROFILE_SPACING_M, route_sections

from .bridges import cap_mesh
from .rail_parameters import RAIL_BORE_CLEARANCE_M, RAIL_BORE_WIDTH_M
from .rail_switch_hardware import plan_switch_hardware, switch_meshes
from .rail_turnouts import ALIGNMENT_ALLOWANCE_M, TrackLayout, track_layout
from .road_tunnels import wall_panels

PORT_TOLERANCE_M = 2e-6
AREA_TOLERANCE_M2 = 1e-5


@dataclass(frozen=True, slots=True)
class RailJunction:
    footprint: shapely.Polygon
    ports: tuple[shapely.LineString, ...]
    reaches: tuple[shapely.LineString, ...]
    layout: TrackLayout
    roof: shapely.Polygon | None = None


@dataclass(frozen=True, slots=True)
class RailJunctionBore:
    footprint: shapely.Polygon
    ports: tuple[shapely.LineString, ...]
    points: np.ndarray
    faces: np.ndarray
    layout: TrackLayout
    running_axes: tuple[shapely.LineString, ...]
    openings: shapely.Polygon = field(default_factory=shapely.Polygon)
    clearance: float = RAIL_BORE_CLEARANCE_M
    lift: None = None
    partial_roof: Mesh | None = None


def _terminal(line):
    first, second = np.asarray(line.coords[:2])
    direction = second - first
    normal = direction[::-1] * [1, -1] / np.linalg.norm(direction)
    return shapely.LineString(
        np.round(first + np.array([1, -1])[:, None] * normal * RAIL_BORE_WIDTH_M / 2, 6)
    )


def _sections(axis):
    return route_sections(axis, RAIL_BORE_WIDTH_M, spread_miters=True)


def plan_rail_junction(arms):
    width = RAIL_BORE_WIDTH_M
    limit = min(axis.length for _, axis in arms) - width
    for length in np.arange(2 * width, limit, width):
        courses = [(nodes, substring(axis, 0, length)) for nodes, axis in arms]
        layout = track_layout(courses, ALIGNMENT_ALLOWANCE_M)
        if len(layout.turnouts) != 1:
            continue
        main, branch = (_sections(axis) for axis in layout.axes)
        if main is None or branch is None:
            continue
        area = main[-1].union(branch[-1], grid_size=1e-6)
        if area.geom_type != "Polygon" or len(area.interiors):
            continue
        tails = tuple(substring(axis, length, axis.length) for _, axis in arms)
        ports = tuple(_terminal(tail) for tail in tails)
        rim = area.boundary.buffer(PORT_TOLERANCE_M)
        if not all(rim.covers(port) for port in ports):
            continue
        collars = [_sections(substring(tail, 0, width)) for tail in tails]
        if any(collar is None for collar in collars):
            continue
        arms_near = [collar[-1] for collar in collars]
        if any(
            collar.intersection(area).area > AREA_TOLERANCE_M2 for collar in arms_near
        ) or any(
            a.intersection(b).area > AREA_TOLERANCE_M2
            for i, a in enumerate(arms_near)
            for b in arms_near[:i]
        ):
            continue
        return RailJunction(area, ports, tails, layout)
    return None


def plan_rail_portal_junction(arms, mouths):
    junction = plan_rail_junction(arms)
    if junction is None:
        return None
    a, b = np.asarray(mouths)
    tangent = b - a
    width = np.linalg.norm(tangent)
    if width <= PORT_TOLERANCE_M:
        return None
    footprint = junction.footprint
    if not footprint.buffer(PORT_TOLERANCE_M).covers(shapely.MultiPoint(mouths)):
        return None
    bounds = np.asarray(footprint.bounds).reshape(2, 2)
    reach = np.linalg.norm(bounds[1] - bounds[0])
    extended = tangent * (reach / width)
    divider = shapely.LineString([a - extended, b + extended])
    zones = tuple(split(footprint, divider).geoms)
    if len(zones) != 2:
        return None
    covered = [
        zone
        for zone in zones
        if zone.buffer(PORT_TOLERANCE_M).covers(junction.ports[0])
    ]
    if len(covered) != 1:
        return None
    [roof] = covered
    if any(roof.intersects(port) for port in junction.ports[1:]):
        return None
    return RailJunction(
        footprint, junction.ports, junction.reaches, junction.layout, roof
    )


def build_rail_junction(junction, elevation, recipe):
    footprint = shapely.orient_polygons(junction.footprint)
    hardware = plan_switch_hardware(
        junction.layout, junction.layout.axes, footprint, recipe
    )
    if hardware is None:
        return None
    points, faces = cap_mesh(footprint, lambda xy: np.full(len(xy), elevation))
    mesh = Mesh(points, faces)
    roof = junction.roof
    openings = shapely.Polygon() if roof is None else footprint.difference(roof)
    partial_roof = None
    if roof is not None:
        top = elevation + RAIL_BORE_CLEARANCE_M
        partial_roof = Mesh(*cap_mesh(roof, lambda xy: np.full(len(xy), top)))
    return (
        RailJunctionBore(
            footprint,
            junction.ports,
            points,
            faces,
            junction.layout,
            junction.layout.running_axes(hardware.positions),
            openings,
            partial_roof=partial_roof,
        ),
        switch_meshes(hardware, junction.layout, footprint, mesh, recipe),
    )


def _walls(meshes, lines, elevation, top):
    lines = shapely.segmentize(lines, PROFILE_SPACING_M) if callable(top) else lines
    edges = [
        np.stack((xy[:-1], xy[1:]), axis=1)
        for part in shapely.get_parts(lines)
        if len(xy := shapely.get_coordinates(part)) >= 2
    ]
    if edges:
        flat = np.concatenate(edges)
        low = np.dstack((flat, np.full(flat.shape[:2], elevation)))
        z = (
            top(flat.reshape(-1, 2)).reshape(flat.shape[:2])
            if callable(top)
            else np.full(flat.shape[:2], top)
        )
        wall_panels(meshes, low, np.dstack((flat, z)), reverse=True)


def draw_rail_junction(meshes, junction, height):
    points, faces = junction.points, junction.faces
    meshes.add("rail ballast", points, faces)
    elevation = points[0, 2]
    roof_height = elevation + junction.clearance
    footprint = junction.footprint
    boundary = footprint.boundary
    rim = boundary.difference(
        shapely.union_all(junction.ports).buffer(PORT_TOLERANCE_M)
    )
    roof = junction.partial_roof
    if roof is None:
        meshes.add("bridge deck", points + [0, 0, junction.clearance], faces[:, ::-1])
        _walls(meshes, rim, elevation, roof_height)
        return
    meshes.add("bridge deck", roof.vertices, roof.triangles[:, ::-1])
    opening = junction.openings.buffer(PORT_TOLERANCE_M)
    _walls(meshes, rim.difference(opening), elevation, roof_height)
    _walls(meshes, rim.intersection(opening), elevation, height)
    portal = junction.openings.boundary.difference(boundary.buffer(PORT_TOLERANCE_M))
    _walls(meshes, portal, roof_height, height)
