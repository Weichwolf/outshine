"""A shared underground room with three matching bore ends."""

from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh

from .bridge_passages import route_sections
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


@dataclass(frozen=True, slots=True)
class RailJunctionBore:
    footprint: shapely.Polygon
    ports: tuple[shapely.LineString, ...]
    points: np.ndarray
    faces: np.ndarray
    openings: shapely.Polygon = field(default_factory=shapely.Polygon)
    clearance: float = RAIL_BORE_CLEARANCE_M
    lift: None = None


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


def build_rail_junction(junction, elevation, recipe):
    footprint = shapely.orient_polygons(junction.footprint)
    hardware = plan_switch_hardware(
        junction.layout, junction.layout.axes, footprint, recipe
    )
    if hardware is None:
        return None
    points, faces = cap_mesh(footprint, lambda xy: np.full(len(xy), elevation))
    mesh = Mesh(points, faces)
    return (
        RailJunctionBore(footprint, junction.ports, points, faces),
        tuple(switch_meshes(hardware, junction.layout, footprint, mesh, recipe)),
    )


def draw_rail_junction(meshes, junction):
    points, faces = junction.points, junction.faces
    meshes.add("rail ballast", points, faces)
    rise = np.array([0, 0, junction.clearance])
    meshes.add("bridge deck", points + rise, faces[:, ::-1])
    boundary = junction.footprint.boundary
    rim = boundary.difference(
        shapely.union_all(junction.ports).buffer(PORT_TOLERANCE_M)
    )
    edges = [
        np.stack((xy[:-1], xy[1:]), axis=1)
        for part in shapely.get_parts(rim)
        if len(xy := shapely.get_coordinates(part)) >= 2
    ]
    if edges:
        flat = np.concatenate(edges)
        low = np.dstack((flat, np.full(flat.shape[:2], points[0, 2])))
        wall_panels(meshes, low, low + rise, reverse=True)
