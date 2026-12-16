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
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.road_grade_contacts import pavement_seam_step
from outshine.architecture.transport.route_class import NON_PUBLIC
from outshine.architecture.transport.stairs import (
    GROUND_FLIGHT_LIMIT,
    GROUND_LANDING_M,
    Stairway,
    fit_stairway_with_rest,
    stairway_from_treads,
)
from outshine.architecture.transport.tunnel_lighting import (
    ceiling_luminaires,
    draw_tunnel_luminaires,
)
from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.mesh_buffers import MeshBuffers, vertical_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import replace_terrain_patch
from outshine.terrain.wall_ground import WallGround

from .boarding_walks import fit_boarding_walks
from .platform_underpass import (
    COVER_M,
    HEADROOM_M,
    MARGIN_M,
    WALK_WIDTH_M,
    draw_platform_stairs,
)
from .station_contacts import verified_stair_contacts
from .surface_platforms import PlatformLanding, SurfacePlatform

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

    @property
    def luminaires(self):
        return ceiling_luminaires(
            self.axis, lambda xy: np.full(len(xy), self.floor + HEADROOM_M), spacing=4.0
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


def _seat(platform, stair, paving):
    # Level the entire stair edge. Blend back to the original plane beyond
    # the approach and to either side, keeping the outer seam unchanged.
    low, high = stair.ports
    origin = np.asarray(high.point)
    u = origin - low.point
    u /= np.linalg.norm(u)
    frame = np.stack([u, u[::-1] * [-1, 1]])

    def world(xy):
        return xy @ frame + origin

    run = 1.15
    margin = 0.75
    width = HALF + 0.5
    outline = shapely.box(-margin, -width, run, width).difference(
        shapely.box(-1, -HALF, 0, HALF)
    )
    patch = shapely.transform(outline, world)
    if not platform.footprint.covers(patch):
        return
    v, f = paving
    xyz = v[f[scan_window_faces(v, f, patch.bounds)]]
    floor = WallGround.from_triangles(xyz)
    if not shapely.union_all(floor.index.geometries).buffer(TOL).covers(patch):
        return
    knots = np.stack(
        np.meshgrid([-margin, 0, 0.65, run], [-width, -HALF, HALF, width]), axis=-1
    ).reshape(-1, 2)
    # Four rows span both shoulders and the central walking strip.
    # Leave the first central cell open for the top tread.
    cells = []
    for a in (0, 1, 2, 5, 6, 8, 9, 10):
        cells.extend([[a, a + 1, a + 5], [a, a + 5, a + 4]])
    points = world(knots)
    levels = floor.heights(points)
    if not np.isfinite(levels).all():
        return
    levels[[5, 9]] = high.elevation
    z = levels[[6, 10]]
    levels[[6, 10]] = z.mean() + np.clip(z - z.mean(), -0.010 * HALF, 0.010 * HALF)
    triangles = np.array(cells)
    gradients = _face_gradients(knots, triangles, levels)
    if (
        np.max(np.linalg.norm(gradients, axis=1)) > 0.08
        or np.max(abs(gradients[[6, 7], 1])) > 0.02
    ):
        return
    patch_points = np.c_[points, levels]
    seam = shapely.LineString(points[[4, 0, 3, 15, 12, 8]])
    step = pavement_seam_step(
        Mesh(xyz.reshape(-1, 3), np.arange(xyz.size // 3).reshape(-1, 3)),
        Mesh(patch_points, triangles),
        seam,
    )
    if step is None or step > TOL:
        return
    fitted = WallGround.from_triangles(patch_points[triangles])
    approach = shapely.LineString([origin, origin + u * run])
    landing = PlatformLanding(high.edge, high.elevation, run, approach, seated=True)
    revised = replace(
        platform,
        footprint=platform.footprint.difference(stair.footprint),
        landings=(landing,),
        walk_surfaces=(*platform.walk_surfaces, fitted),
    )
    return revised, replace_terrain_patch(
        v,
        f,
        patch_points,
        triangles,
        footprint=patch.union(stair.footprint, grid_size=1e-6),
    )


def _flight(path, floor, top):
    ends = np.array(path.coords)
    direction = (ends[1] - ends[0]) / path.length
    # Reserve part of each horizontal end tread before distributing
    # the rise. Restore that length afterwards for the walking sweep.
    inner = ends + np.outer([0.28, -0.28], direction)
    stair = fit_stairway_with_rest(
        shapely.LineString(inner),
        WALK_WIDTH_M,
        floor,
        top,
        "station terrazzo",
        rest_depth=GROUND_LANDING_M,
        max_risers=GROUND_FLIGHT_LIMIT,
    )
    if stair is None:
        return
    strips = stair.sections.copy()
    strips[0] -= 0.28 * direction
    strips[-1] += 0.28 * direction
    return stairway_from_treads(
        ends,
        np.concatenate([strips[:-1], strips[1:, ::-1]], axis=1),
        stair.heights,
        stair.material,
    )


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
                    stair = _flight(path, floor, top)
                    if stair is None:
                        continue
                    seat = _seat(p, stair, paving)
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
    portals = [opening]
    for b in c.branches:
        mouth = b.stair.ports[0].edge
        portals.append(
            portal_cut(mouth, b.stair.ports[1].edge, c.floor - 0.01, HEADROOM_M + 0.02)
        )
        edge = np.c_[mouth, b.platform.heights(mouth)]
        vertical_faces(meshes, panels, edge[None], c.floor + HEADROOM_M)
    for name, v, f in passage_surfaces(c.footprint, c.floor, HEADROOM_M, portals):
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
    draw_platform_stairs(
        meshes,
        tuple(b.stair for b in c.branches),
        tuple(b.platform for b in c.branches),
        c.floor,
    )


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
    # Projected footprints can include other storeys. A platform owns
    # a face only when all three corners lie on its fitted surface.
    cells = v[f[ids]]
    panels = shapely.polygons(cells[:, :, :2])
    owned = np.zeros(len(ids), dtype=bool)
    for site in sites:
        inside = shapely.covers(site.footprint.buffer(TOL), panels)
        if inside.any():
            levels = site.heights(cells[inside].reshape(-1, 3)).reshape(-1, 3)
            owned[inside] |= np.all(abs(levels - cells[inside, :, 2]) <= TOL, axis=1)
    ids = ids[owned]
    if not len(ids):
        return
    result = plan_concourse(plan, platforms, meshes, extent, (v, f[ids]), candidates[0])
    if result is None:
        return
    c, (points, faces) = result
    if len(faces) < len(ids):
        return
    remaining = f.copy()
    remaining[ids] = faces[: len(ids)]
    new_paving = (points, np.vstack([remaining, faces[len(ids) :]]))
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
    draw_concourse(candidate, c)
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
