"""Fit the raised and at-grade parts of a passage as a single edit."""

import numpy as np
import shapely

from outshine.architecture.transport.guard_walls import site_wall_probes
from outshine.architecture.transport.passage_approaches import (
    passage_retaining_contacts,
)
from outshine.architecture.transport.passage_decks import (
    passage_deck,
    passage_deck_piers,
)
from outshine.architecture.transport.passage_edges import (
    draw_passage_edges,
    passage_edges,
)
from outshine.architecture.transport.passage_landings import landing_profile, tie_paving
from outshine.architecture.transport.road_bridge_piers import draw_road_bridge_piers
from outshine.architecture.transport.walk_clearance import (
    WALK_FINISH_ALLOWANCE_M,
    WALK_HEADROOM_M,
)
from outshine.architecture.transport.walk_wall_guards import (
    WalkGuardSite,
    draw_walk_wall_guards,
)
from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    cut_terrain,
)
from outshine.terrain.wall_ground import WallGround

from .pavement_grade_surfaces import grade_surfaces, publish_grade_surfaces


def _support(surfaces, bounds):
    patches = []
    for vertices, faces in surfaces.values():
        if len(faces):
            nearby = scan_window_faces(vertices, faces, bounds)
            patches.append(vertices[faces[nearby]])
    xyz = np.concatenate(patches)
    return Mesh(xyz.reshape(-1, 3), np.arange(xyz.size // 3).reshape(-1, 3))


def _replace_walls(mesh, first, solid, ground):
    """Replace only walls owned by the walk grading pass."""
    v, f = map(np.asarray, mesh)
    if first == len(f) or solid.is_empty:
        return v, f
    outline = solid.buffer(CONTACT_TOLERANCE_M, join_style="mitre")
    cells = shapely.constrained_delaunay_triangles(outline)
    xy = shapely.get_coordinates(cells).reshape(-1, 4, 2)[:, :3]
    z = ground.vertices[:, 2]
    base = np.full(xy.shape[:2], z.min() - CONTACT_TOLERANCE_M)
    cut = ClearanceCut(np.dstack((xy, base)), np.ptp(z) + 2 * CONTACT_TOLERANCE_M)
    points, faces = cut.subtract(v, f[first:])
    if points is v:
        return v, f
    used, indices = np.unique(f[:first], return_inverse=True)
    return np.vstack((v[used], points)), np.vstack(
        (indices.reshape(-1, 3), faces + len(used))
    )


def _stage_floor(surfaces, raised, solid, deck, floor):
    staged = {
        name: cut_terrain(*mesh, solid)
        for name, mesh in surfaces.items()
        if len(mesh[1])
    }
    v, f = staged["sidewalk"]
    points, faces = cut_terrain(floor.vertices, floor.triangles, deck.opening)
    underside = deck.soffit
    top = underside.vertices + [0, 0, deck.thickness_m]
    staged["sidewalk"] = np.vstack((v, points, top)), np.vstack((f, faces + len(v)))
    raised["sidewalk"] = np.vstack(
        (raised["sidewalk"], underside.triangles[:, ::-1] + len(v) + len(points))
    )
    return staged


def _blocked(body, area, mesh):
    vertices, faces = map(np.asarray, mesh)
    if not len(faces):
        return False
    nearby = scan_window_faces(vertices, faces, area.bounds)
    return any(
        fragment.intersects(area)
        for fragment in body.occupied_projections(vertices[faces[nearby]])
    )


def install_passage_approach(plan, meshes, ground_faces, plinths, reserved, first_wall):
    walks = (plan, *plan.side_returns)
    area = shapely.union_all([w.footprint for w in walks], grid_size=1e-7)
    blocked = plinths.passage_obstacles(area).union(reserved)
    if area.intersects(blocked):
        return False
    surfaces, raised = grade_surfaces(
        meshes, ground_faces, (*PAVED_WALK_MATERIALS, *SOIL_MATERIALS)
    )
    if not len(surfaces["sidewalk"][1]):
        return False
    before = surfaces.copy()
    extent = area
    for side in plan.side_returns:
        passages = [
            p
            for i in plinths.index.query(side.footprint, "intersects")
            for p in plinths.forms[i].passages
        ]
        pad, reach, z, arms = landing_profile(side, passages)
        extent = extent.union(pad.buffer(reach, join_style="mitre"))
        for key in PAVED_WALK_MATERIALS:
            surfaces[key] = tie_paving(
                *surfaces[key], pad, reach, z, arms, side.footprint
            )
    support = _support(surfaces, area.buffer(1).bounds)
    deck = passage_deck(plan, support, thickness_m=0.025, clearance_m=0.05)
    if deck is None:
        return False
    edges = passage_edges(plan, deck, support)
    if edges is None:
        return False
    piers = passage_deck_piers(
        deck,
        area,
        support,
        radius_m=0.06,
        spacing_m=1.5,
        inset_m=0.16,
        footing_m=0.2,
        reach_m=1.25,
        reserved=blocked,
    )
    if piers is None:
        return False
    xyz = np.concatenate([w.floor.vertices[w.floor.triangles] for w in walks])
    floor = Mesh(xyz.reshape(-1, 3), np.arange(xyz.size // 3).reshape(-1, 3))
    solid = area.difference(deck.opening)
    staged = _stage_floor(surfaces, raised, solid, deck, floor)
    barriers = shapely.union_all([pier.footprint for pier in piers])
    if not plinths.accepts(
        before, surfaces | staged, extent, meshes, ground_faces, added_barriers=barriers
    ):
        return False
    walls = _replace_walls(
        meshes.get("retaining wall", ((), ())), first_wall, solid, support
    )
    additions = MeshBuffers()
    additions.add("bridge metal", deck.soffit.vertices, deck.soffit.triangles)
    draw_road_bridge_piers(additions, piers)
    draw_passage_edges(additions, edges)
    rim = passage_retaining_contacts(plan, support)
    site = WalkGuardSite(area, shapely.GeometryCollection(), shapely.Polygon(), (rim,))
    ground = WallGround.from_triangles(support.vertices[support.triangles])
    probes = site_wall_probes(dict(meshes) | {"retaining wall": walls}, (site,))
    draw_walk_wall_guards(additions, site, blocked, ground.heights, walls=probes)
    body = ClearanceCut(
        xyz + [0, 0, WALK_FINISH_ALLOWANCE_M], WALK_HEADROOM_M - WALK_FINISH_ALLOWANCE_M
    )
    scene = dict(meshes) | staged | {"retaining wall": walls}
    overhead = [(scene[name][0], faces) for name, faces in raised.items() if len(faces)]
    inner = area.buffer(-CONTACT_TOLERANCE_M)
    for mesh in (*scene.values(), *overhead, *additions.values()):
        if _blocked(body, inner, mesh):
            return False
    publish_grade_surfaces(meshes, ground_faces, staged, raised, staged)
    meshes["retaining wall"] = tuple(part.tolist() for part in walls)
    for name, (v, f) in additions.items():
        meshes.add(name, v, f)
    return True
