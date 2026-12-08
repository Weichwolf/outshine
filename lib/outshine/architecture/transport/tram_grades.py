"""Fit transit and carriageways on the same tile surface."""

import numpy as np
import shapely

from outshine.terrain.ground_surface import terrain_triangles

from .heights import _face_gradients, _gradient_weights
from .road_grades import GRADE_BUDGET, GRADE_SUPPORT_M, SHOULDER_GRADE, _patches
from .tram_rails import RAIL_HEAD_SPACING_M, RAIL_HEAD_WIDTH_M, track_offsets
from .tram_routes import TRAM_BED_WIDTH_M, TRAM_GRADE_LIMIT
from .weighted_heights._solve import solve

TRAM_CROSSLEVEL_M = 0.075
SHARED_ROAD_CROSSFALL_LIMIT = 0.08
GRADE_TOLERANCE = 1e-7


def _corridor_faces(index, lines, widths):
    points, owners = shapely.get_coordinates(lines, return_index=True)
    start = np.flatnonzero(owners[:-1] == owners[1:])
    segments = points[start[:, None] + [0, 1]]
    directions = segments[:, 1] - segments[:, 0]
    length = np.linalg.norm(directions, axis=1)
    valid = length > 0
    directions = directions[valid] / length[valid, None]
    owners = owners[start[valid]]
    bed = shapely.buffer(
        shapely.linestrings(segments[valid]),
        np.broadcast_to(widths, (len(lines),))[owners] / 2,
        quad_segs=2,
    )
    route, face = index.query(bed, predicate="intersects")
    order = np.lexsort((route, face))
    return face[order], directions[route[order]], owners[route[order]]


def _axial_frames(direction, limit):
    frames = np.zeros((len(direction), 2, 2))
    frames[:, 0] = direction / np.broadcast_to(limit, (len(direction),))[:, None]
    return frames


def _tram_faces(index, lines):
    heads = shapely.get_parts(track_offsets(lines, RAIL_HEAD_SPACING_M / 2))
    running_faces, bearing, _ = _corridor_faces(index, heads, RAIL_HEAD_WIDTH_M)
    bed_faces, direction, _ = _corridor_faces(index, lines, TRAM_BED_WIDTH_M)
    side = direction[:, [1, 0]] * [-1, 1]
    return np.concatenate((running_faces, bed_faces)), np.concatenate(
        (
            _axial_frames(bearing, TRAM_GRADE_LIMIT),
            _axial_frames(side, TRAM_CROSSLEVEL_M / RAIL_HEAD_SPACING_M),
        )
    )


def _road_faces(index, carriageways, gradients):
    if not carriageways:
        return np.empty(0, dtype=int), np.empty((0, 2, 2))
    lines, widths, limits = zip(*carriageways, strict=True)
    faces, direction, source = _corridor_faces(index, lines, widths)
    side = direction[:, [1, 0]] * [-1, 1]
    grade = abs(np.einsum("fi,fi->f", direction, gradients[faces]))
    crossfall = abs(np.einsum("fi,fi->f", side, gradients[faces]))
    return np.tile(faces, 2), np.concatenate(
        (
            _axial_frames(direction, np.maximum(grade, np.asarray(limits)[source])),
            _axial_frames(side, np.maximum(crossfall, SHARED_ROAD_CROSSFALL_LIMIT)),
        )
    )


def _fit_patch(
    vertices, faces, selected, fixed, caps, roads, trams, smooth_length, cover_nodes
):
    tram_faces, frames = trams
    rail = selected[tram_faces]
    corridor = faces[tram_faces[rail]]
    if not len(corridor):
        return None
    rail_frames = frames[rail]
    locked_corners = fixed[corridor]
    pinned = locked_corners.all(axis=1)
    gradients = _face_gradients(vertices[:, :2], corridor, vertices[:, 2])
    before = np.linalg.norm(np.einsum("fki,fi->fk", rail_frames, gradients), axis=1)
    over_limit = before > 1 + GRADE_TOLERANCE
    if not np.any(over_limit & ~pinned):
        return None
    road_faces, road_frames = roads
    road = selected[road_faces]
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
    locked = np.flatnonzero(fixed[nodes])
    fill_only = np.flatnonzero(cover_nodes[nodes] & ~fixed[nodes])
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
    for relaxed, excess_limits in attempts:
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
):
    """Regrade shared pavement while retaining fixed terrain and structural contacts."""
    if not trams:
        return vertices
    xy = vertices[:, :2]
    faces = terrain_triangles(quads)
    index = shapely.STRtree(shapely.polygons(xy[faces]))
    tram_faces, frames = _tram_faces(index, trams)
    border = ((xy == xy.min(axis=0)) | (xy == xy.max(axis=0))).any(axis=1)
    cover_nodes = np.zeros(len(vertices), dtype=bool)
    if len(tunnel_cover):
        _, cover_faces = index.query(tunnel_cover, predicate="intersects")
        cover_nodes[faces[cover_faces].ravel()] = True
    result = vertices
    # The local patch edge can pin a grade that has room to run out farther away.
    for support_m in (GRADE_SUPPORT_M, 2 * GRADE_SUPPORT_M):
        prior = result
        gradients = _face_gradients(xy, faces, prior[:, 2])
        slopes = np.linalg.norm(
            np.einsum("fki,fi->fk", frames, gradients[tram_faces]), axis=1
        )
        violations = np.zeros(len(quads), dtype=bool)
        violations[tram_faces[slopes > 1 + GRADE_TOLERANCE] // 2] = True
        if focus is not None:
            violations &= focus
        if not violations.any():
            break
        roads = _road_faces(index, carriageways, gradients)
        caps = np.maximum(np.linalg.norm(gradients, axis=1), SHOULDER_GRADE)
        for selected in _patches(
            prior, quads, violations, protected, support_m=support_m
        ):
            fixed = border.copy()
            fixed[faces[~selected].ravel()] = True
            fit = _fit_patch(
                prior,
                faces,
                selected,
                fixed,
                caps,
                roads,
                (tram_faces, frames),
                smooth_length,
                cover_nodes,
            )
            if fit is not None:
                if result is prior:
                    result = prior.copy()
                nodes, heights = fit
                result[nodes, 2] = heights
    return result
