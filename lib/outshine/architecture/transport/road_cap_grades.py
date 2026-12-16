"""Grade connected residual approaches while preserving their pavement contacts."""

import numpy as np
import shapely
from scipy.sparse import coo_matrix, vstack

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .grade_constraints import ROAD_CROSSFALL_LIMIT
from .heights import fit_surface_heights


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


def grade_approach(mesh, sections, contacts, grade):
    vertices, faces = mesh
    indices = np.concatenate([faces[part] for part in sections])
    points = np.asarray(vertices)[indices].reshape(-1, 3)
    xy, first, inverse = np.unique(
        points[:, :2], axis=0, return_index=True, return_inverse=True
    )
    triangles = inverse.reshape(-1, 3)
    panels = shapely.polygons(xy[triangles])
    triangles = triangles[shapely.area(panels) > CONTACT_TOLERANCE_M**2]
    if not len(triangles):
        return
    pinned = np.flatnonzero(
        shapely.dwithin(shapely.points(xy), contacts, CONTACT_TOLERANCE_M)
    )
    if not len(pinned):
        return
    xyz = points[first]
    limit = np.hypot(grade, ROAD_CROSSFALL_LIMIT)
    fit = fit_surface_heights(
        Mesh(xyz, triangles),
        np.broadcast_to(np.eye(2) / limit, (len(triangles), 2, 2)),
        fixed=dict(zip(pinned, xyz[pinned, 2], strict=True)),
        ceiling=_edge_contacts(xy, triangles),
        area_weighted=True,
    )
    if fit.mesh is not None:
        for vertex, height in zip(
            indices.ravel(), fit.mesh.vertices[inverse, 2], strict=True
        ):
            vertices[vertex][2] = float(height)
