"""Geometry operations on canonical source routes."""

from dataclasses import replace

import numpy as np
import shapely

from .route_tiles import WORLD_CELLS


def route_axis(path):
    points = np.asarray([node.point for node in path.nodes])
    if np.abs(np.diff(points[:, 0])).max() > WORLD_CELLS / 2:
        return None
    line = shapely.LineString(points)
    return line if line.is_simple and line.length > 0 else None


def insert_route_nodes(path, line, additions):
    points = shapely.points([node.point for node in path.nodes])
    stations = shapely.line_locate_point(line, points)
    nodes = dict.fromkeys(
        node
        for _, node in sorted(
            [*zip(stations, path.nodes, strict=True), *additions],
            key=lambda item: item[0],
        )
    )
    return replace(path, nodes=tuple(nodes))
