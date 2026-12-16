"""Grade connected residual approaches while preserving their pavement contacts."""

import numpy as np
import shapely
from scipy.sparse import coo_matrix, vstack

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .grade_constraints import ROAD_CROSSFALL_LIMIT
from .heights import _gradient_matrix, _gradient_weights, fit_surface_heights


def _edge_contacts(xy, faces):
    """Constrain nonconforming tee vertices to the neighbouring edge profile."""
    pairs = faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    edges = np.unique(np.sort(pairs, axis=1), axis=0)
    index = shapely.STRtree(shapely.linestrings(xy[edges]))
    node, edge = index.query(
        shapely.points(xy), "dwithin", distance=CONTACT_TOLERANCE_M
    )
    inside = (node[:, None] != edges[edge]).all(axis=1)
    if not inside.any():
        return None
    node = node[inside]
    a, b = edges[edge[inside]].T
    direction = xy[b] - xy[a]
    fraction = np.sum((xy[node] - xy[a]) * direction, axis=1) / np.sum(
        direction**2, axis=1
    )
    weights = np.c_[1 - fraction, fraction, -np.ones(len(node))]
    tie = coo_matrix(
        (weights.ravel(), (np.arange(len(node)).repeat(3), np.c_[a, b, node].ravel())),
        shape=(len(node), len(xy)),
    )
    return vstack((tie, -tie)), np.zeros(2 * len(node))


def _directions(lines, centres):
    """Use the nearest mapped segment of the owning way, even at a bend."""
    points, owner = shapely.get_coordinates(lines, return_index=True)
    start = np.flatnonzero(owner[1:] == owner[:-1])
    segments = points[start[:, None] + [0, 1]]
    delta = segments[:, 1] - segments[:, 0]
    lengths = np.linalg.norm(delta, axis=1)
    valid = lengths > CONTACT_TOLERANCE_M
    if not valid.any():
        return None
    index = shapely.STRtree(shapely.linestrings(segments[valid]))
    nearest = index.nearest(shapely.points(centres))
    return delta[valid][nearest] / lengths[valid][nearest, None]


def _directional_limits(xy, triangles, heading, grades, ties):
    along = heading
    across = heading[:, ::-1] * [1, -1]
    directions = np.stack((along, across), axis=1)
    limits = np.column_stack((grades, np.full(len(grades), ROAD_CROSSFALL_LIMIT)))
    coefficients = (directions @ _gradient_weights(xy, triangles)) / limits[:, :, None]
    rows = _gradient_matrix(triangles, coefficients, len(xy))[:, : len(xy)]
    matrix = vstack((rows, -rows), format="csr")
    bounds = np.tile(
        (np.hypot(grades, ROAD_CROSSFALL_LIMIT)[:, None] / limits).ravel(), 2
    )
    if ties is not None:
        matrix = vstack((matrix, ties[0]), format="csr")
        bounds = np.r_[bounds, ties[1]]
    return matrix, bounds


def grade_approach(mesh, sections, contacts, profiles, *, span=False):
    vertices, faces = mesh
    indices = np.concatenate([faces[part] for part in sections])
    vertices_array = np.asarray(vertices)
    points = vertices_array[indices].reshape(-1, 3)
    xy, first, inverse = np.unique(
        points[:, :2], axis=0, return_index=True, return_inverse=True
    )
    triangles = inverse.reshape(-1, 3)
    headings = []
    grades = []
    for section, (grade, lines) in zip(sections, profiles, strict=True):
        centres = vertices_array[np.asarray(faces[section]), :2].mean(axis=1)
        direction = _directions(lines, centres)
        if direction is None:
            return
        headings.append(direction)
        grades.extend([grade] * len(direction))
    pinned = np.flatnonzero(
        shapely.dwithin(shapely.points(xy), contacts, CONTACT_TOLERANCE_M)
    )
    if not len(pinned):
        return
    xyz = points[first]
    if span:
        # A deck continues its approaches over the depression below it.
        anchors = xyz[pinned]
        centre = anchors.mean(axis=0)
        slopes, _, rank, _ = np.linalg.lstsq(
            anchors[:, :2] - centre[:2], anchors[:, 2] - centre[2], rcond=None
        )
        if rank == 2 and np.linalg.norm(slopes) <= max(grades):
            xyz[:, 2] = centre[2] + (xy - centre[:2]) @ slopes
            xyz[pinned, 2] = anchors[:, 2]
    grades = np.asarray(grades)
    ties = _edge_contacts(xy, triangles)
    rows, bounds = _directional_limits(
        xy, triangles, np.concatenate(headings), grades, ties
    )
    limit = np.hypot(grades, ROAD_CROSSFALL_LIMIT)
    surface = Mesh(xyz, triangles)
    fixed = dict(zip(pinned, xyz[pinned, 2], strict=True))
    frames = np.eye(2)[None] / limit[:, None, None]
    fit = fit_surface_heights(
        surface,
        frames,
        fixed=fixed,
        ceiling=(rows, np.minimum(bounds, 1.0)),
        area_weighted=True,
    )
    if fit.mesh is None:
        # Inherited contact slopes can exceed the class target. Keep the
        # resultant bound and minimize excess only in the affected directions.
        fit = fit_surface_heights(
            surface,
            frames,
            fixed=fixed,
            ceiling=(rows, bounds),
            preferred_ceiling=(1.0, np.ones(len(bounds))),
            area_weighted=True,
        )
    if fit.mesh is not None:
        for vertex, height in zip(
            indices.ravel(), fit.mesh.vertices[inverse, 2], strict=True
        ):
            vertices[vertex][2] = float(height)
