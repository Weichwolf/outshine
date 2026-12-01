"""Fit above-deck steel trusses over obstructions that preclude intermediate piers."""

from dataclasses import dataclass
from itertools import pairwise
from math import ceil

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.mesh_members import rectangular_member

from .balanced_cantilever import PAINTED_STEEL

TRUSS_SPAN_M = 60.0
TRUSS_DEPTH_RATIO = 14.0
BAY_REACH_M = 4.0
CHORD_WIDTH_M = 0.16


@dataclass(frozen=True, slots=True)
class FootbridgeTruss:
    bottom: np.ndarray
    across: np.ndarray
    length: float

    def draw(self, meshes):
        depth = self.length / TRUSS_DEPTH_RATIO
        top = self.bottom + [0, 0, depth]
        across = np.r_[self.across, 0]

        def member(start, end, dimension, transverse=across):
            rectangular_member(
                meshes, start, end, transverse, dimension, dimension, PAINTED_STEEL
            )

        for lower, upper in zip(self.bottom, top, strict=True):
            for index, ((a, b), (c, d)) in enumerate(
                zip(pairwise(lower), pairwise(upper), strict=True)
            ):
                member(a, b, CHORD_WIDTH_M)
                member(c, d, CHORD_WIDTH_M)
                member(a, c, 0.13)
                member(a if index % 2 == 0 else b, d if index % 2 == 0 else c, 0.12)
            member(lower[-1], upper[-1], 0.13)
        for a, b in zip(*top, strict=True):
            member(a, b, 0.12, np.array([0, 0, 1.0]))
        for index in range(len(top[0]) - 1):
            member(
                top[index % 2, index],
                top[1 - index % 2, index + 1],
                0.10,
                np.array([0, 0, 1.0]),
            )


def _fit_truss(axis, first, last, footprint, width, height):
    guide = substring(axis, first, last)
    points = np.asarray(guide.coords)
    length = guide.length
    chord = shapely.LineString(points[[0, -1]])
    if length > TRUSS_SPAN_M or shapely.hausdorff_distance(chord, guide) > width / 4:
        return None
    along = (points[-1] - points[0]) / chord.length
    across = along[::-1] * [-1, 1]
    breaks = np.r_[0, np.linalg.norm(np.diff(points, axis=0), axis=1).cumsum()]
    marks = np.unique(
        np.r_[breaks, np.linspace(0, length, ceil(length / BAY_REACH_M) + 1)].round(7)
    )
    centres = shapely.get_coordinates(shapely.line_interpolate_point(guide, marks))
    seat = width / 2 - CHORD_WIDTH_M
    if seat <= CHORD_WIDTH_M:
        return None
    seats = centres + np.array([-seat, seat])[:, None, None] * across
    strips = shapely.buffer(
        shapely.linestrings(seats),
        CHORD_WIDTH_M / 2,
        cap_style="flat",
        join_style="mitre",
    )
    if not shapely.covers(footprint.buffer(2e-6), strips).all():
        return None
    z = height(seats.reshape(-1, 2)).reshape(seats.shape[:2])
    if not np.isfinite(z).all():
        return None
    return FootbridgeTruss(np.dstack((seats, z + CHORD_WIDTH_M)), across, length)


def fit_footbridge_trusses(
    axis, supports, ground_bearing, footprint, width, height, beam_span
):
    bearings = sorted(axis.project(shapely.Point(point)) for point, _ in supports)
    stations = [
        ground_bearing,
        *(s for s in bearings if s > ground_bearing),
        axis.length,
    ]
    trusses = []
    for first, last in pairwise(stations):
        if last - first <= beam_span:
            continue
        fit = _fit_truss(axis, first, last, footprint, width, height)
        if fit is None:
            return None
        trusses.append(fit)
    return tuple(trusses)
