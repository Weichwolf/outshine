"""Continue mapped open water through sea-level horizon terrain."""

import numpy as np
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from outshine.terrain.horizon import HORIZON_STATIONS, ring_faces
from outshine.water.frame import inverse_frame
from outshine.water.geodetic import local_points

SEA_LEVEL_TOLERANCE_M = 0.015625
OUTER_REACH_M = 250_000
OUTER_RINGS = 21


def connected_ocean_faces(vertices, faces, elevations, mapped_ocean, covered):
    # Mapterhorn's flat marine surface can continue a mapped ocean. The same
    # height in a disconnected basin or on vector-covered dry land cannot.
    eligible = np.flatnonzero(
        np.all(np.abs(elevations[faces]) <= SEA_LEVEL_TOLERANCE_M, axis=1)
    )
    centres = vertices[faces[eligible], :2].mean(axis=1)
    shapely.prepare(mapped_ocean)
    seed = shapely.intersects_xy(mapped_ocean, *centres.T)
    result = np.zeros(len(faces), dtype=bool)
    if not seed.any():
        return result
    shapely.prepare(covered)
    allowed = seed | ~shapely.intersects_xy(covered, *centres.T)
    eligible, seed = eligible[allowed], seed[allowed]
    panels = faces[eligible]
    edges = np.sort(panels[:, ((0, 1), (1, 2), (2, 0))], axis=-1).reshape(-1, 2)
    order = np.argsort(edges[:, 0] * len(vertices) + edges[:, 1])
    linked = (edges[order[1:]] == edges[order[:-1]]).all(axis=1)
    left, right = order[:-1][linked] // 3, order[1:][linked] // 3
    graph = coo_matrix((np.ones(len(left)), (left, right)), shape=(len(panels),) * 2)
    _, labels = connected_components(graph, directed=False)
    result[eligible] = np.isin(labels, np.unique(labels[seed]))
    return result


def ocean_extension(source, boundary, wet_segments, level):
    """Extend only the sea sectors of the outer terrain ring."""
    origins = boundary[:, :2]
    scale = np.linspace(1, OUTER_REACH_M / np.max(np.abs(origins)), OUTER_RINGS)[1:]
    xy = (scale[:, None, None] * origins).reshape(-1, 2)
    anchor = source.lon, source.lat
    lonlat, _, _ = inverse_frame(anchor, np.c_[xy, np.zeros(len(xy))])
    outer = local_points(anchor, lonlat, level + source.datum)
    outer[:, 2] -= source.datum
    count = len(boundary)
    mask = np.tile(np.repeat(wet_segments, 2), OUTER_RINGS - 1)
    faces = ring_faces(OUTER_RINGS, count)[mask]
    return np.vstack((boundary, outer)), faces


def ocean_horizon(source, vertices, faces, elevations, water_plan, covered):
    bodies = tuple(
        body
        for body in water_plan
        if body.water_class == "ocean" and body.profile is None
    )
    if not bodies:
        return faces, None, None
    mapped = shapely.union_all([body.footprint for body in bodies])
    selected = connected_ocean_faces(vertices, faces, elevations, mapped, covered)
    if not selected.any():
        return faces, None, None
    level = max(bodies, key=lambda body: body.footprint.area).level
    water = vertices.copy()
    water[:, 2] += level + source.datum - elevations
    segments = selected[-2 * HORIZON_STATIONS :].reshape(-1, 2).all(axis=1)
    extension = (
        ocean_extension(source, water[-HORIZON_STATIONS:], segments, level)
        if segments.any()
        else None
    )
    return faces[~selected], (water, faces[selected]), extension
