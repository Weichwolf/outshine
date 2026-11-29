"""Coupled ballasted track grades above covered infrastructure."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations

import numpy as np
import shapely
from scipy import sparse
from scipy.optimize import linprog

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler
from outshine.transport.bridge_junctions import patch_mesh
from outshine.transport.elevated_rail import BALLAST_DEPTH
from outshine.transport.heights import _gradient_weights
from outshine.transport.passage_pavement import triangle_weights
from outshine.transport.rail_approaches import MAXIMUM_GRADE_CHANGE, MAXIMUM_RAIL_GRADE
from outshine.transport.rail_hardware import RAIL_TOP_ABOVE_BED, RailRecipe
from outshine.transport.road_tunnels import LINING_DEPTH
from outshine.transport.tram_grades import _corridor_faces
from outshine.transport.viaducts import LOWER_CLEARANCE

SPACING_M = 1.8
MAXIMUM_BED_ADJUSTMENT_M = 1.0


@dataclass(frozen=True, slots=True)
class _CourseEnd:
    tangent: np.ndarray
    spacing: float
    grade: sparse.csr_matrix
    height: sparse.csr_matrix
    target: float


def _fit_course_ends(ends, constrain):
    for coincident in ends.values():
        joined = set()
        for (i, a), (j, b) in combinations(enumerate(coincident), 2):
            if a.tangent @ b.tangent >= -0.95:
                continue
            rate = MAXIMUM_GRADE_CHANGE * (a.spacing + b.spacing) / 2
            constrain(a.grade + b.grade, rate)
            constrain(-a.grade - b.grade, rate)
            joined.update((i, j))
        for i, end in enumerate(coincident):
            if i not in joined:
                constrain(end.height, end.target + 0.06)
                constrain(-end.height, -end.target + 0.06)


def tunnel_roof_contacts(tunnel, tree):
    first, last = tunnel.covered
    width = tunnel.points.shape[1]
    panels = tunnel.faces.min(axis=1) // width
    roof = tunnel.points.reshape(-1, 3)[
        tunnel.faces[(first <= panels) & (panels < last)]
    ]
    projected = shapely.polygons(roof[:, :, :2])
    roof_id, face = tree.query(projected, "intersects")
    overlap = shapely.intersection(projected[roof_id], tree.geometries[face])
    xy, owner = shapely.get_coordinates(overlap, return_index=True)
    planes = roof[roof_id[owner]]
    ceiling = np.sum(triangle_weights(planes[:, :, :2], xy) * planes[:, :, 2], axis=1)
    floor = ceiling + tunnel.clearance + LINING_DEPTH + BALLAST_DEPTH
    face = face[owner]
    return face, xy, floor


def overpass_ballast_limits(overpasses, triangles):
    clearance = LOWER_CLEARANCE["rail"] + RAIL_TOP_ABOVE_BED
    for deck in overpasses:
        face = triangles.query(deck.footprint, "intersects")
        overlap = shapely.intersection(triangles.geometries[face], deck.footprint)
        xy, owner = shapely.get_coordinates(overlap, return_index=True)
        yield face[owner], xy, deck.soffit(xy) - clearance


def fit_shared_ballast(
    outline, courses, terrain, tunnels, *, overpasses=(), approach_adjustment_m=0.0
):
    minimum, maximum = np.asarray(outline.bounds).reshape(2, 2)
    if (
        len(courses) > 64
        or np.prod(np.ceil((maximum - minimum) / SPACING_M) + 2) > 40000
    ):
        raise ValueError("rail bed window exceeds the formation fit budget")
    mesh = patch_mesh(
        outline, lambda xy: terrain(xy) + BALLAST_DEPTH, np.zeros(2), SPACING_M
    )
    xy, prior, faces = mesh.vertices[:, :2], mesh.vertices[:, 2], mesh.triangles
    surface = xy[faces]
    tree = shapely.STRtree(shapely.polygons(surface))
    size = len(xy)
    identity = sparse.eye(size, format="csr")
    matrices = [
        sparse.hstack((identity, -identity)),
        sparse.hstack((-identity, -identity)),
    ]
    limits = [prior, -prior]

    def face_rows(index, weights):
        batch = np.arange(len(index)).repeat(3)
        return sparse.csr_matrix(
            (weights.ravel(), (batch, faces[index].ravel())), shape=(len(index), size)
        )

    def constrain(rows, maximum):
        matrices.append(sparse.hstack((rows, sparse.csr_matrix(rows.shape))))
        limits.append(np.broadcast_to(maximum, (rows.shape[0],)))

    face, heading, _ = _corridor_faces(tree, courses, RailRecipe().sleeper_length_m)
    gradients = _gradient_weights(xy, faces)
    for axis in (heading, heading[:, [1, 0]] * [-1, 1]):
        rows = face_rows(face, np.einsum("fi,fij->fj", axis, gradients[face]))
        constrain(rows, MAXIMUM_RAIL_GRADE)
        constrain(-rows, MAXIMUM_RAIL_GRADE)
    for face, points, ceiling in overpass_ballast_limits(overpasses, tree):
        constrain(face_rows(face, triangle_weights(surface[face], points)), ceiling)

    roof_rows, roof_floor = [], []
    for tunnel in tunnels:
        face, contact, floor = tunnel_roof_contacts(tunnel, tree)
        if len(floor):
            roof_rows.append(face_rows(face, triangle_weights(surface[face], contact)))
            roof_floor.append(floor)
    if tunnels and not roof_rows:
        raise ValueError("no shared formation face overlaps the covered section")
    roof = sparse.vstack(roof_rows, format="csr") if roof_rows else None
    floor = np.concatenate(roof_floor) if roof_rows else None
    if roof is not None:
        constrain(-roof, -floor)

    tracks = []
    ends = defaultdict(list)
    sampler = SurfaceSampler(mesh, xy_tolerance_m=3e-6, height_tolerance_m=4e-6)
    for line in courses:
        count = int(np.ceil(line.length / SPACING_M))
        station = np.linspace(0, line.length, count + 1)
        points = shapely.get_coordinates(shapely.line_interpolate_point(line, station))
        sampled = sampler.sample(points)
        face = sampled.face_indices
        if np.any(face < 0):
            exact = SurfaceSampler(mesh, xy_tolerance_m=0.0)
            face = face.copy()
            missing = face < 0
            face[missing] = exact.sample(points[missing]).face_indices
        if np.any(face < 0):
            raise ValueError("mapped rail stations lack a complete formation surface")
        z = face_rows(face, triangle_weights(surface[face], points))
        step = line.length / count
        pitch = (z[1:] - z[:-1]) / step
        rate = (pitch[1:] - pitch[:-1]) / step
        constrain(rate, MAXIMUM_GRADE_CHANGE)
        constrain(-rate, MAXIMUM_GRADE_CHANGE)
        target = terrain(points[[0, -1]]) + BALLAST_DEPTH
        for i, sign, height in zip((0, -1), (1, -1), target, strict=True):
            tangent = points[i + sign] - points[i]
            length = np.linalg.norm(tangent)
            ends[tuple(points[i])].append(
                _CourseEnd(tangent / length, step, pitch[i] * sign, z[i], height)
            )
        tracks.append(pitch)

    _fit_course_ends(ends, constrain)
    matrix = sparse.vstack(matrices, format="csr")
    bounds = np.concatenate(limits)
    earthwork = MAXIMUM_BED_ADJUSTMENT_M + approach_adjustment_m
    fit = linprog(
        np.r_[np.zeros(size), np.ones(size)],
        A_ub=matrix,
        b_ub=bounds,
        bounds=[(z - earthwork, z + earthwork) for z in prior] + [(0, None)] * size,
        method="highs",
        options={"time_limit": 14},
    )
    if not fit.success:
        raise ValueError(fit.message)
    error = float(np.max(matrix @ fit.x - bounds))
    if error > 1e-7:
        raise ValueError(f"shared formation violates a fit constraint by {error}")
    fitted = fit.x[:size]
    delta = fitted - prior
    report = {
        "courses": len(tracks),
        "vertices": size,
        "fit_constraints": len(bounds),
        "largest_fit_residual": error,
        "cover_above_required_m": float(np.min(roof @ fitted - floor))
        if roof is not None
        else None,
        "height_change_m": [float(delta.min()), float(delta.max())],
        "maximum_sampled_track_grades": [
            float(np.max(np.abs(pitch @ fitted))) for pitch in tracks
        ],
    }
    return Mesh(np.c_[xy, fitted], faces), report
