"""Carry a lower station walk below crossing roads to a street portal."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.bridges import cap_mesh
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.road_tunnels import wall_panels
from outshine.architecture.transport.route_class import NON_PUBLIC
from outshine.architecture.transport.stair_guards import draw_stair_guards
from outshine.architecture.transport.stairs import (
    GROUND_FLIGHT_LIMIT,
    Stairway,
    draw_suspended_stair,
    fit_counted_stairway,
    stairway_from_treads,
)
from outshine.architecture.transport.tunnel_lighting import (
    PEDESTRIAN_LIGHT_SPACING_M,
    ceiling_luminaires,
)
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.mesh_buffers import add_polygon_cap, vertical_faces
from outshine.geometry.route_sections import profile_triangles, route_sections
from outshine.terrain.ground_surface import (
    ROAD_WIDTH,
    SOIL_MATERIALS,
    indexed_surface_elevations,
)

from .platform_underpass import HEADROOM_M as LANDING_HEADROOM_M
from .platform_underpass import WALK_WIDTH_M

HEADROOM_M = 2.40
ROOF_M = 0.18
BASE_M = 0.15
ROAD_MARGIN_M = 0.30
PORTAL_REACH_M = 0.55
PORTAL_WIDTH_M = 1.60


@dataclass(frozen=True, slots=True)
class StreetTunnel:
    axis: shapely.LineString
    floor: np.ndarray
    faces: np.ndarray
    flight: Stairway
    threshold: tuple[np.ndarray, np.ndarray]
    cut: ClearanceCut
    portal: ClearanceCut
    exit_walks: tuple[shapely.LineString, ...] = ()

    def stair_ceiling(self, xy):
        stair = self.flight
        a, b = stair.sections[[1, -1]].mean(axis=1)
        run = b - a
        fraction = np.clip((xy - a) @ run / (run @ run), 0, 1)
        return (1 - fraction) * (stair.heights[0] + LANDING_HEADROOM_M) + fraction * (
            stair.heights[-1] + HEADROOM_M
        )

    @property
    def luminaires(self):
        height = indexed_surface_elevations((self.floor.reshape(-1, 3), self.faces))
        return ceiling_luminaires(
            self.axis,
            lambda xy: height(xy) + HEADROOM_M,
            spacing=PEDESTRIAN_LIGHT_SPACING_M,
        )


def _outlet(axis, transport):
    """Follow one unbranched tunnel to an explicit surface walk."""
    mouth = shapely.Point(axis.coords[-1])
    routes, walks = set(), set()
    for geometry, tags in transport:
        if (
            tags.get("subclass") not in ("footway", "pedestrian", "corridor")
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
        ):
            continue
        level = str(tags.get("level", tags.get("layer", 0)))
        if tags.get("brunnel") == "tunnel" and level in ("-1", "-1.0"):
            lines = routes
        elif (
            not tags.get("brunnel") and level in ("0", "0.0") and not tags.get("indoor")
        ):
            lines = walks
        else:
            continue
        lines.update(
            shapely.normalize(line)
            for line in shapely.get_parts(geometry)
            if line.geom_type == "LineString" and not line.is_closed and line.is_simple
        )
    merged = shapely.line_merge(shapely.MultiLineString(list(routes)))
    options = []
    for line in shapely.get_parts(merged):
        if not line.dwithin(mouth, 2e-6):
            continue
        for point in (line.coords[0], line.coords[-1]):
            if not any(walk.dwithin(shapely.Point(point), 2e-6) for walk in walks):
                continue
            tail = substring(
                line, line.project(mouth), line.project(shapely.Point(point))
            )
            if tail.length > WALK_WIDTH_M and tail.intersection(axis).length < 1e-5:
                options.append(tail)
    return options[0] if len(options) == 1 else None


def station_soil(meshes):
    surfaces = [
        indexed_surface_elevations(meshes[name])
        for name in SOIL_MATERIALS
        if name in meshes and len(meshes[name][1])
    ]

    def sample(xy):
        heights = np.full(len(xy), -np.inf)
        for surface in surfaces:
            np.maximum(heights, surface(xy), out=heights)
        return heights

    return sample


def _under_roads(transport, axis, stations, sections, ground, exit_z):
    roads = shapely.union_all(
        [
            line.buffer(max(5.5, ROAD_WIDTH[tags["class"]]) / 2)
            for line, tags in transport
            if tags.get("class") in ROAD_WIDTH
            and tags["class"] != "path"
            and tags.get("brunnel") != "tunnel"
            and line.dwithin(axis, 5)
        ]
    )
    crossing = shapely.intersects(shapely.linestrings(sections), roads)
    if not crossing.any() or crossing[-1]:
        return None
    # Each road limits the highest possible start for a straight grade to the exit.
    span = stations[crossing] / stations[-1]
    terrain = ground(sections[crossing].reshape(-1, 2)).reshape(-1, 2).min(axis=1)
    limit = terrain - HEADROOM_M - ROOF_M - ROAD_MARGIN_M
    return np.min((limit - span * exit_z) / (1 - span))


def _flight(plan, top, bottom):
    a, b = np.asarray(plan.axis.coords)[:2]
    direction = (b - a) / np.linalg.norm(b - a)
    line = shapely.LineString(
        [a + 0.3 * direction, b - (WALK_WIDTH_M / 2 + 0.35) * direction]
    )
    count = min(GROUND_FLIGHT_LIMIT, round((top - bottom) / 0.16))
    flight = fit_counted_stairway(
        line, WALK_WIDTH_M, (top, bottom), count, "station terrazzo"
    )
    if flight is None:
        return
    # Use the two actual walls as stringers when the incoming flight is skew.
    stations = (flight.sections.mean(axis=1) - a) @ direction
    sides = []
    for wall in (plan.walls[3, ::-1, :2], plan.walls[0, :, :2]):
        sides.append(
            np.column_stack(
                [np.interp(stations, (wall - a) @ direction, col) for col in wall.T]
            )
        )
    rows = np.stack(sides, axis=1)
    corners = np.concatenate((rows[:-1], rows[1:, ::-1]), axis=1)
    return stairway_from_treads(
        np.asarray(line.coords), corners, flight.heights, flight.material
    )


def _threshold(floor, extension, sidewalk, walk):
    """Triangulate the last bay up to the actual, often oblique, sidewalk rim."""
    start = floor[-2]
    end = floor[-1, ::-1, :2] + extension
    apron = shapely.Polygon(np.vstack((start[:, :2], end)))
    vertices, faces = sidewalk
    triangles = np.asarray(vertices)[np.asarray(faces), :2]
    bounds = np.asarray(apron.bounds)
    near = ((triangles.max(1) >= bounds[:2]) & (triangles.min(1) <= bounds[2:])).all(
        axis=1
    )
    paving = shapely.union_all(shapely.polygons(triangles[near]))
    if not paving.buffer(2e-6).covers(shapely.LineString(end)):
        return
    area = apron.difference(paving)
    if area.geom_type != "Polygon" or area.is_empty or area.interiors:
        return

    def levels(xy):
        heights = np.maximum(walk(xy), walk(xy + extension * 1e-6))
        for corner in start:
            heights[np.linalg.norm(xy - corner[:2], axis=1) < 1e-6] = corner[2]
        return heights

    points, faces = cap_mesh(area, levels)
    if np.isfinite(points).all() and _walkable(points[faces]):
        return points, faces


def _walkable(tris):
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    return np.all(
        np.linalg.norm(normals[:, :2], axis=1) <= MAXIMUM_GRADE * normals[:, 2]
    )


def fit_street_tunnel(plan, foot, transport, meshes, extent, *, crossfall=None):
    if "sidewalk" not in meshes:
        return
    path = _outlet(plan.axis, transport)
    if path is None:
        return
    layout = route_sections(path, WALK_WIDTH_M, spread_miters=True)
    if layout is None:
        return
    stations, sections, _, area = layout
    # Narrow the portal to the receiving footway before fitting its oblique rim.
    if len(sections) < 4:
        return
    last = sections[-2:]
    centre = last.mean(axis=1, keepdims=True)
    last[:] = centre + (last - centre) * min(1.0, PORTAL_WIDTH_M / WALK_WIDTH_M)
    entry = plan.walls[[1, 2], [1, 0], :2]
    if not extent.covers(area) or np.max(abs(sections[0] - entry[::-1])) > 2e-6:
        return
    ground = station_soil(meshes)
    walk = indexed_surface_elevations(meshes["sidewalk"])
    exit_z = np.maximum(ground(sections[-1]), walk(sections[-1]))
    if not np.isfinite(exit_z).all():
        return
    if crossfall is not None:
        # Preserve the centre elevation. Limit only the transverse rise.
        span = np.linalg.norm(sections[:, 0] - sections[:, 1], axis=1).min()
        half = span * crossfall / 2
        exit_z = exit_z.mean() + np.clip(exit_z - exit_z.mean(), -half, half)
    bottom = _under_roads(transport, path, stations, sections, ground, exit_z.mean())
    if (
        bottom is None
        or not np.isfinite(bottom)
        or bottom <= exit_z.max()
        or bottom >= foot.elevation
    ):
        return
    flight = _flight(plan, foot.elevation, bottom)
    if flight is None or not plan.footprint.buffer(2e-6).covers(flight.footprint):
        return
    levels = bottom + (stations / stations[-1])[:, None] * (exit_z - bottom)
    floor = np.dstack((sections, levels))
    faces = profile_triangles(len(floor), width=2)[:, ::-1]
    tris = floor.reshape(-1, 3)[faces]
    if not _walkable(tris):
        return
    cut = ClearanceCut(tris - [0, 0, 0.10], HEADROOM_M + ROOF_M + 0.10)
    for k, (v, t) in meshes.items():
        if k not in SOIL_MATERIALS and cut.intersects_surface(v, t):
            return
    direction = sections[-1].mean(axis=0) - sections[-2].mean(axis=0)
    extension = direction * PORTAL_REACH_M / np.linalg.norm(direction)
    threshold = _threshold(floor, extension, meshes["sidewalk"], walk)
    if threshold is None:
        return
    lip = np.array([floor[-1], floor[-1] + np.r_[extension, 0]]).reshape(-1, 3)
    portal = ClearanceCut(
        lip[profile_triangles(2, width=2)] - [0, 0, 0.10], HEADROOM_M + ROOF_M + 0.10
    )
    return StreetTunnel(path, floor, faces, flight, threshold, cut, portal)


def draw_street_tunnel(meshes, plan, tunnel):
    stair = tunnel.flight
    draw_suspended_stair(meshes, stair, BASE_M)
    draw_stair_guards(
        meshes,
        [stair],
        (),
        [shapely.LineString(p.edge) for p in stair.ports],
        compact=True,
        inset=0.12,
    )
    top, bottom = stair.ports
    rim = np.asarray(plan.footprint.exterior.coords)[:-1]
    landing = shapely.Polygon(np.vstack((rim[0], top.edge[::-1], rim[5])))
    turn = shapely.Polygon(np.vstack((rim[1:5], bottom.edge[::-1])))
    add_polygon_cap(meshes, "station terrazzo", landing, lambda xy: top.elevation)
    add_polygon_cap(meshes, "station terrazzo", turn, lambda xy: bottom.elevation)
    # Lower the ceiling with the flight so the lights stay close to the walk.
    soffit = stair.sections[[1, -1]].reshape(-1, 2)
    meshes.add(
        "station passage ceiling",
        np.c_[soffit, tunnel.stair_ceiling(soffit)],
        profile_triangles(2, width=2),
    )
    add_polygon_cap(
        meshes,
        "station passage ceiling",
        turn,
        lambda xy: bottom.elevation + HEADROOM_M,
        underside=True,
    )
    walls = plan.walls[:, ::-1].copy()
    walls[:, :, 2] = bottom.elevation
    vertical_faces(meshes, "station wall panel", walls, plan.ceiling)
    floor = tunnel.floor
    roof = floor + [0, 0, HEADROOM_M]
    low = roof[0][None]
    vertical_faces(meshes, "station wall panel", low, plan.ceiling)
    panels = np.arange(len(floor) - 1)[:, None] + [0, 1]
    for i in (0, 1):
        wall_panels(
            meshes,
            floor[panels, i],
            roof[panels, i],
            reverse=i == 0,
            material="station wall panel",
        )
    meshes.add("station terrazzo", floor.reshape(-1, 3), tunnel.faces[:-2])
    underside = floor - [0, 0, BASE_M]
    meshes.add(
        "bridge structural concrete", underside.reshape(-1, 3), tunnel.faces[:, ::-1]
    )
    for side in (0, 1):
        wall_panels(
            meshes,
            underside[panels, side],
            floor[panels, side],
            reverse=side == 1,
            material="bridge structural concrete",
        )
    meshes.add("station terrazzo", *tunnel.threshold)
    meshes.add("station passage ceiling", roof.reshape(-1, 3), tunnel.faces[:, ::-1])
    cover = roof + [0, 0, ROOF_M]
    meshes.add("bridge structural concrete", cover.reshape(-1, 3), tunnel.faces)
    for i in (0, 1):
        wall_panels(
            meshes,
            roof[panels, i],
            cover[panels, i],
            reverse=i == 1,
            material="bridge structural concrete",
        )
    wall_panels(meshes, roof[-1:], cover[-1:], material="bridge structural concrete")


def support_station_tunnels(meshes, passages):
    """Extend the side walls beneath elevated floors to the host room slab."""
    tunnels = [plan.tunnel for plan in passages if plan.tunnel is not None]
    if not tunnels or "interior floor" not in meshes:
        return
    room = indexed_surface_elevations(meshes["interior floor"])
    for tunnel in tunnels:
        underside = tunnel.floor - [0, 0, BASE_M]
        seats = underside.copy()
        seats[:, :, 2] = room(seats[:, :, :2].reshape(-1, 2)).reshape(-1, 2)
        supported = np.isfinite(seats[:, :, 2]) & (seats[:, :, 2] < underside[:, :, 2])
        for side in (0, 1):
            rows = np.flatnonzero(supported[:-1, side] & supported[1:, side])
            if not len(rows):
                continue
            pairs = rows[:, None] + [0, 1]
            wall_panels(
                meshes,
                seats[pairs, side],
                underside[pairs, side],
                reverse=side == 1,
                material="bridge structural concrete",
            )
