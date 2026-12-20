from contextvars import ContextVar
from dataclasses import dataclass

import numpy as np
import shapely

from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.grade_constraints import (
    LANDING_CROSSFALL,
    corridor_faces,
)
from outshine.architecture.transport.heights import (
    GRADE_NORMALIZED_TOLERANCE,
    HeightBudget,
    _gradient_matrix,
    _gradient_weights,
    fit_surface_heights,
)
from outshine.architecture.transport.passage_guards import DROP_M
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.retaining_contacts import (
    retaining_surface_contacts,
)
from outshine.contracts import Mesh
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.wall_ground import WallGround

FIT_BUDGET = HeightBudget(time_limit_s=1, max_vertices=1024, max_faces=2048)
walk_timeout = ContextVar("walk_timeout", default=None)


def _fit_heights(*args, **kwargs):
    fit = fit_surface_heights(*args, **kwargs)
    if walk_timeout.get() is not None and (
        fit.report.get("solver_status") == "MaxTime" or fit.report.get("reason") == "time_budget_exhausted"
    ):
        walk_timeout.set(True)
    return fit


@dataclass(frozen=True, slots=True)
class EntranceWalk:
    footprint: shapely.Polygon
    mesh: Mesh
    contact: shapely.LineString | shapely.MultiLineString
    retaining: tuple
    courses: tuple = ()


def _contact_profiles(ground, edge):
    hits = ground.index.query(edge, "dwithin", CONTACT_TOLERANCE_M)
    return shapely.intersection(ground.index.geometries[hits], edge, grid_size=1e-6)


def _trim_rounded_rim(surface):
    """Discard only sub-tolerance wedges against a free outer edge."""
    faces = surface.triangles
    xy = surface.vertices[faces, :2]
    edges = np.roll(xy, -1, axis=1) - xy
    lengths = np.linalg.norm(edges, axis=2)
    a, b = edges[:, 0], edges[:, 1]
    twice_area = abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])
    thin = np.flatnonzero(twice_area <= CONTACT_TOLERANCE_M * lengths.max(axis=1))
    if not len(thin):
        return surface
    # A shared long edge can carry an interior grade break. Keep both faces.
    codes = np.sort(np.stack((faces, np.roll(faces, -1, axis=1)), axis=2), axis=2)
    keys = codes[:, :, 0].astype(np.int64) * len(surface.vertices) + codes[:, :, 1]
    _, inverse, counts = np.unique(
        keys.ravel(), return_inverse=True, return_counts=True
    )
    longest = lengths[thin].argmax(axis=1)
    exposed = counts[inverse.reshape(keys.shape)[thin, longest]] == 1
    if not exposed.any():
        return surface
    kept = np.delete(faces, thin[exposed], axis=0)
    used, inverse = np.unique(kept, return_inverse=True)
    return Mesh(surface.vertices[used], inverse.reshape(-1, 3))


def _reduce_crossfall(mesh, frames, course, width, pins):
    """Limit transverse grade on every swept leg, including both sides of a bend."""
    xy, faces = mesh.vertices[:, :2], mesh.triangles
    panels = shapely.STRtree(shapely.polygons(xy[faces]))
    ids, along, _ = corridor_faces(panels, shapely.get_parts(course), width)
    if not len(ids):
        return mesh
    across = along[:, ::-1] * [-1, 1]
    shared = course.geom_type == "MultiLineString"
    if shared:
        # Use the same normalized excess for longitudinal and transverse tilt.
        scaled = along * (LANDING_CROSSFALL / MAXIMUM_GRADE)
        directions = np.stack((across, -across, scaled, -scaled), axis=1)
    else:
        directions = np.stack((across, -across), axis=1)
    gradients = np.einsum("tij,tjk->tik", directions, _gradient_weights(xy, faces[ids]))
    rows = _gradient_matrix(faces[ids], gradients, len(xy))[:, : len(xy)]
    previous = abs(rows @ mesh.vertices[:, 2])
    limits = np.full(len(previous), LANDING_CROSSFALL)
    if np.all(previous <= limits):
        return mesh
    fit = _fit_heights(
        mesh, frames, fixed=pins, budget=FIT_BUDGET, ceiling=(rows, limits)
    )
    if fit.report.get("reason") == "infeasible_contacts_or_grade_constraints":
        # A sloping public edge can force excess crossfall. Smooth the free
        # interior without making any transverse violation worse.
        flat = Mesh(np.c_[xy, np.full(len(xy), np.mean(list(pins.values())))], faces)
        fit = _fit_heights(
            flat,
            frames,
            fixed=pins,
            budget=FIT_BUDGET,
            ceiling=(rows, np.maximum(limits, previous)),
            area_weighted=True,
            bend_length_m=width / 2,
        )
        base = fit.mesh if fit.mesh is not None else mesh
        remaining = abs(rows @ base.vertices[:, 2])
        if np.all(remaining <= limits + 1e-7):
            return base
        area = shapely.area(panels.geometries)
        costs = (
            np.repeat(area[ids], directions.shape[1])
            * width**2
            / (area.sum() / len(xy))
        )
        refined = _fit_heights(
            base,
            frames,
            fixed=pins,
            budget=FIT_BUDGET,
            ceiling=(rows, np.maximum(limits, remaining)),
            preferred_ceiling=(LANDING_CROSSFALL, costs),
            area_weighted=True,
            bend_length_m=width / 2,
        )
        return refined.mesh if refined.mesh is not None else base
    return fit.mesh if fit.mesh is not None else mesh


def _ease_steep_court(surface, fit, pins):
    """Narrow the feasible grade interval without moving either stair or street."""
    lower = MAXIMUM_GRADE
    upper = fit.report["maximum_face_grade"]
    # Five bisections leave at most 1/32 of the original excess grade.
    for _ in range(5):
        if upper - lower <= LANDING_CROSSFALL / 4:
            break
        grade = (lower + upper) / 2
        frames = np.broadcast_to(np.eye(2) / grade, (len(surface.triangles), 2, 2))
        trial = _fit_heights(surface, frames, fixed=pins, budget=FIT_BUDGET)
        if trial.mesh is not None:
            fit = trial
            upper = trial.report["maximum_face_grade"]
        elif trial.report.get("reason") == "infeasible_contacts_or_grade_constraints":
            lower = grade
        else:
            break
    return fit


def _steep_tie(footprint, landing, level, walk, profiles, grade):
    """Bound the rise along supported straight runs to the native seam."""
    xy = shapely.get_coordinates(profiles)
    if not len(xy) or landing.is_empty:
        return False
    start = landing.representative_point()
    if not landing.contains(start) or not footprint.contains(start):
        return False
    origin = shapely.get_coordinates(start)[0]
    # The final seam check samples these same positions. Keep height and
    # run paired even when the street climbs obliquely across the entrance.
    levels = walk.heights(xy)
    run = np.linalg.norm(xy - origin, axis=1)
    # Integrating the grade limit along a covered line bounds the change
    # across every triangle it traverses. Allow for both rounded contacts.
    limit = abs(grade) * (1 + GRADE_NORMALIZED_TOLERANCE)
    allowance = 4 * CONTACT_TOLERANCE_M * (1 + limit)
    steep = np.isfinite(levels) & (abs(levels - level) > run * limit + allowance)
    if not steep.any():
        return False
    # A chord across a corner or hole says nothing about a winding walk.
    ends = xy[steep]
    lines = shapely.linestrings(np.stack((np.broadcast_to(origin, ends.shape), ends), axis=1))
    return bool(shapely.covers(footprint, lines).any())


def _exceeds_walk_grade(surface, pins, grade):
    """Prove infeasibility only along paths of actual mesh edges."""
    # On each triangle the height change along an edge cannot exceed
    # its horizontal length times the allowed gradient norm.
    xy = surface.vertices[:, :2]
    faces = surface.triangles
    a, b = faces.ravel(), faces[:, [1, 2, 0]].ravel()
    run = np.linalg.norm(xy[a] - xy[b], axis=1)
    rise = run * abs(grade) * (1 + GRADE_NORMALIZED_TOLERANCE)
    ids = np.fromiter(pins, dtype=np.intp)
    levels = np.fromiter(pins.values(), dtype=float)
    upper = np.full(len(xy), np.inf)
    upper[ids] = levels
    # Each pass extends the upper bounds by one edge in either direction.
    # A partial search can miss a conflict, so leave undecided cases to the fit.
    for _ in range(16):
        previous = upper.copy()
        np.minimum.at(upper, a, previous[b] + rise)
        np.minimum.at(upper, b, previous[a] + rise)
        # Cover the retry's quarter-tolerance motion and solver residuals
        # at both endpoints, even when both are public path contacts.
        if np.any(upper[ids] < levels - CONTACT_TOLERANCE_M):
            return True
        if np.array_equal(upper, previous):
            break
    return False


def fit_entrance_walk(
    area,
    landing,
    doorway,
    level,
    width,
    ground,
    walk,
    *,
    grade=MAXIMUM_GRADE,
    course=None,
    additional_landings=(),
):
    tol = CONTACT_TOLERANCE_M
    landings = ((landing, level), *additional_landings)
    if additional_landings:
        landing = shapely.union_all([part for part, _ in landings])
    area = polygonal_area(area)
    # A clipped walk and street edge can be a rounding step apart before snapping.
    nearby = walk.index.geometries[walk.index.query(area, "dwithin", tol)]
    if not len(nearby):
        return None
    pavement = polygonal_area(shapely.union_all(nearby, grid_size=1e-6))
    if pavement.is_empty:
        return None
    footprint = area.difference(pavement, grid_size=1e-6)
    if footprint.geom_type != "Polygon" or not footprint.buffer(tol).covers(landing):
        return None
    # Clip the original edge once. Intersecting two rounded cuts can split a straight tie.
    contact = pavement.boundary.intersection(area, grid_size=1e-6)
    contact = shapely.line_merge(contact)
    # Shared landings can meet the street separately around a strip of soil.
    ties = shapely.get_parts(contact)
    if not 1 <= len(ties) <= len(landings) or np.any(
        shapely.length(ties) < width - tol
    ):
        return None
    # On an oblique tie the highest point need not have the shortest run.
    # Let the triangle constraints test each rise at its actual position.
    if walk.height_range(contact) is None:
        return None

    native_pieces = _contact_profiles(walk, contact)
    if not additional_landings and _steep_tie(footprint, landing, level, walk, native_pieces, grade):
        return None
    sections = shapely.get_parts(native_pieces)
    breaks = sections[shapely.get_type_id(sections) == 1]
    supported = True

    def prior(xy):
        nonlocal supported
        z = ground.heights(xy)
        missing = ~np.isfinite(z)
        if missing.any():
            sites = shapely.points(xy[missing])
            supported = bool(shapely.dwithin(sites, landing, tol).all())
            levels = np.full(len(sites), level, dtype=float)
            for part, elevation in additional_landings:
                levels[shapely.dwithin(sites, part, tol)] = elevation
            z[missing] = levels
        return z

    surface = patch_mesh(
        footprint, prior, np.zeros(2), width / 2, breaks=(landing.boundary, *breaks)
    )
    if not supported:
        return None
    surface = _trim_rounded_rim(surface)
    if not len(surface.triangles):
        return None
    points = shapely.points(surface.vertices[:, :2])
    landing_pins = {}
    for part, elevation in landings:
        on_landing = np.flatnonzero(shapely.dwithin(points, part, tol))
        if len(on_landing) < 3 or any(
            abs(landing_pins.get(i, elevation) - elevation) > tol for i in on_landing
        ):
            return None
        landing_pins.update(dict.fromkeys(on_landing, elevation))
    on_contact = np.flatnonzero(shapely.dwithin(points, contact, tol))
    if len(on_contact) < 2:
        return None
    levels = walk.heights(surface.vertices[on_contact, :2])
    if not np.isfinite(levels).all():
        return None
    contact_levels = dict(zip(on_contact, levels, strict=True))
    pins = contact_levels | landing_pins
    if _exceeds_walk_grade(surface, pins, grade):
        return None
    frames = np.broadcast_to(np.eye(2) / grade, (len(surface.triangles), 2, 2))
    fit = _fit_heights(surface, frames, fixed=pins, budget=FIT_BUDGET)
    if (
        fit.mesh is None
        and fit.report.get("reason") == "infeasible_contacts_or_grade_constraints"
    ):
        allowance = tol / 4
        ranges = {
            corner: (height - allowance, height + allowance)
            for corner, height in contact_levels.items()
            if corner not in landing_pins
        }
        fit = _fit_heights(
            surface, frames, fixed=landing_pins, ranges=ranges, budget=FIT_BUDGET
        )
    mesh = fit.mesh
    if mesh is None:
        return None
    fitted_ground = WallGround.from_triangles(mesh.vertices[mesh.triangles])
    points = shapely.get_coordinates(
        [*native_pieces, *_contact_profiles(fitted_ground, contact)]
    )
    levels = np.stack([fitted_ground.heights(points), walk.heights(points)])
    if (
        not len(points)
        or not np.isfinite(levels).all()
        or np.ptp(levels, axis=0).max() > tol
    ):
        return None
    open_edges = shapely.union_all([doorway, contact]).buffer(4 * tol)
    # Subdivided mesh edges may be a rounding step off the snapped footprint.
    rim = footprint.buffer(tol).difference(open_edges)
    retaining = retaining_surface_contacts(mesh, rim, ground.index, ground.heights)
    if retaining is None or np.any(abs(retaining[0][:, :, 2] - retaining[1]) >= DROP_M):
        return None
    pins = {i: mesh.vertices[i, 2] for i in contact_levels | landing_pins}
    adjusted = mesh
    if additional_landings and grade > MAXIMUM_GRADE:
        fit = _ease_steep_court(surface, fit, pins)
        adjusted = fit.mesh
        cap = max(MAXIMUM_GRADE, fit.report["maximum_face_grade"])
        frames = np.broadcast_to(np.eye(2) / cap, frames.shape)
    if course is not None:
        adjusted = _reduce_crossfall(adjusted, frames, course, width, pins)
    if adjusted is not mesh:
        sides = retaining_surface_contacts(adjusted, rim, ground.index, ground.heights)
        if sides is not None and np.all(abs(sides[0][:, :, 2] - sides[1]) < DROP_M):
            mesh, retaining = adjusted, sides
    return EntranceWalk(footprint, mesh, contact, retaining)
