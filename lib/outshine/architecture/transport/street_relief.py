"""Estimate a shared ground datum beneath steep street and tram corridors."""

import clarabel
import numpy as np
import shapely
from scipy import sparse
from scipy.ndimage import binary_propagation, distance_transform_edt
from scipy.sparse import eye, vstack
from scipy.sparse.linalg import spsolve

from outshine.terrain.ground_surface import at_grade_width
from outshine.terrain.lattice import axes

from .grade_constraints import ROAD_CROSSFALL_LIMIT
from .heights import _gradient_matrix, _gradient_weights, surface_bends
from .passage_pavement import MAXIMUM_GRADE
from .pavement_crossing_fit import CROSSING_CROSSFALL
from .rail_parameters import (
    TRAM_BED_WIDTH_M,
    TRAM_GRADE_LIMIT,
)
from .road_grade_contacts import GRADE_CHANGE_PER_M
from .road_grades import GRADE_BUDGET, GRADE_SUPPORT_M, SHOULDER_GRADE, GradeMesh
from .tram_grades import TRAM_CROSSLEVEL_M
from .tram_rails import RAIL_HEAD_SPACING_M


def _walks(features):
    for name, shape, tags in features:
        if name != "transportation" or tags.get("class") != "path":
            continue
        width = at_grade_width(tags)
        if width is None:
            continue
        grade = SHOULDER_GRADE if tags.get("subclass") == "steps" else MAXIMUM_GRADE
        for line in shapely.get_parts(shape):
            if line.geom_type == "LineString" and not line.is_empty:
                yield line, width, grade


def street_datum(
    vertices, quads, tracks, carriageways, water, *, features=(), seam=None, mesh=None
):
    """Fit shared street and tram relief before placing fixed contacts."""
    if not tracks or not carriageways:
        return vertices
    xy, z = vertices[:, :2], vertices[:, 2]
    mesh = mesh or GradeMesh(vertices, quads)
    faces, index = mesh.faces, mesh.index
    hit, bearing, _ = mesh.corridor(tracks, TRAM_BED_WIDTH_M)
    track = faces[hit]
    slopes = np.einsum("fij,fj->fi", _gradient_weights(xy, track), z[track])
    crossfall = abs(np.sum(slopes * bearing[:, ::-1] * [1, -1], axis=1))
    grade = abs(np.sum(slopes * bearing, axis=1))
    severe = hit[crossfall > SHOULDER_GRADE]
    if seam is None:
        compound = hit[(crossfall > ROAD_CROSSFALL_LIMIT) & (grade > TRAM_GRADE_LIMIT)]
        if not len(severe) and not len(compound):
            return vertices
    else:
        severe = hit[
            seam[hit // 2]
            & (
                (grade > TRAM_GRADE_LIMIT)
                | (crossfall > TRAM_CROSSLEVEL_M / RAIL_HEAD_SPACING_M)
            )
        ]
        if not len(severe):
            return vertices

    lines, widths, limits = zip(*carriageways, strict=True)
    roads, heading, owner = mesh.corridor(lines, widths)
    seeds = severe
    if seam is None:
        seeds = np.union1d(severe, np.intersect1d(compound, roads))
        if not len(seeds):
            return vertices

    east, north = axes(vertices)
    spacing = (north[1] - north[0], east[1] - east[0])

    def distance_to(selected):
        outside = np.ones(len(z), dtype=bool)
        outside[faces[selected]] = False
        return distance_transform_edt(
            outside.reshape(len(north), len(east)), sampling=spacing
        ).ravel()

    distance = distance_to(seeds)
    streets = roads[distance[faces[roads]].max(axis=1) < GRADE_SUPPORT_M]
    if not len(streets):
        return vertices
    nearby = distance_to(streets)[faces].min(axis=1) < GRADE_SUPPORT_M
    distance = distance_to(np.union1d(seeds[nearby[seeds]], streets))
    reach = 2 * GRADE_SUPPORT_M
    bank_width = 2 * reach
    # Follow connected pavement across the lattice. A separate road near
    # the outer edge must not expand the earthworks for the tram corridor.
    shape = (len(north) - 1, len(east) - 1)
    pavement = np.zeros(shape, dtype=bool)
    pavement.flat[roads // 2] = True
    seeds = np.zeros(shape, dtype=bool)
    seeds.flat[streets // 2] = True
    connected = binary_propagation(seeds, mask=pavement)
    approach = distance[quads[connected.ravel()]].max()
    runout = np.clip(approach + GRADE_SUPPORT_M, 2 * bank_width, 5 * bank_width)
    free = (distance < runout) & ((xy > xy.min(0)) & (xy < xy.max(0))).all(1)
    if water:
        free[faces[index.query(water, "intersects")[1]]] = False
    if not free.any():
        return vertices

    # Screened Poisson fit. Ease the slope penalty into the surrounding
    # terrain so the removed relief does not become a cliff at the kerb.
    weights = _gradient_weights(xy, faces)
    active = free[faces].any(axis=1)
    local = faces[active]
    gradient = _gradient_matrix(local, weights[active], len(z))[:, : len(z)]
    offset = distance[local]
    bank = np.clip((runout - offset.mean(axis=1)) / (runout - bank_width), 0, 1)
    street = (
        np.clip(1 - (offset.max(axis=1) - max(spacing)) / GRADE_SUPPORT_M, 0, 1) ** 2
    )
    strength = reach * np.hypot(bank, street * SHOULDER_GRADE / ROAD_CROSSFALL_LIMIT)
    rows = [gradient.multiply(strength.repeat(2)[:, None])]
    # Keep the runout from transferring the removed crossfall to adjacent lanes.
    for ids, direction, limit in (
        (roads, heading, ROAD_CROSSFALL_LIMIT),
        (hit, bearing, TRAM_CROSSLEVEL_M / RAIL_HEAD_SPACING_M),
    ):
        taper = np.maximum(0, 1 - distance[faces[ids]].mean(axis=1) / runout) ** 2
        side = direction[:, ::-1] * [1, -1]
        coefficients = np.einsum("ij,ijk->ik", side, weights[ids])
        scale = reach * SHOULDER_GRADE / limit
        rows.append(
            _gradient_matrix(
                faces[ids], (coefficients * (scale * taper[:, None]))[:, None], len(z)
            )[:, : len(z)]
        )
    weighted = vstack(rows, format="csc")
    edit = weighted[:, free]
    cost = eye(free.sum(), format="csc") + edit.T @ edit
    prior = z - z.mean()
    # For moderate shared slopes smooth the displacement, preserving the hillside.
    # Only severe relief needs smoothing of absolute elevations.
    objective = (
        edit.T @ (weighted @ prior) if nearby[severe].any() else np.zeros(free.sum())
    )

    # Couple adjacent track faces in absolute grade, including across tile seams.
    # Normalize the grade change over one lattice step like the bank slope.
    affected = np.unique(hit[active[hit]])
    band = faces[affected]
    scale = reach * SHOULDER_GRADE / (GRADE_CHANGE_PER_M * max(spacing))
    bends = surface_bends(
        xy, band, xy[band].mean(axis=1), weights[affected], weight=scale**2
    )
    adjustment = bends[:, free]
    cost += adjustment.T @ adjustment
    objective += adjustment.T @ (bends @ prior)

    def directional(ids, direction, along, across):
        keep = active[ids]
        idx = ids[keep]
        tangent = direction[keep]
        frames = np.stack((tangent, tangent[:, ::-1] * [1, -1]), axis=1)
        terms = np.einsum("fki,fij->fkj", frames, weights[idx])
        matrix = _gradient_matrix(faces[idx], terms, len(z))[:, : len(z)]
        bounds = np.empty((len(idx), 2))
        bounds[:, 0] = np.broadcast_to(along, ids.shape)[keep]
        bounds[:, 1] = across
        return matrix, bounds.ravel()

    track, track_limits = directional(
        hit, bearing, TRAM_GRADE_LIMIT, TRAM_CROSSLEVEL_M / RAIL_HEAD_SPACING_M
    )
    road, road_limits = directional(
        roads, heading, np.asarray(limits)[owner], ROAD_CROSSFALL_LIMIT
    )
    corridors = [track, road]
    targets = [track_limits, road_limits]
    walks = tuple(_walks(features))
    if walks:
        lines, widths, grades = zip(*walks, strict=True)
        paths, tangent, path = mesh.corridor(lines, widths)
        walk, walk_limits = directional(
            paths, tangent, np.asarray(grades)[path], CROSSING_CROSSFALL
        )
        corridors.append(walk)
        targets.append(walk_limits)
    bounds = np.concatenate(
        [*targets, np.maximum(abs(gradient @ prior), SHOULDER_GRADE)]
    )
    matrix = vstack((*corridors, gradient), format="csc")
    shift = _fit_profile(
        cost,
        objective,
        matrix[:, free],
        matrix @ prior,
        bounds,
        len(track_limits),
        sum(map(len, targets)),
        reach,
    )
    result = vertices.copy()
    result[free, 2] += shift if shift is not None else spsolve(cost, -objective)
    return result


def _fit_profile(
    cost, objective, gradients, prior, limits, rail_rows, corridor_rows, reach
):
    # Relative costs. Prefer rail continuity over holding the original bank.
    penalties = np.full(len(limits), reach / 0.14)
    penalties[:corridor_rows] = reach / 0.04
    penalties[:rail_rows] = reach / 0.001

    # Every corridor participates. Start the banks at steep edges, their
    # immediate neighbours and fixed water or tile boundaries. The fraction
    # only trades initial work against retries. All grade limits still apply.
    gradients.eliminate_zeros()
    bank = abs(gradients[corridor_rows:].tocsr())
    steep = abs(prior[corridor_rows:]) >= 0.2 * limits[corridor_rows:]
    adjacent = bank.T @ steep > 0
    selected = (bank @ adjacent > 0) | (np.diff(bank.indptr) == 1)
    if corridor_rows and not selected.all():
        keep = np.r_[np.ones(corridor_rows, dtype=bool), selected]
        shift = _solve_profile(
            cost, objective, gradients[keep], prior[keep], limits[keep], penalties[keep]
        )
        # An omitted penalty is nonnegative. If all omitted terms vanish
        # at the relaxed minimum, it also minimizes the full objective.
        if shift is not None:
            grade = gradients @ shift + prior
            if np.all(abs(grade[~keep]) <= limits[~keep]):
                return shift
    return _solve_profile(cost, objective, gradients, prior, limits, penalties)


def _solve_profile(cost, objective, gradients, prior, limits, penalties):
    # Penalize excess on both sides of each directional bound. An immovable
    # edge can force a miss, which must not cancel the rest of the corridor.
    count = len(limits)
    slack = eye(count, format="csc")
    constraints = sparse.bmat([[gradients, -slack], [-gradients, -slack]], format="csc")
    rhs = np.r_[limits - prior, limits + prior]
    quadratic = sparse.block_diag((cost, sparse.diags(penalties**2)), format="csc")
    settings = clarabel.DefaultSettings()
    settings.verbose = False
    settings.max_threads = 1
    settings.max_iter = GRADE_BUDGET.max_iterations
    settings.time_limit = GRADE_BUDGET.time_limit_s
    fit = clarabel.DefaultSolver(
        sparse.triu(quadratic, format="csc"),
        np.r_[objective, np.zeros(count)],
        constraints,
        rhs,
        [clarabel.NonnegativeConeT(2 * count)],
        settings,
    ).solve()
    if fit.status in (clarabel.SolverStatus.Solved, clarabel.SolverStatus.AlmostSolved):
        return np.asarray(fit.x[: len(objective)])
    return None
