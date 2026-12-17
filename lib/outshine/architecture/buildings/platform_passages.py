"""Connect a platform stair through a transverse tunnel to a lower walk."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.architecture.transport.bridges import cap_mesh, slab
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.route_class import NON_PUBLIC
from outshine.architecture.transport.tunnel_lighting import (
    PEDESTRIAN_LIGHT_SPACING_M,
    ceiling_luminaires,
    draw_tunnel_luminaires,
)
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.mesh_buffers import MeshBuffers, vertical_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import SOIL_MATERIALS

from .platform_underpass import HEADROOM_M, SEARCH_REACH_M, WALK_WIDTH_M
from .station_tunnel import (
    StreetTunnel,
    draw_street_tunnel,
    fit_street_tunnel,
    station_soil,
)

AXIS_TOLERANCE_M = 0.25
ROOF_DEPTH_M = 0.18
MINIMUM_CLEARANCE_M = 2.25


@dataclass(frozen=True, slots=True)
class PlatformPassage:
    axis: shapely.LineString
    footprint: shapely.Polygon
    floor: np.ndarray
    faces: np.ndarray
    ceiling: float
    walls: np.ndarray
    cut: ClearanceCut
    tunnel: StreetTunnel | None = None

    @property
    def cuts(self):
        if self.tunnel:
            return self.cut, self.tunnel.cut, self.tunnel.portal
        return (self.cut,)

    @property
    def luminaires(self):
        if self.tunnel:
            return (
                ceiling_luminaires(
                    self.axis,
                    self.tunnel.stair_ceiling,
                    spacing=PEDESTRIAN_LIGHT_SPACING_M,
                )
                + self.tunnel.luminaires
            )
        return ceiling_luminaires(
            self.axis,
            lambda xy: np.full(len(xy), self.ceiling),
            spacing=PEDESTRIAN_LIGHT_SPACING_M,
        )


def _axes(foot, paths, tunnels):
    origin = shapely.Point(foot.point)
    for path in paths:
        if not origin.dwithin(path.boundary, 2e-6) or len(path.coords) != 2:
            continue
        target = max(shapely.get_parts(path.boundary), key=origin.distance)
        for tunnel in tunnels:
            if not tunnel.dwithin(target, AXIS_TOLERANCE_M):
                continue
            turn = tunnel.interpolate(tunnel.project(target))
            for exit_path in paths:
                if exit_path == path or not exit_path.dwithin(turn, SEARCH_REACH_M):
                    continue
                end = exit_path.intersection(tunnel)
                if end.geom_type != "Point" or end.is_empty:
                    continue
                if not WALK_WIDTH_M < turn.distance(end) <= SEARCH_REACH_M:
                    continue
                axis = shapely.LineString([origin, turn, end])
                if shapely.LineString([turn, end]).within(
                    tunnel.buffer(AXIS_TOLERANCE_M)
                ):
                    yield axis


def _layout(foot, axis, platform, ground):
    start, turn, end = np.asarray(axis.coords)
    first, second = np.diff(np.asarray(axis.coords), axis=0)
    run = np.linalg.norm(first)
    if run < WALK_WIDTH_M or run > SEARCH_REACH_M:
        return
    first /= run
    second /= np.linalg.norm(second)
    width = WALK_WIDTH_M / 2
    if (
        abs(first @ second) > 0.35
        or np.linalg.norm(foot.edge[1] - foot.edge[0]) < WALK_WIDTH_M - 1e-5
    ):
        return
    # Meet both stair corners exactly even when the source axes are slightly skew.
    entry = np.asarray(foot.edge)
    left = first[::-1] * [-1, 1]
    if (entry[0] - start) @ left < 0:
        entry = entry[::-1]
    if np.max(abs((entry - start) @ first)) > AXIS_TOLERANCE_M:
        return
    normal = second[::-1] * [-1, 1]
    offset = (left + normal) * width / (1 + first @ second)
    bend = turn + np.outer([1, -1], offset)
    mouth = end + np.outer([width, -width], normal)
    rim = np.array([entry[0], bend[0], mouth[0], mouth[1], bend[1], entry[1]])
    area = shapely.Polygon(rim)
    if not area.is_valid or not platform.footprint.contains(
        shapely.Point((turn + end) / 2)
    ):
        return
    levels = ground(mouth)
    if not np.isfinite(levels).all():
        return
    # The first leg carries the rise. Match the crossfall at the open mouth.
    z = foot.elevation + (levels.mean() - foot.elevation) * np.clip(
        (rim - start) @ first / run, 0, 1
    )
    z[[0, 5]] = foot.elevation
    z[2:4] = levels
    ceiling = foot.elevation + HEADROOM_M
    if (
        ceiling - z.max() < MINIMUM_CLEARANCE_M
        or platform.heights(rim).min() < ceiling + ROOF_DEPTH_M
    ):
        return
    points, faces = cap_mesh(
        area, lambda xy: z[np.argmin(np.linalg.norm(xy[:, None] - rim, axis=2), axis=1)]
    )
    triangles = points[faces]
    gradients = np.cross(
        triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
    )
    if np.any(
        np.linalg.norm(gradients[:, :2], axis=1) > MAXIMUM_GRADE * gradients[:, 2]
    ):
        return
    walls = np.c_[rim, z][[[0, 1], [1, 2], [3, 4], [4, 5]]]
    bottom = z.min() - 0.15
    base = triangles.copy()
    base[:, :, 2] = bottom
    return PlatformPassage(
        axis, area, points, faces, ceiling, walls, ClearanceCut(base, ceiling - bottom)
    )


def _clear(plan, platform, meshes):
    # Only retaining faces on this platform and soil may be cut.
    bottom = plan.cut.z_min.min()
    base, cells = cap_mesh(
        plan.footprint.buffer(-1e-5), lambda xy: np.full(len(xy), bottom)
    )
    interior = ClearanceCut(base[cells], plan.ceiling - bottom)
    for name, (vertices, faces) in meshes.items():
        if name in SOIL_MATERIALS or not len(faces):
            continue
        if name == "bridge deck":
            triangles = np.asarray(vertices)[np.asarray(faces)]
            xy = triangles[:, :, :2]
            bounds = np.asarray(plan.footprint.bounds)
            near = ((xy.max(1) >= bounds[:2]) & (xy.min(1) <= bounds[2:])).all(axis=1)
            local = xy[near]
            on_rim = shapely.dwithin(
                shapely.points(local), platform.footprint.boundary, 2e-6
            ).all(axis=1)
            vertical = shapely.area(shapely.polygons(local)) < 1e-7
            faces = np.asarray(faces)[near][~(on_rim & vertical)]
        clearance = plan.cut if name == "bridge deck" else interior
        if clearance.intersects_surface(vertices, faces):
            return False
    return True


def passage_sites(descents, platforms, transport):
    paths, tunnels = [], []
    for geometry, tags in transport:
        if (
            tags.get("subclass") not in ("footway", "pedestrian", "corridor")
            or str(tags.get("level")) not in ("-1", "-1.0")
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
        ):
            continue
        lines = tunnels if tags.get("brunnel") == "tunnel" else paths
        lines.extend(
            part
            for part in shapely.get_parts(geometry)
            if part.geom_type == "LineString" and part.is_simple and not part.is_closed
        )
    for stair in descents:
        foot, head = stair.ports
        axes = set(_axes(foot, paths, tunnels))
        if len(axes) != 1:
            continue
        sites = [
            p
            for p in platforms
            if any(
                shapely.LineString(landing.edge).equals(shapely.LineString(head.edge))
                for landing in p.landings
            )
        ]
        if len(sites) != 1:
            continue
        yield foot, sites[0], axes.pop()


def trim_platform_contacts(points, faces, sites):
    """Remove ground partition remnants wholly within a boarding rim contact."""
    if not len(faces):
        return faces
    # Independent noding of a walk and a platform can leave long, narrow
    # triangles at terrain level inside the access volume. Preserve real
    # vertical panels and any face extending beyond the contact band.
    xy = points[faces, :2]
    a, b = (xy[:, 1:] - xy[:, :1]).transpose(1, 0, 2)
    twice_area = abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])
    longest = np.linalg.norm(np.stack((a, b, b - a)), axis=2).max(axis=0)
    narrow = np.flatnonzero(
        (twice_area > 0) & (twice_area <= CONTACT_TOLERANCE_M * longest)
    )
    if not len(narrow):
        return faces
    panels = shapely.polygons(xy[narrow])
    keep = np.ones(len(faces), dtype=bool)
    for _, platform, axis in sites:
        reach = axis.buffer(WALK_WIDTH_M / 2 + AXIS_TOLERANCE_M, join_style="mitre")
        rim = platform.footprint.boundary.buffer(CONTACT_TOLERANCE_M)
        shapely.prepare(rim)
        keep[
            narrow[shapely.covers(rim, panels) & shapely.intersects(reach, panels)]
        ] = False
    return faces[keep]


def _trim_toe_soil(points, faces, foot, ceiling):
    """Discard soil slivers left between the stair cut and the passage cut."""
    seam = shapely.LineString(foot.edge).buffer(CONTACT_TOLERANCE_M)
    near = scan_window_faces(points, faces, seam.bounds)
    triangles = points[faces[near]]
    z = triangles[:, :, 2]
    panels = shapely.polygons(triangles[:, :, :2])
    edges = triangles - np.roll(triangles, 1, axis=1)
    area2 = np.linalg.norm(np.cross(edges[:, 0], edges[:, 1]), axis=1)
    base = np.linalg.norm(edges, axis=2).max(axis=1)
    # Only remove remnants in the walking volume. Keep vertical panels,
    # lower bearing soil and the ground above the passage.
    remove = (
        (z.max(axis=1) > foot.elevation)
        & (z.max(axis=1) < ceiling)
        & (area2 <= CONTACT_TOLERANCE_M * base)
        & (shapely.area(panels) > 0)
        & shapely.covers(seam, panels)
    )
    return points, np.delete(faces, near[remove], axis=0) if remove.any() else faces


def draw_platform_passages(
    meshes, descents, platforms, transport, extent, *, fit_exit=None
):
    if not descents:
        return ()
    result = []
    for foot, platform, axis in passage_sites(descents, platforms, transport):
        plan = _layout(foot, axis, platform, station_soil(meshes))
        if (
            plan is None
            or not extent.covers(plan.footprint)
            or not _clear(plan, platform, meshes)
        ):
            continue
        tunnel = fit_street_tunnel(plan, foot, transport, meshes, extent)
        if tunnel is not None:
            base = plan.floor[plan.faces].copy()
            bottom = tunnel.flight.ports[-1].elevation - 0.15
            base[:, :, 2] = bottom
            deep = replace(
                plan, cut=ClearanceCut(base, plan.ceiling - bottom), tunnel=tunnel
            )
            if _clear(deep, platform, meshes):
                plan = deep
                if fit_exit is not None:
                    revised = fit_exit(plan, foot, transport, meshes, extent)
                    if revised is not None:
                        plan = replace(plan, tunnel=revised)
        if "bridge deck" in meshes:
            meshes["bridge deck"] = plan.cut.subtract(*meshes["bridge deck"])
        for name in SOIL_MATERIALS:
            if name not in meshes or not len(meshes[name][1]):
                continue
            soil = plan.cut.subtract(*meshes[name])
            soil = _trim_toe_soil(*soil, foot, plan.ceiling)
            if plan.tunnel:
                soil = plan.tunnel.cut.subtract(*soil)
                soil = plan.tunnel.portal.subtract(*soil)
            meshes[name] = soil
        if plan.tunnel:
            passage = MeshBuffers()
            draw_street_tunnel(passage, plan, plan.tunnel)
            passage.pack()
            for material, (vertices, faces) in passage.items():
                meshes.add(material, vertices, faces)
            floor, faces = passage["station terrazzo"]
            plan = replace(plan, floor=floor, faces=faces)
        else:
            meshes.add("station terrazzo", plan.floor, plan.faces)
            vertical_faces(
                meshes, "station wall panel", plan.walls[:, ::-1], plan.ceiling
            )
        slab(
            meshes,
            "bridge structural concrete",
            plan.footprint,
            lambda xy, roof=plan.ceiling + ROOF_DEPTH_M: np.full(len(xy), roof),
            ROOF_DEPTH_M,
        )
        draw_tunnel_luminaires(meshes, plan.luminaires)
        result.append(plan)
    return tuple(result)
