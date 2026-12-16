"""Check source ownership, support planes and coverage without adjusting a candidate."""

import numpy as np
import shapely

from .hip_plan import HipFacet


def face_boundaries(nodes, faces, boundaries):
    owners = []
    for face in faces:
        if len(face) < 3 or any(type(index) is not int or not 0 <= index < len(nodes) for index in face):
            raise ValueError('Skeleton facet has invalid node indices')
        matches = [boundaries[key] for a, b in zip(face, face[1:]+face[:1])
                   if (key := frozenset((tuple(nodes[a]), tuple(nodes[b])))) in boundaries]
        if len(matches) != 1:
            raise ValueError('Skeleton facet has no unique original boundary edge')
        owners.append(matches[0])
    if len(owners) != len(boundaries) or len({owner[0] for owner in owners}) != len(boundaries):
        raise ValueError('Skeleton facets do not represent every source edge exactly once')
    return owners


def validate(local, nodes, distances, faces, owners):
    if (
        not len(nodes)
        or not np.isfinite(nodes).all()
        or not np.isfinite(distances).all()
        or distances.max() <= 1e-10
    ):
        raise ValueError("Skeleton has no finite positive rise")
    facets, edges = [], {}
    for face, (boundary, gradient, intercept) in zip(faces, owners, strict=True):
        polygon = shapely.Polygon(nodes[list(face)])
        if not polygon.is_valid or polygon.area <= 1e-10:
            raise ValueError('Skeleton produced an invalid facet')
        if np.max(abs(nodes[list(face)]@gradient+intercept-distances[list(face)])) > 1e-7:
            raise ValueError('Skeleton nodes do not lie on their source-edge height planes')
        facets.append(HipFacet(face, boundary, tuple(gradient), intercept, polygon))
        for a, b in zip(face, face[1:]+face[:1]):
            edges.setdefault(tuple(sorted((a, b))), []).append(boundary)
    if any(len(group) not in (1, 2) for group in edges.values()):
        raise ValueError('Skeleton facets have a nonmanifold ridge')
    for (a, b), group in edges.items():
        if len(group) == 1 and (distances[a] != 0 or distances[b] != 0):
            raise ValueError('Skeleton ridge has an open boundary')
    union = shapely.union_all([facet.polygon for facet in facets]); tolerance = max(1e-7, local.area*1e-10)
    if union.symmetric_difference(local).area > tolerance or sum(f.polygon.area for f in facets)-union.area > tolerance:
        raise ValueError('Skeleton facets leave gaps, overlap or fill a courtyard')
    return tuple(facets)
