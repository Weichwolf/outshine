"""Verify contradictions in bounded grade systems during a diagnostic replay."""

from contextlib import contextmanager
from fractions import Fraction
from itertools import combinations, pairwise
from math import ceil, floor, isqrt
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.buildings import boarding_walks
from outshine.architecture.transport import (
    crossing_forks,
    level_crossings,
    passage_approaches,
    pavement_junction_fit,
    pavement_links,
    rail_crossing_surface,
    retained_bends,
    service_walks,
)
from scipy.optimize import linprog
from scipy.sparse import csr_matrix, eye, hstack, vstack


def _gate_knots(mesh, gate):
    """Exact extrema on the supported parts of a horizontal line segment."""
    xyz = mesh.vertices[mesh.triangles]
    xy = xyz[:, :, :2]
    hits = np.all(
        (xy.min(axis=1) <= gate.max(axis=0)) & (xy.max(axis=1) >= gate.min(axis=0)),
        axis=1,
    )
    start, end = [tuple(map(Fraction, point)) for point in gate]

    def side(a, b, p):
        return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])

    for triangle in xyz[hits]:
        a, b, c = [tuple(map(Fraction, row)) for row in triangle]
        area = side(a, b, c)
        if not area:
            continue
        low, high = Fraction(0), Fraction(1)
        z = slope = 0
        for p, q, r in ((a, b, c), (b, c, a), (c, a, b)):
            weight = side(p, q, start) / area
            delta = side(p, q, end) / area - weight
            z += weight * r[2]
            slope += delta * r[2]
            if delta > 0:
                low = max(low, -weight / delta)
            elif delta < 0:
                high = min(high, -weight / delta)
            elif weight < 0:
                break
        else:
            if low <= high:
                yield low, z + low * slope
                yield high, z + high * slope


def _upper_mm(squared):
    # For q > 0 the largest integer strictly below sqrt(q) has square
    # at most ceil(q) - 1. This also handles exact millimetres.
    return 1 + isqrt(ceil(squared * 1000**2) - 1) if squared else 0


def endpoint_change_mm(mesh, path, grade, crossfall):
    """Necessary endpoint movement along a polyline inside a graded strip.

    A transverse offset can use both gradient components. Apply their
    Euclidean norm along every segment and round each run up in mm.
    """
    xy = np.asarray(path.coords)
    first, last = ([z for _, z in _gate_knots(mesh, xy[[i, i]])] for i in (0, -1))
    if not first or not last:
        return None
    rise = max(min(last) - max(first), min(first) - max(last))
    run = sum(
        _upper_mm(
            sum((Fraction(x) - Fraction(y)) ** 2 for x, y in zip(a, b, strict=True))
        )
        for a, b in pairwise(xy)
    )
    norm2 = Fraction(grade) ** 2 + Fraction(crossfall) ** 2
    return max(0, floor(1000 * rise) - _upper_mm(norm2 * Fraction(run, 1000) ** 2))


def elbow_contact_levels(mesh, points):
    """Require unambiguous pavement contacts at the two strip centres."""
    levels = []
    for point in points[::2]:
        values = {z for _, z in _gate_knots(mesh, np.stack([point, point]))}
        if len(values) != 1:
            raise ValueError("Missing or ambiguous elbow contact")
        levels.append(values.pop())
    return levels


def elbow_peak_lower_um(
    points, levels, witness, width, grade, crossfall, *, level_ends
):
    """Check an interior shortcut and bound peak contact movement in microns."""
    a, origin, b, q = [tuple(map(Fraction, p)) for p in (*points, witness)]
    x, y = q[0] - origin[0], q[1] - origin[1]
    allowance = 0
    for end in (a, b):
        dx, dy = end[0] - origin[0], end[1] - origin[1]
        squared = dx**2 + dy**2
        along = dx * x + dy * y
        across = abs(dx * y - dy * x)
        if (
            not squared
            or not 0 <= along <= squared
            or 4 * across**2 > Fraction(width) ** 2 * squared
        ):
            raise ValueError("Witness outside the common rectangle overlap")
        # The segment stays inside this convex strip. For a level end
        # start at the transverse coordinate of q instead of the centre.
        cost = Fraction(grade) * (squared - along)
        if not level_ends:
            cost += Fraction(crossfall) * across
        allowance += _upper_mm(cost**2 * 1000**2 / squared)
    excess = floor(abs(levels[0] - levels[1]) * 10**6) - allowance
    return max(0, excess // 2)


def pinned_cut_bound(mesh, points, grade):
    """Necessary peak cut to replace all pavement along a fixed centreline.

    Pin the start to the highest existing contact. After run s, every
    legal profile lies below z0 + grade*s. The excess of the old pavement
    over this envelope is affine on each crossed triangle. Round each
    partial leg up before subtracting the allowed climb.
    """
    if grade <= 0:
        raise ValueError("Need positive grade")
    points = np.asarray(points, dtype=float)
    start = max((z for _, z in _gate_knots(mesh, points[[0, 0]])), default=None)
    if start is None:
        return None
    limit = Fraction(grade)
    run = 0
    cut = 0
    for a, b in pairwise(points):
        squared = sum(
            (Fraction(x) - Fraction(y)) ** 2 for x, y in zip(a, b, strict=True)
        )
        for t, z in _gate_knots(mesh, np.stack((a, b))):
            station = run + _upper_mm(squared * t**2)
            cut = max(cut, floor(1000 * (z - start) - limit * station))
        run += _upper_mm(squared)
    return cut


def walk_run_bound(mesh, first, last, grade, crossfall, *, last_mesh=None):
    """Bound every continuous graded path joining the two fixed gates."""
    # A proposed floor can replace the old surface at just one gate.
    # Pooling both meshes would admit contacts on the discarded pavement.
    a = [z for _, z in _gate_knots(mesh, first)]
    b = [z for _, z in _gate_knots(mesh if last_mesh is None else last_mesh, last)]
    return _run_bound(first, a, last, b, grade, crossfall)


def transverse_run_bound(mesh, first, axis, grade, crossfall):
    """Bound a walk ending anywhere on a transverse section of a fixed axis.

    Any positive-width contact must follow the existing pavement along the
    axis at or below the crossfall limit. Keep every qualifying face interval,
    even isolated fragments too short for a full contact. Taking their hull
    can only relax the bound. A missing bound does not establish feasibility.
    """
    contacts = _transverse_contacts(mesh, axis, crossfall)
    if contacts is None:
        return None
    last, levels = contacts
    a = [z for _, z in _gate_knots(mesh, first)]
    return _run_bound(first, a, last, levels, grade, crossfall)


def perpendicular_floor_bound(mesh, ring, elevation, axis, grade, crossfall):
    """Bound straight ramps normal to a fixed axis from a level polygon."""
    if grade <= 0 or crossfall < 0:
        raise ValueError("Need positive grade and nonnegative crossfall")
    contacts = _transverse_contacts(mesh, axis, crossfall)
    if contacts is None:
        return None
    _, levels = contacts
    z = Fraction(elevation)
    rise = max(Fraction(0), z - max(levels), min(levels) - z)
    (x, y), (u, v) = [tuple(map(Fraction, point)) for point in axis]
    dx, dy = u - x, v - y
    # Signed distance to the infinite line is affine. Its absolute value
    # achieves a maximum at a polygon vertex, even for a concave floor.
    area = max(abs(dx * (Fraction(b) - y) - dy * (Fraction(a) - x)) for a, b in ring)
    return {
        "maximum_normal_mm": _upper_mm(area**2 / (dx**2 + dy**2)),
        "minimum_run_mm": floor(1000 * rise / Fraction(grade)),
    }


def _transverse_contacts(mesh, axis, crossfall):
    start, end = [tuple(map(Fraction, point)) for point in axis]
    delta = tuple(y - x for x, y in zip(start, end, strict=True))
    if start == end:
        return None
    limit2 = Fraction(crossfall) ** 2 * sum(d * d for d in delta)
    # Each triangle contributes two knots, including coincident endpoints.
    knots = iter(_gate_knots(mesh, axis))
    spans = []
    for (lo, z), (hi, w) in zip(knots, knots, strict=True):
        if hi > lo and (w - z) ** 2 <= limit2 * (hi - lo) ** 2:
            spans.extend(((lo, z), (hi, w)))
    if not spans:
        return None
    stations, levels = zip(*spans, strict=True)
    last = [
        tuple(x + t * d for x, d in zip(start, delta, strict=True))
        for t in (min(stations), max(stations))
    ]
    return last, levels


def _run_bound(first, a, last, b, grade, crossfall):
    if not a or not b:
        return None
    rise = max(Fraction(0), min(a) - max(b), min(b) - max(a))
    # Every straight chord is bounded by the longest corner pair.
    squared = max(
        sum((Fraction(x) - Fraction(y)) ** 2 for x, y in zip(p, q, strict=True))
        for p in first
        for q in last
    )
    limit = Fraction(grade)
    if limit <= 0 or crossfall < 0:
        raise ValueError("Need positive grade and nonnegative crossfall")
    # Even varying the bearing on every face cannot exceed this norm
    # on a continuous surface that is walkable over the entire chord.
    norm2 = limit**2 + Fraction(crossfall) ** 2
    return {
        "minimum_rise_mm": floor(1000 * rise),
        "minimum_run_mm": floor(1000 * rise / limit),
        "maximum_chord_mm": _upper_mm(squared),
        "straight_endpoint_change_mm": max(
            0, floor(1000 * rise) - _upper_mm(squared * limit**2)
        ),
        "continuous_tread_endpoint_change_mm": max(
            0, floor(1000 * rise) - _upper_mm(squared * norm2)
        ),
    }


def strip_expansion_mm2(axis, corridor_width, clear_width, minimum_run_mm):
    """Lower bound on extra plan area for a regular, non-overlapping walk.

    For a unit-speed centreline the normal strip has area element
    (1 - curvature * offset) ds d_offset. Integrating symmetrically
    cancels the curvature term. Thus even bends consume width times run
    if the strip is injective and regular in plan. This excludes stacked
    walks and sharp turns with shared landings from the claim.
    """
    if not 0 < clear_width <= corridor_width or minimum_run_mm < 0:
        raise ValueError("Invalid strip dimensions")
    a, b = axis.coords
    squared = sum((Fraction(x) - Fraction(y)) ** 2 for x, y in zip(a, b, strict=True))
    available = _upper_mm(squared) * Fraction(corridor_width) * 1000
    required = minimum_run_mm * Fraction(clear_width) * 1000
    return max(0, floor(required - available))


def contradiction(matrix, rhs, limit):
    """Return a positive rational exclusion margin for Ax <= b, |x| <= limit."""
    rows, columns = matrix.shape
    # Find candidate nonnegative row weights by minimizing a common slack.
    fit = linprog(
        np.r_[np.zeros(columns), 1.0],
        A_ub=hstack([matrix, -np.ones((rows, 1))]),
        b_ub=rhs,
        bounds=[(-limit, limit)] * columns + [(0.0, None)],
        method="highs-ds",
    )
    if not fit.success:
        return None

    # Treat the assembled binary coefficients as exact rationals. Even a
    # small residual in the weighted columns contributes to the lower bound.
    weights = np.maximum(0, -fit.ineqlin.marginals)
    matrix = matrix.tocsr()
    combined = [Fraction(0)] * columns
    upper = Fraction(0)
    for row in np.flatnonzero(weights):
        weight = Fraction(float(weights[row]))
        upper += weight * Fraction(float(rhs[row]))
        for i in range(matrix.indptr[row], matrix.indptr[row + 1]):
            combined[matrix.indices[i]] += weight * Fraction(float(matrix.data[i]))
    lower = -Fraction(float(limit)) * sum(map(abs, combined))
    return lower - upper if lower > upper else None


def _rail_exclusion(cost, *, A_ub, b_ub, A_eq, b_eq, bounds, **_):
    """Eliminate absolute deviation variables and bound the remaining box."""
    count = np.count_nonzero(cost == 0)
    keep = np.r_[0:count, 2 * count : len(cost)]
    matrix = A_ub[2 * count :]
    assert matrix[:, count : 2 * count].nnz == 0
    constraints = [matrix[:, keep]]
    limits = [b_ub[2 * count :]]
    if A_eq is not None:
        assert A_eq[:, count : 2 * count].nnz == 0
        constraints.extend([A_eq[:, keep], -A_eq[:, keep]])
        limits.extend([b_eq, -b_eq])
    low, high = np.array([bounds[i] for i in keep]).T
    unit = eye(len(keep))
    constraints.extend([unit, -unit])
    limits.extend([high, -low])
    return contradiction(
        vstack(constraints), np.concatenate(limits), float(np.max(np.abs([low, high])))
    )


def _check_total(entry, matrix, rhs, limit, slack, residual, peak):
    """Exclude a smaller sum of exit excesses at the observed peak."""
    count = slack.shape[1]
    if count < 2 or peak <= 1e-6 or peak > limit:
        return
    values = np.zeros(count)
    rows, columns = slack.nonzero()
    np.maximum.at(values, columns, residual[rows] / slack[rows, columns].A1)
    entry["exit_excesses"] = values.tolist()
    trial = float(values.sum()) - 1e-6
    # Add one nonnegative variable per exit. Each is capped at the
    # measured peak, so a common box radius also bounds these variables.
    bounds = vstack((eye(count), -eye(count), np.ones((1, count))))
    system = vstack(
        (
            hstack((matrix, -slack)),
            hstack((csr_matrix((bounds.shape[0], matrix.shape[1])), bounds)),
        )
    )
    limits = np.r_[rhs, np.full(count, peak), np.zeros(count), trial]
    margin = contradiction(system, limits, limit)
    if margin is not None:
        entry.update(excluded_total_excess=trial, total_margin=str(margin))


def _check_peak(entry, matrix, rhs, result):
    change = float(np.max(abs(result)))
    entry["peak_change_m"] = change
    if change > 2e-6:
        margin = contradiction(matrix, rhs, change - 2e-6)
        if margin is not None:
            entry.update(excluded_change_m=change - 2e-6, margin=str(margin))


def _rise_witness(profile, run):
    """Check the seam inequality on stored knots without rounding a distance."""
    grade = Fraction(pavement_links.MAXIMUM_GRADE)
    cross = Fraction(pavement_links.CROSSING_CROSSFALL)
    allowance = 2 * (
        grade * Fraction(float(run)) + Fraction(pavement_links.CONTACT_TOLERANCE_M)
    )
    for a, b in combinations(profile.coords, 2):
        dx, dy, dz = (Fraction(x) - Fraction(y) for x, y in zip(a, b, strict=True))
        rise = abs(dz) - allowance
        if rise > 0 and rise**2 > cross**2 * (dx**2 + dy**2):
            return [a, b]
    return None


@contextmanager
def audit_ties():
    """Check strict straight, bend and boarding pad systems during replay."""
    attempts = []
    retained = service_walks._retained_service_walk
    solve = pavement_junction_fit._solve
    excess_rise = pavement_links._excess_rise

    check_profile = service_walks._seam_within_grade

    def check_fork(cost, *, A_ub, b_ub, bounds, **options):
        fit = linprog(cost, A_ub=A_ub, b_ub=b_ub, bounds=bounds, **options)
        entry = {"fork_landing": True, "status": "unresolved"}
        attempts.append(entry)
        if fit.success:
            entry.update(
                status="candidate before site checks", extra_rise_m=float(fit.fun)
            )
        # The last column only relaxes the landing height envelope.
        # Fix it at the trial cap and exclude the remaining box.
        trial = float(fit.fun) - 1e-6 if fit.success else bounds[-1][1]
        if trial >= 0:
            slack = A_ub[:, -1].toarray().ravel()
            assert np.all((slack == 0) | (slack == -1))
            limit = max(max(abs(lo), abs(hi)) for lo, hi in bounds[:-1])
            margin = contradiction(
                A_ub[:, :-1], np.nextafter(b_ub - slack * trial, np.inf), limit
            )
            if margin is not None:
                entry.update(excluded_rise_m=trial, margin=str(margin))
        return fit

    def check_seam(profile):
        if check_profile(profile):
            return True
        cap = Fraction(service_walks._MAXIMUM_VERGE_GRADE)
        for a, b in pairwise(profile.coords):
            dx, dy, dz = (Fraction(x) - Fraction(y) for x, y in zip(a, b, strict=True))
            if dz**2 > cap**2 * (dx**2 + dy**2):
                attempts.append({"status": "seam grade exceeded", "knots_m": [a, b]})
                break
        else:
            attempts.append({"status": "unresolved", "seam": True})
        return False

    def observe(course, width, surfaces, reserved, factors, extra=(0, 0), *, ties=None):
        if factors is None:
            return retained(course, width, surfaces, reserved, factors)
        entry = {
            "walk_m": round(course.length, 3),
            "factors": factors,
            "extension": extra,
            "ties_m": ties,
            "status": "unresolved",
        }

        def measure(profile, length):
            excess = excess_rise(profile, length)
            if excess > 0:
                entry.update(status="rise bound exceeded", excess_m=float(excess))
            return excess

        def check(mesh, grid, system, rhs, scale, pinned, vertical_limit, *, budget):
            result = solve(
                mesh, grid, system, rhs, scale, pinned, vertical_limit, budget=budget
            )
            if result is None:
                matrix = system[:, :-1][:, ~pinned]
                margin = contradiction(matrix, rhs, vertical_limit)
                if margin is not None:
                    entry.update(status="infeasible mesh", margin=str(margin))
            return result

        with (
            patch.object(pavement_links, "_excess_rise", measure),
            patch.object(pavement_junction_fit, "_solve", check),
        ):
            fit = retained(course, width, surfaces, reserved, factors, extra, ties=ties)
        if fit is not None:
            entry["status"] = "candidate before site checks"
        attempts.append(entry)
        return fit

    def measure_seam(profile, run):
        excess = excess_rise(profile, run)
        if excess > 0:
            pair = _rise_witness(profile, run)
            attempts.append(
                {
                    "seam_extension_m": float(run),
                    "knots_m": pair,
                    "status": "rise bound exceeded" if pair else "unresolved",
                }
            )
        return excess

    fit_approach = passage_approaches.fit_retained_bend

    def check_approach(course, *args, **kwargs):
        first = len(attempts)
        result = fit_approach(course, *args, **kwargs)
        if len(attempts) == first:
            attempts.append({"status": "unresolved"})
        attempts[-1].update(
            approach_m=round(course.length, 3), accepted=result is not None
        )
        return result

    fit_bend = retained_bends.fit_walk_grades

    def check_bend(mesh, area, bands, pinned, limit, grade, crossfall, **options):
        result = fit_bend(mesh, area, bands, pinned, limit, grade, crossfall, **options)
        if result is None and not options.get("strict_ties"):
            attempts.append({"bend": True, "status": "unresolved"})
            return None
        strict = options.pop("strict_ties", False)
        options.pop("minimize_peak", False)
        drainage = options.pop("drainage", ())
        system, rhs, scale, _ = pavement_junction_fit.junction_grade_constraints(
            mesh,
            area,
            (),
            shapely.Polygon(),
            bands,
            grade,
            crossfall,
            separate_ties=True,
            **options,
        )
        if drainage:
            grid = shapely.polygons(mesh.vertices[mesh.triangles, :2])
            system, rhs, _ = pavement_junction_fit.constrain_drainage(
                mesh, grid, system, rhs, scale, drainage
            )
        slack = -system[:, len(pinned) :]
        elastic = np.asarray(slack.sum(axis=1)).ravel()
        matrix = system[:, : len(pinned)]
        if result is None:
            # All excess variables are fixed at zero on strict ties.
            # A failed numerical solve alone cannot exclude this layout.
            entry = {"bend": True, "status": "unresolved"}
            margin = contradiction(matrix[:, ~pinned], rhs, limit)
            if margin is not None:
                entry.update(status="infeasible mesh", margin=str(margin))
            attempts.append(entry)
            return None
        active = elastic > 0
        residual = matrix @ result - rhs
        peak = max(0.0, float((residual[active] / elastic[active]).max(initial=0)))
        entry = {
            "bend": True,
            "fitted_grade_cap": grade + peak,
            "status": "fitted mesh",
        }
        # Exclude a slightly smaller cap on the same triangulation. The
        # numerical solution itself is checked on the emitted pavement.
        if peak > 1e-6:
            trial = peak - 1e-6
            margin = contradiction(matrix[:, ~pinned], rhs + elastic * trial, limit)
            if margin is not None:
                entry.update(excluded_grade_cap=grade + trial, margin=str(margin))
        _check_total(entry, matrix[:, ~pinned], rhs, limit, slack, residual, peak)
        if strict:
            _check_peak(entry, matrix[:, ~pinned], rhs, result)
        attempts.append(entry)
        return result

    fit_pad = boarding_walks._fit_pad
    grade_pad = boarding_walks.fit_walk_grades

    def observe_pad(pavement, pad, frame):
        entry = {
            "pad_enu_m": pad.origin.tolist(),
            "area_m2": pad.extent.area,
            "status": "unresolved",
        }

        def check(mesh, area, bands, pinned, limit, grade, crossfall, **options):
            result = grade_pad(
                mesh, area, bands, pinned, limit, grade, crossfall, **options
            )
            options.pop("minimize_peak")
            system, rhs, _, _ = pavement_junction_fit.junction_grade_constraints(
                mesh, area, (), shapely.Polygon(), bands, grade, crossfall, **options
            )
            matrix = system[:, :-1][:, ~pinned]
            if result is None:
                margin = contradiction(matrix, rhs, limit)
                if margin is not None:
                    entry.update(status="infeasible mesh", margin=str(margin))
            else:
                _check_peak(entry, matrix, rhs, result)
            return result

        with patch.object(boarding_walks, "fit_walk_grades", check):
            fitted = fit_pad(pavement, pad, frame)
        if fitted is not None:
            entry["status"] = "fitted mesh"
        attempts.append(entry)
        return fitted

    rail_fit = level_crossings.fit_crossing_surface
    rail_solve = rail_crossing_surface.linprog

    def check_rail(tracks, *args, **kwargs):
        if not all(bed.walk for bed in tracks):
            return rail_fit(tracks, *args, **kwargs)
        trials = []

        def check(*a, **kw):
            result = rail_solve(*a, **kw)
            row = {"status": int(result.status)}
            if not result.success:
                margin = _rail_exclusion(*a, **kw)
                if margin is not None:
                    row["margin"] = str(margin)
            trials.append(row)
            return result

        with patch.object(rail_crossing_surface, "linprog", check):
            surface = rail_fit(tracks, *args, **kwargs)
        attempts.append(
            {
                "rail_ends": [[bed.free_start, bed.free_exit] for bed in tracks],
                "axis_lengths_m": [bed.axis.length for bed in tracks],
                "status": "fitted mesh" if surface is not None else "unresolved",
                "trials": trials,
            }
        )
        return surface

    with (
        patch.object(crossing_forks, "linprog", check_fork),
        patch.object(level_crossings, "fit_crossing_surface", check_rail),
        patch.object(boarding_walks, "_fit_pad", observe_pad),
        patch.object(service_walks, "_retained_service_walk", observe),
        patch.object(service_walks, "_excess_rise", measure_seam),
        patch.object(service_walks, "_seam_within_grade", check_seam),
        patch.object(retained_bends, "fit_walk_grades", check_bend),
        patch.object(passage_approaches, "fit_retained_bend", check_approach),
    ):
        yield attempts
