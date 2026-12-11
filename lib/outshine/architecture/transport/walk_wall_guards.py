"""Protect both sides of fitted cuts and fills without narrowing the tread."""

from dataclasses import dataclass

import numpy as np
import shapely

from .bridges import GUARD_BAR_WIDTH_M, GUARD_POST_HALF_WIDTH_M, retaining_edge_guards
from .stair_guards import END_INSET_M, MIN_RUN_M
from .tunnel_guards import draw_recessed_walk_guards, exposed_wall_crests

_SIDE_GUARD_REACH_M = max(GUARD_BAR_WIDTH_M, GUARD_POST_HALF_WIDTH_M)


@dataclass(frozen=True, slots=True)
class WalkGuardSite:
    footprint: shapely.Geometry
    ports: shapely.Geometry
    occupied: shapely.Geometry
    sections: tuple[tuple[np.ndarray, np.ndarray], ...]


def draw_walk_wall_guards(meshes, site, occupied, height):
    occupied = site.occupied.union(occupied)
    protected = occupied.buffer(_SIDE_GUARD_REACH_M).union(
        site.ports.buffer(END_INSET_M)
    )
    tread = np.concatenate([edge for edge, _ in site.sections])
    ground = tread.copy()
    ground[..., 2] = np.concatenate([levels for _, levels in site.sections])
    draw_recessed_walk_guards(
        meshes, tread, ground, site.footprint, site.ports, occupied, height
    )
    for edge in exposed_wall_crests(ground, tread, site.footprint):
        runs = []
        for part in shapely.get_parts(edge.difference(protected)):
            if part.geom_type != "LineString" or part.length < MIN_RUN_M:
                continue
            xy = shapely.get_coordinates(part)
            stations = shapely.line_locate_point(edge, shapely.points(xy))
            runs.append(shapely.line_interpolate_point(edge, stations))
        retaining_edge_guards(
            meshes,
            site.footprint,
            (shapely.LineString(points) for points in runs),
            infill=True,
        )
