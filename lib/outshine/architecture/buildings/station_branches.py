"""Continue an existing lower station turn to unserved boarding islands."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.architecture.site_plan import AccessPlan
from outshine.architecture.transport.bridges import cap_mesh, slab
from outshine.architecture.transport.buried_concourse import (
    passage_surfaces,
    portal_cut,
)
from outshine.architecture.transport.route_class import NON_PUBLIC
from outshine.architecture.transport.stairs import Stairway
from outshine.architecture.transport.station_lighting import StationLuminaire
from outshine.architecture.transport.tunnel_lighting import (
    PEDESTRIAN_LIGHT_SPACING_M,
    ceiling_luminaires,
    draw_tunnel_luminaires,
    stair_approach_luminaires,
)
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.mesh_buffers import MeshBuffers, vertical_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .boarding_walks import fit_boarding_walks
from .platform_underpass import (
    COVER_M,
    HEADROOM_M,
    MARGIN_M,
    WALK_WIDTH_M,
    draw_platform_stairs,
)
from .station_contacts import verified_stair_contacts
from .station_flights import station_flight
from .station_landings import platform_faces, replace_paving, seat_stair
from .surface_platforms import SurfacePlatform

HALF = WALK_WIDTH_M / 2
TOL = CONTACT_TOLERANCE_M


@dataclass(frozen=True)
class Branch:
    index: int
    platform: SurfacePlatform
    stair: Stairway
    junction: np.ndarray
    approach: shapely.LineString


@dataclass(frozen=True)
class Concourse:
    footprint: shapely.Polygon
    entry: np.ndarray
    branches: tuple[Branch, ...]
    floor: float
    axis: shapely.LineString
    stair_lights: tuple[StationLuminaire, ...] = ()

    @property
    def luminaires(self):
        def height(xy):
            return np.full(len(xy), self.floor + HEADROOM_M)

        gallery = ceiling_luminaires(self.axis, height, PEDESTRIAN_LIGHT_SPACING_M)
        return gallery + tuple(
            light
            for branch in self.branches
            for light in stair_approach_luminaires(branch.approach, height)
        )


def _clear(meshes, area, low, high, omit=()):
    v, f = cap_mesh(area, lambda xy: np.full(len(xy), low))
    cut = ClearanceCut(v[f], high - low)
    for name, (vertices, faces) in meshes.items():
        if name in omit or not len(faces):
            continue
        ids = scan_window_faces(vertices, faces, area.bounds)
        if len(ids) and cut.intersects_surface(vertices, faces[ids]):
            return False
    return True


def _slot(i, p, origin, axis, floor, meshes, paving):
    doors = np.vstack([s.landings[:, :2] for s in p.stops])
    nearest = min(doors, key=lambda pt: np.linalg.norm(pt - origin))
    distance = (nearest - origin) @ axis
    if distance < 2 * WALK_WIDTH_M:
        return
    normal = axis[::-1] * [-1, 1]
    pads = shapely.union_all(shapely.buffer(shapely.points(doors), 1.45))
    for shift in range(21):
        for sign in (1, -1) if shift else (1,):
            centre = origin + (distance + sign * shift * HALF / 2) * axis
            if (centre - origin) @ axis < 2 * WALK_WIDTH_M:
                continue
            for direction in (normal, -normal):
                low = centre + direction * (HALF + 0.35)
                for length in np.arange(8.0, 14.5, 0.5):
                    high = low + length * direction
                    path = shapely.LineString([low, high])
                    shaft = path.buffer(HALF + MARGIN_M, cap_style="flat")
                    if not p.footprint.covers(shaft):
                        break
                    if pads.intersects(shaft):
                        break
                    if not p.footprint.covers(shapely.Point(high).buffer(HALF + 0.55)):
                        continue
                    top = p.heights(high[None])[0]
                    if top <= floor:
                        continue
                    stair = station_flight(path, floor, top)
                    if stair is None:
                        continue
                    seat = seat_stair(p, stair, paving)
                    if seat is None:
                        continue
                    if not _clear(
                        meshes, shaft, floor - MARGIN_M, top + HEADROOM_M, ("paving",)
                    ):
                        break
                    revised, after = seat
                    return Branch(
                        i, revised, stair, centre, shapely.LineString([centre, low])
                    ), after


def plan_concourse(plan, platforms, meshes, extent, paving, route):
    if not plan.tunnel:
        return
    origin = np.array(plan.axis.coords[1])
    axis = origin - plan.axis.coords[-1]
    axis /= np.linalg.norm(axis)
    normal = axis[::-1] * [-1, 1]
    floor = plan.tunnel.flight.ports[-1].elevation

    branches = []
    for i, p in enumerate(platforms):
        if not p.stops or p.landings or p.end_ramp or p.boarding_walks:
            continue
        if not p.footprint.intersects(route):
            continue
        result = _slot(i, p, origin, axis, floor, meshes, paving)
        if result is None:
            continue
        branch, paving = result
        branches.append(branch)
    if not branches:
        return
    end = max(branches, key=lambda b: b.junction @ axis).junction + axis * HALF
    if not route.buffer(HALF).covers(shapely.LineString([origin, end])):
        return
    wall = plan.walls[0, :, :2]
    if (wall[1] - origin) @ axis <= 0 or (wall[0] - wall[1]) @ normal < WALK_WIDTH_M:
        return
    first = wall[1]
    second = first + (wall[0] - first) * WALK_WIDTH_M / ((wall[0] - first) @ normal)
    entry = np.stack([first, second])
    run = shapely.Polygon([first, end - HALF * normal, end + HALF * normal, second])
    area = shapely.union_all(
        [run, *(b.approach.buffer(HALF, cap_style="flat") for b in branches)],
        grid_size=1e-6,
    )
    if area.geom_type != "Polygon" or area.interiors:
        return
    if any(not extent.covers(b.stair.footprint) for b in branches):
        return
    if not extent.covers(area) or not _clear(
        meshes, area.buffer(-0.001), floor - MARGIN_M, floor + HEADROOM_M + COVER_M
    ):
        return
    fitted = []
    for branch in branches:
        p, paving = fit_boarding_walks(branch.platform, *paving)
        if not p.boarding_walks:
            return
        fitted.append(replace(branch, platform=p))
    return Concourse(
        area, entry, tuple(fitted), floor, shapely.LineString([entry.mean(axis=0), end])
    ), paving


def draw_concourse(meshes, c):
    entry = c.entry
    opening = portal_cut(
        entry,
        entry + c.axis.coords[-1] - entry.mean(axis=0),
        c.floor - 0.01,
        HEADROOM_M + 0.01,
    )
    panels = "station wall panel"
    meshes[panels] = opening.subtract(*meshes[panels])
    mouths = [entry]
    for b in c.branches:
        mouth = b.stair.ports[0].edge
        mouths.append(mouth)
        edge = np.c_[mouth, b.platform.heights(mouth)]
        vertical_faces(meshes, panels, edge[None], c.floor + HEADROOM_M)
    for name, v, f in passage_surfaces(
        c.footprint, c.floor, HEADROOM_M, open_edges=mouths
    ):
        if name != "station passage ceiling":
            meshes.add(name, v, f)
    slab(
        meshes,
        "bridge structural concrete",
        c.footprint,
        lambda xy: np.full(len(xy), c.floor + HEADROOM_M + COVER_M),
        COVER_M,
    )
    draw_tunnel_luminaires(meshes, c.luminaires)
    lights = draw_platform_stairs(
        meshes,
        tuple(b.stair for b in c.branches),
        tuple(b.platform for b in c.branches),
        c.floor,
    )
    return replace(c, stair_lights=lights)


@dataclass(frozen=True, slots=True, eq=False)
class ConcourseRevision:
    meshes: MeshBuffers
    access: AccessPlan
    openings: shapely.Geometry


def fit_concourse(meshes, access, ground_faces, openings, transport, extent):
    """Open the end wall only after fitting the gallery, stairs and boarding walks."""
    passages = [p for p in access.platform_passages if p.tunnel]
    if len(passages) != 1 or "paving" not in meshes:
        return
    plan = passages[0]
    tunnel = shapely.get_point(plan.axis, 1)
    routes = [
        line
        for geometry, tags in transport
        if tags.get("subclass") in ("footway", "corridor", "pedestrian")
        and tags.get("brunnel") == "tunnel"
        and str(tags.get("level")) in ("-1", "-1.0")
        and tags.get("access") not in NON_PUBLIC
        and tags.get("foot") not in NON_PUBLIC
        for line in shapely.get_parts(geometry)
        if line.geom_type == "LineString"
    ]
    candidates = [
        line
        for line in shapely.get_parts(
            shapely.line_merge(shapely.MultiLineString(routes))
        )
        if line.dwithin(tunnel, TOL)
    ]
    if len(candidates) != 1:
        return
    platforms = list(access.surface_platforms)
    sites = [
        p
        for p in platforms
        if p.stops
        and not p.landings
        and not p.end_ramp
        and p.footprint.intersects(candidates[0])
    ]
    if not sites:
        return
    # Replace only platform triangles. Ground, deck and approach face
    # indices on other surfaces must survive the cuts.
    area = shapely.union_all([site.footprint for site in sites]).buffer(TOL)
    v, f = meshes["paving"]
    mask = shapely.contains_xy(area, *v[f, :2].mean(axis=1).T)
    for part in ground_faces.get("paving", ()):
        mask[part] = False
    ids = np.flatnonzero(mask)
    if not len(ids):
        return
    ids = platform_faces(v, f, ids, sites)
    if not len(ids):
        return
    result = plan_concourse(plan, platforms, meshes, extent, (v, f[ids]), candidates[0])
    if result is None:
        return
    c, (points, faces) = result
    new_paving = replace_paving(f, ids, (points, faces))
    if new_paving is None:
        return
    # An upper or lower layer of the same material must not seal the shaft.
    for b in c.branches:
        if not _clear(
            {"paving": new_paving},
            b.stair.footprint.buffer(-0.001),
            c.floor - MARGIN_M,
            b.stair.ports[-1].elevation + HEADROOM_M,
        ):
            return
    # Packed buffers append by replacement. Keep the caller's geometry intact
    # until both sides of every new stair have been checked on emitted faces.
    candidate = MeshBuffers(meshes)
    candidate.surface_blends = meshes.surface_blends.copy()
    candidate["paving"] = new_paving
    c = draw_concourse(candidate, c)
    candidate.pack()
    if not verified_stair_contacts(candidate, c):
        return
    for branch in c.branches:
        platforms[branch.index] = branch.platform
    return ConcourseRevision(
        candidate,
        replace(access, surface_platforms=tuple(platforms), station_concourses=(c,)),
        shapely.union_all([openings, *(b.stair.footprint for b in c.branches)]),
    )
