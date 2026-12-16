"""Closed-form wavefront candidate for rectangular footprints."""

import numpy as np
import shapely


def rectangular(rings):
    if len(rings) != 1 or len(rings[0]) != 4:
        return False
    edges = np.roll(rings[0], -1, axis=0)-rings[0]
    lengths = np.linalg.norm(edges, axis=1)
    unit = edges/lengths[:, None]
    return bool(np.all(abs(np.einsum('ij,ij->i', unit, np.roll(unit, -1, axis=0))) <= 1e-12)
                and np.allclose(edges[:2], -edges[2:], atol=1e-10, rtol=1e-12))


def rectangle_data(rings):
    if not rectangular(rings):
        raise ValueError('Analytic hip construction requires a four-edge rectangle')
    points = rings[0]; a, b = points[1]-points[0], points[3]-points[0]
    width, depth = np.linalg.norm(a), np.linalg.norm(b)
    u, v = a/width, b/depth; radius = min(width, depth)/2.
    peaks = ([points[0]+u*radius+v*radius, points[0]+u*(width-radius)+v*radius] if width >= depth
             else [points[0]+u*radius+v*radius, points[0]+u*radius+v*(depth-radius)])
    if np.linalg.norm(peaks[1]-peaks[0]) <= 1e-12:
        peaks = peaks[:1]
    nodes = np.r_[points, peaks]; distances = np.r_[np.zeros(4), np.full(len(peaks), radius)]
    lookup = {tuple(point): index for index, point in enumerate(nodes)}; faces = []
    for index in range(4):
        first, last = points[index], points[(index+1) % 4]
        edge = last-first; normal = np.array([-edge[1], edge[0]])/np.linalg.norm(edge)
        selected = [point for point in peaks if abs((point-first)@normal-radius) <= 1e-10]
        facet = shapely.MultiPoint([first, last, *selected]).convex_hull
        faces.append(tuple(lookup[tuple(point)] for point in np.asarray(facet.exterior.coords)[:-1]))
    return nodes, distances, tuple(faces), 0
