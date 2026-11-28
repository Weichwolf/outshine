"""Fit a single rail running surface to the sides of a crossed roadway."""

from functools import partial

import numpy as np
import shapely
from scipy import sparse
from scipy.optimize import linprog

from outshine.contracts import Mesh
from outshine.terrain.lattice import terrain_height

from .bridge_junctions import patch_mesh
from .elevated_rail import BALLAST_DEPTH
from .heights import _gradient_weights
from .passage_pavement import triangle_weights
from .rail_approaches import MAXIMUM_GRADE_CHANGE, MAXIMUM_RAIL_GRADE
from .rail_hardware import RailRecipe
from .rail_hardware._geometry import SECTION
from .tram_grades import _corridor_faces
from .tram_rails import RAIL_HEAD_WIDTH_M

RAIL_RISE_M = RailRecipe().sleeper_height_m + SECTION[6, 1]
TRACK_LIFT_M = BALLAST_DEPTH + RAIL_RISE_M
GRID_STEP_M = 1.15
RAIL_CROSSFALL = 0.05
ROAD_GRADE = 0.085


def _prior(height, pavement, xy):
    distance = shapely.distance(shapely.points(xy), pavement)
    transition = np.clip(distance / 17.0, 0, 1)
    return height(xy) + TRACK_LIFT_M * transition**2 * (3 - 2 * transition)


def _crossing_mesh(line, outline, pavement, vertices, terrain, half_width):
    height = partial(terrain_height, vertices)
    xy = np.asarray(line.coords)
    ends = shapely.buffer(shapely.points(xy[[0, -1]]), half_width + 1e-7)
    caps = outline.boundary.intersection(shapely.union_all(ends))
    tie = pavement.intersection(outline.boundary)
    parent = terrain.query(tie.buffer(0.35), "intersects")
    native_edges = shapely.union_all(shapely.boundary(terrain.geometries[parent]))
    breaks = native_edges.intersection(tie.buffer(0.35))
    mesh = patch_mesh(
        outline,
        partial(_prior, height, pavement),
        np.zeros(2),
        GRID_STEP_M,
        breaks=(breaks, pavement.boundary),
    )
    points = shapely.points(mesh.vertices[:, :2])
    pinned = shapely.dwithin(points, tie, 2e-6)
    end = shapely.dwithin(points, caps, 2e-6)
    if not pinned.any() or not end.any():
        return None
    targets = mesh.vertices[:, 2].copy()
    targets[pinned] = height(mesh.vertices[pinned, :2])
    return mesh, targets, pinned | end


def _grade_rows(mesh, line, pavement, road_direction):
    xy, faces = mesh.vertices[:, :2], mesh.triangles
    tree = shapely.STRtree(shapely.polygons(xy[faces]))
    gradients = _gradient_weights(xy, faces)
    rail_width = RailRecipe().gauge_m + 2 * RAIL_HEAD_WIDTH_M
    rail, along, _ = _corridor_faces(tree, (line,), rail_width)
    road = tree.query(pavement, "intersects")
    driving = np.broadcast_to(road_direction, (len(road), 2))
    directions = np.vstack(
        (along, along[:, ::-1] * [-1, 1], driving, driving[:, ::-1] * [-1, 1])
    )
    selected = np.r_[rail, rail, road, road]
    cap = np.repeat(
        [MAXIMUM_RAIL_GRADE, RAIL_CROSSFALL, ROAD_GRADE, ROAD_GRADE],
        [len(rail), len(rail), len(road), len(road)],
    )
    weights = np.einsum("fi,fij->fj", directions, gradients[selected])
    table = sparse.csr_matrix(
        (
            weights.ravel(),
            (np.arange(len(selected)).repeat(3), faces[selected].ravel()),
        ),
        shape=(len(selected), len(xy)),
    )
    radius = (RailRecipe().gauge_m + RAIL_HEAD_WIDTH_M) / 2
    curvature = []
    for head in shapely.offset_curve(line, [-radius, radius], join_style="round"):
        if head.geom_type != "LineString" or head.length <= 1:
            return None
        samples = np.linspace(
            0.02, head.length - 0.02, int(np.ceil(head.length / 1.8)) + 1
        )
        xy_samples = shapely.get_coordinates(
            shapely.line_interpolate_point(head, samples)
        )
        point, triangle = tree.query(shapely.points(xy_samples), "intersects")
        found, first = np.unique(point, return_index=True)
        if len(found) != len(samples):
            return None
        corners = faces[triangle[first]]
        weights = triangle_weights(xy[corners], xy_samples)
        heights = sparse.csr_matrix(
            (weights.ravel(), (found.repeat(3), corners.ravel())),
            shape=(len(samples), len(xy)),
        )
        step = samples[1] - samples[0]
        curvature.append((heights[:-2] - 2 * heights[1:-1] + heights[2:]) / step**2)
    return sparse.vstack((table, *curvature), format="csr"), np.r_[
        cap, np.full(sum(block.shape[0] for block in curvature), MAXIMUM_GRADE_CHANGE)
    ]


def fit_crossing_surface(
    line, outline, pavement, road_direction, vertices, terrain, half_width
):
    span = np.ptp(np.reshape(outline.bounds, (2, 2)), axis=0)
    if np.prod(np.ceil(span / GRID_STEP_M) + 2) > 65536:
        return None
    prepared = _crossing_mesh(line, outline, pavement, vertices, terrain, half_width)
    if prepared is None:
        return None
    mesh, target, pinned = prepared
    prior = mesh.vertices[:, 2]
    count = len(prior)
    constraints = _grade_rows(mesh, line, pavement, road_direction)
    if constraints is None:
        return None
    grades, caps = constraints
    identity = sparse.eye(count, format="csr")
    blank = sparse.csr_matrix(grades.shape)
    matrix = sparse.bmat(
        [
            [identity, -identity],
            [-identity, -identity],
            [grades, blank],
            [-grades, blank],
        ],
        format="csr",
    )
    rhs = np.r_[prior, -prior, caps, caps]
    bounds = [
        (z, z) if fixed else (z - 0.65, z + 0.65)
        for z, fixed in zip(target, pinned, strict=True)
    ]
    result = linprog(
        np.r_[np.zeros(count), np.ones(count)],
        A_ub=matrix,
        b_ub=rhs,
        bounds=[*bounds, *([(0, None)] * count)],
        method="highs",
        options={"time_limit": 7},
    )
    if not result.success or np.max(matrix @ result.x - rhs) > 1e-7:
        return None
    return Mesh(np.c_[mesh.vertices[:, :2], result.x[:count]], mesh.triangles)
