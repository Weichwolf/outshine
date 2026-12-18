"""Grade a lower stair landing and its turn onto a straight sidewalk together."""

from dataclasses import replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.crossing_approaches import (
    _WALK_OPTIONS,
    _bands,
    _coverage,
    _local_surfaces,
)
from outshine.architecture.transport.passage_guards import DROP_M
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.paved_walk_routes import (
    PavedWalkSurface,
    find_paved_walk,
)
from outshine.architecture.transport.pavement_crossing_fit import CROSSING_CROSSFALL
from outshine.architecture.transport.pavement_junction_fit import (
    _crossing_lattice,
    _rebuild_crossing,
    _rebuild_seam,
    fit_walk_grades,
)
from outshine.architecture.transport.retaining_contacts import (
    retaining_surface_contacts,
)
from outshine.architecture.transport.walk_approach_grades import PASSAGE_WIDTH_M
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import replace_terrain_patch

from .entrances import PATH_OVERLAP_M, WALK_WIDTH_M

# Leave the outer 6 cm of a 1.8 m sidewalk at its original grade.
_HALF_RUN_M = 1.5
_PATCH_DEPTH_M = 1.74
_SWEEP_RADIUS_M = PASSAGE_WIDTH_M / 2 + 0.004


def _routes_supported(mesh, area, courses):
    support = PavedWalkSurface(mesh)
    return all(
        find_paved_walk(
            support,
            area,
            line.coords[0],
            line.coords[-1],
            verified_guides=(line,),
            **(_WALK_OPTIONS | {"maximum_traces": 3}),
        )
        is not None
        for line in courses
    )


def _supported_strip(mid, along, across, cover, reserved):
    # Shorten only the transition where free sidewalk ends. Preserve
    # the through route and at least one passage width beyond each end.
    supported = cover.buffer(CONTACT_TOLERANCE_M)
    reaches = []
    for direction in (-1, 1):
        for margin in (_HALF_RUN_M, _HALF_RUN_M - PASSAGE_WIDTH_M / 2, PASSAGE_WIDTH_M):
            end = mid + direction * (_HALF_RUN_M + margin) * along
            part = _strip(mid, end, across)
            if (
                supported.covers(part)
                and not reserved.query(part.buffer(0.001), "intersects").size
            ):
                reaches.append(end)
                break
        else:
            return None
    return _strip(*reaches, across)


def _strip(start, end, across):
    depth = _PATCH_DEPTH_M * across
    return shapely.Polygon([start, end, end + depth, start + depth])


def _stair_landing(front):
    stair = shapely.get_coordinates(front.stairs)
    toe = stair[2:4].mean(axis=0)
    forward = toe - stair[:2].mean(axis=0)
    landing = toe + forward / np.linalg.norm(forward) * (WALK_WIDTH_M / 2)
    return toe, landing


def fit_paved_apron(front, course, surfaces, reserved):
    """Join a paved stair apron and the last sidewalk segment across their seam."""
    _, landing = _stair_landing(front)
    node = course.coords[0]
    arm = shapely.LineString([landing, node])
    if arm.length < PASSAGE_WIDTH_M or not front.approach.buffer(
        PASSAGE_WIDTH_M / 2
    ).covers(arm):
        return None
    radius = 2 * PASSAGE_WIDTH_M
    window = arm.buffer(radius)
    if reserved.query(window, "intersects").size:
        return None
    local = _local_surfaces(surfaces, window, ("sidewalk", "paving", "road"))
    cover = _coverage(local)
    pavement = cover["sidewalk"].union(cover["paving"])
    area = (
        window.intersection(pavement, grid_size=1e-6)
        .difference(front.stairs, grid_size=1e-6)
        .buffer(0)
    )
    if (
        area.geom_type != "Polygon"
        or area.intersection(cover["road"]).area > CONTACT_TOLERANCE_M**2
        or not area.buffer(CONTACT_TOLERANCE_M).covers(arm.buffer(_SWEEP_RADIUS_M))
    ):
        return None
    native = np.concatenate(
        [local[name][0][local[name][1]] for name in ("sidewalk", "paving")]
    )
    if _routes_supported(_triangle_mesh(native), area, (arm,)):
        return None
    # Continue the incoming grade through the rim of the edit.
    lead = substring(course, 0, radius + PASSAGE_WIDTH_M)
    bands = tuple(
        band
        for line in (arm, lead)
        for band in _bands(line, _SWEEP_RADIUS_M, segments=16)
    )
    mesh = _crossing_lattice(
        area,
        local,
        (*(r.boundary for r, _ in bands), cover["sidewalk"].boundary),
        0.24,
        boundary_noding_m=0.08,
        origin=np.asarray(node),
    )
    if mesh is None:
        return None
    fit = _rebuild_crossing(
        mesh,
        area,
        local,
        (),
        shapely.Polygon(),
        bands,
        (MAXIMUM_GRADE - 1e-5, CROSSING_CROSSFALL - 2e-5),
        0.12,
        None,
        retessellate=True,
    )

    if fit is None or "road" in fit.surface:
        return None
    panels = np.concatenate(
        [part.vertices[part.triangles] for part in fit.surface.values()]
    )
    if _routes_supported(
        _triangle_mesh(panels), area, (arm, substring(lead, 0, PASSAGE_WIDTH_M))
    ):
        return fit
    return None


def _triangle_mesh(triangles):
    return Mesh(triangles.reshape(-1, 3), np.arange(triangles.size // 3).reshape(-1, 3))


def fit_stair_turn(front, sidewalk, ground, reserved):
    walk = front.walk
    tol = CONTACT_TOLERANCE_M
    toe, landing = _stair_landing(front)
    ends = shapely.get_coordinates(walk.contact)[[0, -1]]
    if np.linalg.norm(ends[1] - ends[0]) < PASSAGE_WIDTH_M:
        return None
    if not shapely.LineString(ends).buffer(tol).covers(walk.contact):
        return None
    mid = ends.mean(axis=0)
    along = ends[1] - ends[0]
    along /= np.linalg.norm(along)
    across = along[::-1] * [-1, 1]
    if (mid - landing) @ across < 0:
        across *= -1
    offset = (landing - mid) @ along
    if not PASSAGE_WIDTH_M / 2 < abs(offset) <= _HALF_RUN_M:
        return None
    # Set the bend back from the far corner of the link. Keep a separate
    # longitudinal band through the turn for pedestrians continuing straight.
    inset = mid + PATH_OVERLAP_M * across
    bend = inset + np.sign(offset) * along * (PASSAGE_WIDTH_M / 4)
    approach = shapely.LineString([landing, bend, inset + offset * along])
    through = shapely.LineString(
        mid + PASSAGE_WIDTH_M * across + np.outer([-_HALF_RUN_M, _HALF_RUN_M], along)
    )
    courses = (approach, through)
    edge = mid + np.outer([-2, 2], along) * _HALF_RUN_M
    strip = _strip(*edge, across)
    surfaces = {
        "sidewalk": sidewalk,
        "paving": (walk.mesh.vertices, walk.mesh.triangles),
    }
    local = _local_surfaces(surfaces, strip.union(walk.footprint), tuple(surfaces))
    cover = shapely.union_all(local["sidewalk"][2], grid_size=1e-6)
    if reserved.query(strip.buffer(0.001), "intersects").size or not cover.buffer(
        tol
    ).covers(strip):
        strip = _supported_strip(mid, along, across, cover, reserved)
        if strip is None:
            return None
    side = strip.buffer(0.001, join_style=2).intersection(cover, grid_size=1e-6)
    area = shapely.union_all([walk.footprint, side], grid_size=1e-6)
    bands = tuple(band for line in courses for band in _bands(line, _SWEEP_RADIUS_M))
    if area.geom_type != "Polygon" or not all(area.covers(r) for r, _ in bands):
        return None
    bands += _bands(shapely.LineString([toe, landing]), _SWEEP_RADIUS_M)
    native = np.concatenate([v[t] for v, t, _ in local.values()])
    if _routes_supported(
        _triangle_mesh(native),
        area,
        courses,
    ):
        return None
    mesh = _crossing_lattice(
        area,
        local,
        (walk.contact, *(r.boundary for r, _ in bands)),
        0.24,
        boundary_noding_m=0.08,
        origin=toe,
    )
    if mesh is None:
        return None
    pts = shapely.points(mesh.vertices[:, :2])
    # The sidewalk perimeter and bottom riser stay fixed. The free apron
    # edges receive new retaining faces down to the original terrain.
    pinned = (
        shapely.dwithin(pts, area.boundary, 2 * tol)
        & shapely.dwithin(pts, side, 2 * tol)
    ) | shapely.dwithin(pts, front.stairs, tol)
    change = fit_walk_grades(
        mesh,
        area,
        bands,
        pinned,
        0.12,
        MAXIMUM_GRADE - 0.00001,
        CROSSING_CROSSFALL - 0.00002,
        surface_grade=2 * MAXIMUM_GRADE,
    )
    if change is None:
        return None
    v = mesh.vertices.copy()
    v[:, 2] += change
    faces = mesh.triangles
    grid = shapely.polygons(v[faces, :2])
    if not _rebuild_seam(
        area, {"sidewalk": local["sidewalk"]}, grid, v[faces]
    ) or not _routes_supported(Mesh(v, faces), area, courses):
        return None
    # The contact is a lattice break, so no face straddles both materials.
    on_side = shapely.contains_xy(side, *v[faces, :2].mean(axis=1).T)
    apron = Mesh(v, faces[~on_side])
    rim = walk.footprint.buffer(tol).difference(
        front.stairs.union(walk.contact).buffer(4 * tol)
    )
    retaining = retaining_surface_contacts(apron, rim, ground.index, ground.heights)
    if retaining is None or np.any(abs(retaining[0][:, :, 2] - retaining[1]) >= DROP_M):
        return None
    updated = replace(walk, mesh=apron, retaining=retaining, courses=courses)
    return (
        updated,
        replace_terrain_patch(*sidewalk, v, faces[on_side], footprint=side),
        side,
    )
