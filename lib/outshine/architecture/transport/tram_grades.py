"""Fit transit and carriageways on the same tile surface."""

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import triangle_weights

from .grade_constraints import ROAD_CROSSFALL_LIMIT, axial_frames, corridor_faces
from .heights import (
    _face_gradients,
    _gradient_matrix,
    _gradient_weights,
    fit_height_adjustment,
)
from .rail_parameters import (
    TRAM_BED_WIDTH_M,
    TRAM_GRADE_LIMIT,
)
from .road_grade_contacts import (
    APPROACH_SLOPE_SAMPLE_M,
    GRADE_CHANGE_PER_M,
    sample_weights,
)
from .road_grades import (
    GRADE_BUDGET,
    GRADE_SUPPORT_M,
    SHOULDER_GRADE,
    GradeMesh,
    _patches,
)
from .tram_rails import RAIL_HEAD_SPACING_M, RAIL_HEAD_WIDTH_M, track_offsets
from .weighted_heights._solve import solve

TRAM_CROSSLEVEL_M = 0.075
GRADE_TOLERANCE = 1e-7


def _tram_faces(index, lines, *, triangles=None):
    heads = shapely.get_parts(track_offsets(lines, RAIL_HEAD_SPACING_M / 2))
    running_faces, bearing, _ = corridor_faces(index, heads, RAIL_HEAD_WIDTH_M, triangles=triangles)
    bed_faces, direction, _ = corridor_faces(index, lines, TRAM_BED_WIDTH_M, triangles=triangles)
    side = direction[:, [1, 0]] * [-1, 1]
    return np.concatenate((running_faces, bed_faces)), np.concatenate(
        (
            axial_frames(bearing, TRAM_GRADE_LIMIT),
            axial_frames(side, TRAM_CROSSLEVEL_M / RAIL_HEAD_SPACING_M),
        )
    )


def _road_faces(mesh, carriageways, gradients):
    if not carriageways:
        return np.empty(0, dtype=int), np.empty((0, 2, 2))
    lines, widths, limits = zip(*carriageways, strict=True)
    faces, direction, source = corridor_faces(mesh.index, lines, widths, triangles=mesh.triangles)
    side = direction[:, [1, 0]] * [-1, 1]
    grade = abs(np.einsum("fi,fi->f", direction, gradients[faces]))
    crossfall = abs(np.einsum("fi,fi->f", side, gradients[faces]))
    return np.tile(faces, 2), np.concatenate(
        (
            axial_frames(direction, np.maximum(grade, np.asarray(limits)[source])),
            axial_frames(side, np.maximum(crossfall, ROAD_CROSSFALL_LIMIT)),
        )
    )


def _track_gradients(faces, frames, coefficients, count):
    derivatives = np.einsum("fki,fij->fkj", frames[:, :1], coefficients)
    return _gradient_matrix(faces, derivatives, count)[:, :count]


def _fit_patch(
    vertices, mesh, patch, caps, roads, trams, smooth_length, cover_nodes
):
    tram_faces, frames, slopes = trams
    faces = mesh.faces
    rail = patch.contains(tram_faces)
    corridor = faces[tram_faces[rail]]
    if not len(corridor):
        return None
    rail_frames = frames[rail]
    before = slopes[rail]
    over_limit = before > 1 + GRADE_TOLERANCE
    if not over_limit.any():
        return None
    road_faces, road_frames = roads
    road = patch.contains(road_faces)
    selected = patch.rows
    nodes, local = np.unique(
        np.vstack((faces[selected], faces[road_faces[road]], corridor)),
        return_inverse=True,
    )
    local = local.reshape(-1, 3)
    limits = np.concatenate(
        (np.eye(2)[None] / caps[selected, None, None], road_frames[road], rail_frames)
    )
    if len(nodes) > GRADE_BUDGET.max_vertices or len(local) > GRADE_BUDGET.max_faces:
        return None
    fixed = patch.pinned(mesh.incidence, nodes, local)
    locked_corners = fixed[local[-len(corridor):]]
    pinned = locked_corners.all(axis=1)
    if not np.any(over_limit & ~pinned):
        return None
    locked = np.flatnonzero(fixed)
    fill_only = np.flatnonzero(cover_nodes[nodes] & ~fixed)
    xy, prior = vertices[nodes, :2], vertices[nodes, 2]
    coefficients = _gradient_weights(xy, local)
    rail_limits = limits[-len(corridor) :]
    rail_limits[pinned] /= np.maximum(1, before[pinned])[:, None, None]
    excess = np.zeros(len(local))
    rail_excess = excess[-len(corridor) :]
    mixed = locked_corners.any(axis=1) & ~pinned & over_limit
    adjustable = ~locked_corners.any(axis=1)
    attempts = [(None, None)]
    if mixed.any():
        attempts.append((mixed, None))
    if np.any(over_limit & adjustable):
        rail_excess[adjustable] = np.maximum(before[adjustable] - 1, 0)
        attempts.append((None, excess))
    penalty = None
    for relaxed, excess_limits in attempts:
        if penalty is None and (relaxed is not None or excess_limits is not None):
            # Keep minimizing both grades when fixed contacts force a relaxed fit.
            rows = slice(-len(corridor), None)
            penalty = RAIL_HEAD_SPACING_M * _track_gradients(
                local[rows], rail_frames, coefficients[rows], len(nodes)
            )
        if relaxed is not None:
            rail_limits[relaxed] /= before[relaxed, None, None]
        heights, _ = solve(
            local,
            prior,
            limits,
            coefficients,
            locked,
            prior[locked],
            np.ones(len(nodes)),
            GRADE_BUDGET,
            excess_limits=excess_limits,
            smoothing=(xy, smooth_length) if smooth_length else None,
            fill_only=fill_only,
            bending=penalty,
        )
        if heights is None or not np.isfinite(heights).all():
            continue
        heights[locked] = prior[locked]
        heights[fill_only] = np.maximum(heights[fill_only], prior[fill_only])
        slopes = _face_gradients(xy, local, heights)
        deviation = np.linalg.norm(np.einsum("fki,fi->fk", limits, slopes), axis=1)
        if np.all(
            deviation
            <= 1 + (0 if excess_limits is None else excess_limits) + GRADE_TOLERANCE
        ):
            return nodes, heights
    return None


def fit_tram_grades(
    vertices,
    quads,
    trams,
    carriageways,
    protected,
    *,
    tunnel_cover=(),
    focus=None,
    smooth_length=0.0,
    mesh=None,
):
    """Regrade shared pavement while retaining fixed terrain and structural contacts."""
    if not trams:
        return vertices
    xy = vertices[:, :2]
    mesh = mesh or GradeMesh(vertices, quads)
    faces, index = mesh.faces, mesh.index
    tram_faces, frames = _tram_faces(index, trams, triangles=mesh.triangles)
    cover_nodes = np.zeros(len(vertices), dtype=bool)
    if len(tunnel_cover):
        _, cover_faces = index.query(tunnel_cover, predicate="intersects")
        cover_nodes[faces[cover_faces].ravel()] = True
    result = vertices
    gradients = _face_gradients(xy, faces, vertices[:, 2])
    # The local patch edge can pin a grade that has room to run out farther away.
    for support_m in (GRADE_SUPPORT_M, 2 * GRADE_SUPPORT_M):
        prior = result
        slopes = np.linalg.norm(
            np.einsum("fki,fi->fk", frames, gradients[tram_faces]), axis=1
        )
        violations = np.zeros(len(quads), dtype=bool)
        violations[tram_faces[slopes > 1 + GRADE_TOLERANCE] // 2] = True
        if focus is not None:
            violations &= focus
        if not violations.any():
            break
        roads = _road_faces(mesh, carriageways, gradients)
        caps = np.maximum(np.linalg.norm(gradients, axis=1), SHOULDER_GRADE)
        for patch in _patches(
            prior, quads, violations, protected, support_m=support_m
        ):
            fit = _fit_patch(
                prior,
                mesh,
                patch,
                caps,
                roads,
                (tram_faces, frames, slopes),
                smooth_length,
                cover_nodes,
            )
            if fit is not None:
                if result is prior:
                    result = prior.copy()
                nodes, heights = fit
                result[nodes, 2] = heights
                if support_m == GRADE_SUPPORT_M:
                    patch.refresh(result, faces, gradients)
    return result


def _twist_cost(mesh, index, lines):
    """Penalize change in crosslevel between consecutive paired rail samples."""
    from scipy.sparse import csc_matrix

    half = RAIL_HEAD_SPACING_M / 2
    size = len(mesh.vertices)
    cost = csc_matrix((size, size))
    window = shapely.box(*shapely.total_bounds(index.geometries)).buffer(
        TRAM_BED_WIDTH_M
    )
    for line in shapely.get_parts(
        shapely.normalize(shapely.intersection(lines, window))
    ):
        if line.length < RAIL_HEAD_SPACING_M:
            continue
        station = np.arange(0, line.length, half)
        centre = shapely.get_coordinates(shapely.line_interpolate_point(line, station))
        along = np.gradient(centre, axis=0)
        lengths = np.linalg.norm(along, axis=1)
        if np.any(lengths < 1e-8):
            continue
        offset = along[:, ::-1] * [half, -half] / lengths[:, None]
        pair = np.stack((centre + offset, centre - offset), axis=1)
        points = shapely.points(pair)
        hit = index.nearest(points.ravel()).reshape(-1, 2)
        valid = shapely.intersects(index.geometries[hit], points).all(axis=1)
        if not np.any(valid[:-1] & valid[1:]):
            continue
        nodes = mesh.triangles[hit[valid].ravel()]
        weights = triangle_weights(mesh.vertices[nodes, :2], pair[valid].reshape(-1, 2))
        signed = weights.reshape(-1, 2, 3) * np.array([1, -1])[:, None]
        rows = np.repeat(np.arange(len(signed)), 6)
        level = csc_matrix(
            (signed.ravel(), (rows, nodes.ravel())), shape=(len(signed), size)
        )
        adjacent = np.diff(np.flatnonzero(valid)) == 1
        twist = (level[1:] - level[:-1])[adjacent] / half
        cost += twist.T @ twist
    # Match the longitudinal grade-change scale over the track gauge.
    return cost * (half * TRAM_BED_WIDTH_M / GRADE_CHANGE_PER_M**2)


def track_curvature(mesh, index, footprint, lines):
    """Sample grade change on both running heads without spanning gaps in the bank."""
    from scipy.sparse import csc_matrix, vstack

    rails = track_offsets(lines, RAIL_HEAD_SPACING_M / 2)
    parts = shapely.get_parts(shapely.intersection(rails, footprint))
    rows = []
    for line in dict.fromkeys(shapely.normalize(parts)):
        if line.length < 2 * APPROACH_SLOPE_SAMPLE_M:
            continue
        count = int(np.ceil(line.length / (APPROACH_SLOPE_SAMPLE_M / 2))) + 1
        stations = np.linspace(0, line.length, count)
        xy = shapely.get_coordinates(shapely.line_interpolate_point(line, stations))
        samples = sample_weights(mesh, index, xy)
        if samples is None:
            continue
        nodes, weights = samples
        heights = csc_matrix(
            (weights.ravel(), (np.repeat(np.arange(count), 3), nodes.ravel())),
            shape=(count, len(mesh.vertices)),
        )
        rows.append((heights[2:] - 2 * heights[1:-1] + heights[:-2]) / stations[1] ** 2)
    return vstack(rows, format="csc") if rows else None


def track_gradients(mesh, index, lines):
    """Return affected faces and normalized grade and crosslevel rows."""
    selected, frames = _tram_faces(index, lines)
    if not len(selected):
        return selected, None
    faces = mesh.triangles[selected]
    weights = _gradient_weights(mesh.vertices[:, :2], faces)
    return selected, _track_gradients(faces, frames, weights, len(mesh.vertices))


def fit_bench_tracks(mesh, grade, lines, footprint):
    """Keep road constraints and boundary heights while levelling embedded tracks."""
    from scipy.sparse import diags, vstack

    xy, z = mesh.vertices[:, :2], mesh.vertices[:, 2]
    panels = shapely.polygons(xy[mesh.triangles])
    index = shapely.STRtree(panels)
    selected, track = track_gradients(mesh, index, lines)
    if track is None:
        return mesh
    slopes = abs(track @ z)
    if not np.any(slopes > 1 + GRADE_TOLERANCE):
        return mesh
    # Each row measures grade relative to its design limit. Where terrain
    # contacts preclude that limit, never increase the existing excess.
    constraints = vstack((grade.gradients, track), format="csc")
    limits = np.r_[grade.limits, np.maximum(1, slopes)]
    weights = shapely.area(panels[selected]) * RAIL_HEAD_SPACING_M**2
    penalty = track.T @ diags(weights) @ track
    penalty += _twist_cost(mesh, index, lines)
    bends = track_curvature(mesh, index, footprint, lines)
    if bends is not None:
        constraints = vstack((constraints, bends), format="csc")
        limits = np.r_[limits, np.maximum(GRADE_CHANGE_PER_M, abs(bends @ z))]
        area_per_head = TRAM_BED_WIDTH_M * APPROACH_SLOPE_SAMPLE_M / 4
        penalty += (bends.T @ bends) * (area_per_head / GRADE_CHANGE_PER_M**2)
    free = np.setdiff1d(np.arange(len(z)), grade.pins)
    fitted = fit_height_adjustment(
        z,
        vstack((constraints, -constraints), format="csc"),
        np.tile(limits, 2),
        diags(grade.weights, format="csc") + penalty,
        free,
        (penalty @ z)[free],
        GRADE_BUDGET,
    )
    return mesh if fitted is None else Mesh(np.c_[xy, fitted], mesh.triangles)
