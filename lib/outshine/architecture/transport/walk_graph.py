"""Bounded local pedestrian graphs in the horizontal site plane."""

from collections import defaultdict
from heapq import heappop, heappush
from itertools import pairwise
from math import dist

import numpy as np
import shapely

MAXIMUM_LOCAL_WALK_VERTICES = 256
NODE_PRECISION_M = 1e-6


def local_walk_graph(lines, width, anchors=()):
    vertices = np.unique(shapely.get_coordinates(lines), axis=0)
    if not 0 < len(vertices) <= MAXIMUM_LOCAL_WALK_VERTICES:
        return {}
    if len(anchors):
        vertices = np.vstack((vertices, anchors))
    # Leave most of the common tread width available at a joined source endpoint.
    snapped = shapely.snap(lines, shapely.MultiPoint(vertices), width / 12)
    network = shapely.union_all(snapped, grid_size=NODE_PRECISION_M)
    links = defaultdict(set)
    for line in shapely.get_parts(network):
        if line.geom_type == "LineString":
            for a, b in pairwise(line.coords):
                links[a].add(b)
                links[b].add(a)
    return links


def nearest_walk_junction(graph, point):
    start = tuple(np.round(point, 6))
    here, previous = start, None
    visited = set()
    while here not in visited:
        visited.add(here)
        neighbors = graph.get(here, ())
        if len(neighbors) > 2:
            return here
        onward = set(neighbors) - {previous}
        if len(onward) != 1:
            return None
        previous, here = here, next(iter(onward))
    return None


def walk_tree(graph, start, limit, *, finish=None):
    """Settle one shortest path per reachable junction within the run limit."""
    queue, distance, previous = [(0.0, start)], {start: 0.0}, {}
    while queue:
        cost, node = heappop(queue)
        if node == finish:
            break
        if cost > distance[node]:
            continue
        for neighbor in graph.get(node, ()):
            length = cost + dist(node, neighbor)
            if length <= limit and length < distance.get(neighbor, float("inf")):
                distance[neighbor] = length
                previous[neighbor] = node
                heappush(queue, (length, neighbor))
    return previous


def walk_coordinates(previous, start, finish):
    path = [finish]
    while path[-1] != start:
        path.append(previous[path[-1]])
    return path[::-1]


def walk_detour_path(graph, start, finish, limit):
    if start == finish:
        return shapely.LineString()
    previous = walk_tree(graph, start, limit, finish=finish)
    if finish not in previous:
        return None
    return shapely.LineString(walk_coordinates(previous, start, finish))
