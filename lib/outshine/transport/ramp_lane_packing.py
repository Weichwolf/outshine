"""Pack directed road ribbons between the side paths of a shared approach."""

from dataclasses import dataclass, replace
from itertools import pairwise

import numpy as np
import shapely
from scipy.optimize import isotonic_regression
from shapely.affinity import affine_transform
from shapely.ops import substring

from .bridge_approaches import GroundRoadArm
from .bridge_lane_layout import (
    DASH_M,
    DASH_PITCH_M,
    MINIMUM_LANE_WIDTH_M,
    PAINT_WIDTH_M,
)

MEDIAN_GAP_M = 0.16
WALK_MARGIN_M = 0.05
SECTION_STEP_M = 0.50
LANE_GIRDER_WIDTH_M = 0.12
EDGE_MARKING_INSET_M = 0.18
MARKING_ALIGNMENT_REACH_M = 12.0


@dataclass(frozen=True, slots=True)
class LaneStrip:
    area: shapely.Geometry
    paint: shapely.Geometry
    axes: tuple
    ground_paint: shapely.Geometry


@dataclass(frozen=True, slots=True)
class _Run:
    group: int
    count: int
    points: np.ndarray
    ground: GroundRoadArm | None

    def sample(self, station):
        distances, lateral = self.points.T
        centre = np.interp(station, distances, lateral)
        index = np.clip(np.searchsorted(distances, station) - 1, 0, len(distances) - 2)
        ds, dy = self.points[index + 1] - self.points[index]
        return centre, np.hypot(1, dy / ds)


def _runs(groups, origin, frame):
    runs = []
    for side, group in enumerate(groups):
        seen = set()
        for route in group:
            if (
                abs(sum(s.axis.length for s in route.lane_sections) - route.axis.length)
                > 1e-5
            ):
                return ()
            for index, segment in enumerate(route.lane_sections):
                key = segment.axis, segment.count
                if key in seen:
                    continue
                seen.add(key)
                points = (np.asarray(segment.axis.coords)[::-1] - origin) @ frame.T
                if (np.diff(points[:, 0]) <= 1e-5).any() or points[0, 0] < -8:
                    return ()
                if points[0, 0] <= 0.25:
                    points[0, 0] = -0.8
                ground = (
                    route.ground.marked_road if index == 0 and route.ground else None
                )
                if ground is not None and ground.paint_lanes == segment.count:
                    ground = replace(
                        ground,
                        axis=shapely.LineString(
                            (np.asarray(ground.axis.coords) - origin) @ frame.T
                        ),
                    )
                else:
                    ground = None
                runs.append(_Run(side, segment.count, points, ground))
    return tuple(runs)


def _cross_limits(stations, walking, centre):
    reach = (
        max([abs(centre), *(abs(v) for shape in walking for v in shape.bounds[1::2])])
        + 1
    )
    section = shapely.linestrings(
        np.stack(
            (
                np.c_[stations, np.full(len(stations), -reach)],
                np.c_[stations, np.full(len(stations), reach)],
            ),
            axis=1,
        )
    )
    lower, upper = np.full(len(stations), -np.inf), np.full(len(stations), np.inf)
    for shape in walking:
        xy, indices = shapely.get_coordinates(
            shapely.intersection(section, shape), return_index=True
        )
        if shape.centroid.y < centre:
            np.maximum.at(lower, indices, xy[:, 1] + WALK_MARGIN_M)
        else:
            np.minimum.at(upper, indices, xy[:, 1] - WALK_MARGIN_M)
    return lower, upper


def _packed_edges(active, station, lower, upper, lane_width):
    centers, slopes = np.array([run.sample(station) for _, run in active]).T
    widths = lane_width * np.array([run.count for _, run in active]) * slopes
    groups = np.array([run.group for _, run in active])
    gaps = np.r_[MEDIAN_GAP_M * (groups[1:] != groups[:-1]), 0]
    offsets = np.r_[0, np.cumsum(widths + gaps)[:-1]]
    limit = upper - (widths + gaps).sum()
    if lower > limit:
        return None
    left = isotonic_regression(centers - offsets - widths / 2).x
    first = np.clip(left, lower, limit) + offsets
    return np.c_[first, first + widths]


def _join_edges(active, previous, lane_width, deck_width):
    result = {}
    for group in {run.group for _, run in active}:
        links = [(i, run) for i, run in active if run.group == group]
        if not previous:
            a = (
                -deck_width / 2
                if group == active[0][1].group
                else (
                    -deck_width / 2
                    + sum(run.count for _, run in active if run.group != group)
                    * lane_width
                )
            )
            ends = a + lane_width * np.r_[0, np.cumsum([run.count for _, run in links])]
        else:
            stable = [
                (i, row)
                for i, (g, row) in previous.items()
                if g == group and any(j == i for j, _ in links)
            ]
            result.update(stable)
            links = [(i, run) for i, run in links if i not in result]
            if not links:
                continue
            gone = [
                row
                for i, (g, row) in previous.items()
                if g == group and i not in result
            ]
            if not gone:
                return None
            a, b = min(row[0] for row in gone), max(row[1] for row in gone)
            counts = np.cumsum([run.count for _, run in links])
            ends = a + (b - a) * np.r_[0, counts / counts[-1]]
        result.update(
            (i, [a, b]) for (i, _), (a, b) in zip(links, pairwise(ends), strict=True)
        )
    return np.array([result[i] for i, _ in active])


def _stripe(line, phase):
    if phase is None:
        return [line.buffer(PAINT_WIDTH_M / 2, cap_style="flat")]
    return [
        substring(line, max(0, start), min(start + DASH_M, line.length)).buffer(
            PAINT_WIDTH_M / 2, cap_style="flat"
        )
        for start in np.arange(-phase, line.length, DASH_PITCH_M)
        if start + DASH_M > 0
    ]


def _ground_marking_frame(ground):
    path = ground.axis
    offsets = np.r_[
        0.0, np.cumsum(np.linalg.norm(np.diff(path.coords, axis=0), axis=1))
    ]
    samples = np.unique(np.r_[np.arange(0, path.length, SECTION_STEP_M), offsets])
    centre = shapely.get_coordinates(shapely.line_interpolate_point(path, samples))
    tangent = shapely.get_coordinates(
        shapely.line_interpolate_point(path, samples + 0.25)
    ) - shapely.get_coordinates(
        shapely.line_interpolate_point(path, np.maximum(0.0, samples - 0.25))
    )
    length = np.linalg.norm(tangent, axis=1)
    if np.any(length < 1e-7) or tangent[0, 0] == 0:
        return None
    normal = tangent[:, ::-1] * [-1, 1] * np.sign(tangent[0, 0]) / length[:, None]
    u = np.minimum(1, samples / min(path.length, MARKING_ALIGNMENT_REACH_M))
    return centre, normal, (1 - u * u * (3 - 2 * u))[:, None]


def _paint(stations, edges, count, ground):
    marks, continuation = [], []
    frame = _ground_marking_frame(ground) if ground is not None else None
    for index in range(count + 1):
        along = shapely.LineString(
            np.c_[stations, edges[:, 0] + (edges[:, 1] - edges[:, 0]) * index / count]
        )
        inset = EDGE_MARKING_INSET_M * ((index == 0) - (index == count))
        if inset:
            along = along.offset_curve(inset)
        if along.is_empty:
            continue
        marks.extend(_stripe(along, None if inset else 0.0))
        if frame is not None and along.geom_type == "LineString":
            centre, normal, blend = frame
            line = centre + normal * (ground.width * (index / count - 0.5) + inset)
            end = np.asarray(along.coords[-1])
            extension = shapely.LineString(line + blend * (end - line[0]))
            phase = None if inset else along.length % DASH_PITCH_M
            continuation.extend(_stripe(extension, phase))
            if phase is None or phase < DASH_M:
                continuation.append(
                    shapely.Point(end).buffer(PAINT_WIDTH_M / 2, quad_segs=3)
                )
    return marks, continuation


def _pack(runs, walking, deck_width):
    breaks = sorted({row.points[i, 0] for row in runs for i in (0, -1)})
    initial = [run for run in runs if run.points[0, 0] == breaks[0]]
    if len(initial) != 2 or len({run.group for run in initial}) != 2:
        return None
    lane_width = deck_width / sum(run.count for run in initial)
    if lane_width < MINIMUM_LANE_WIDTH_M:
        return None
    centre = np.mean([run.points[0, 1] for run in initial])
    previous = {}
    areas, paint, axes, ground_paint = ([[], []] for _ in range(4))
    for first, last in pairwise(breaks):
        active = [
            (i, run)
            for i, run in enumerate(runs)
            if run.points[0, 0] <= first < last <= run.points[-1, 0]
        ]
        if not active:
            return None
        active.sort(key=lambda item: item[1].sample((first + last) / 2)[0])
        corners = [a for _, run in active for a in run.points[:, 0] if first < a < last]
        stations = np.unique(
            np.r_[
                first,
                np.arange(first + SECTION_STEP_M, last, SECTION_STEP_M),
                corners,
                last,
            ]
        )
        lower, upper = _cross_limits(stations, walking, centre)
        start = _join_edges(active, previous, lane_width, deck_width)
        packed = [
            _packed_edges(active, d, lo, hi, lane_width)
            for d, lo, hi in zip(stations, lower, upper, strict=True)
        ]
        if start is None or any(row is None for row in packed):
            return None
        origin = first if previous else max(first, 0.5)
        transition = min(last - origin, 8.0 if previous else 24.0)
        if transition <= 0:
            return None
        u = np.clip((stations - origin) / transition, 0, 1)
        blend = (u * u * (3 - 2 * u))[:, None, None]
        edges = blend * np.array(packed) + (1 - blend) * start
        previous = {}
        for j, (i, run) in enumerate(active):
            bounds = edges[:, j]
            previous[i] = run.group, bounds[-1]
            area = shapely.Polygon(
                np.r_[
                    np.c_[stations, bounds[:, 0]], np.c_[stations, bounds[:, 1]][::-1]
                ]
            )
            areas[run.group].append(area)
            ground = run.ground if last == run.points[-1, 0] else None
            ramp_marks, ground_marks = _paint(stations, bounds, run.count, ground)
            paint[run.group].extend(ramp_marks)
            ground_paint[run.group].extend(ground_marks)
            fractions = (np.arange(run.count) + 0.5) / run.count
            lanes = bounds[:, :1] + np.diff(bounds, axis=1) * fractions
            axes[run.group].extend(
                shapely.LineString(np.c_[stations, y]).simplify(0.001) for y in lanes.T
            )
    covers = [shapely.union_all(g, grid_size=1e-6) for g in areas]
    reserve = shapely.union_all(walking)
    if covers[0].intersection(covers[1]).area > 1e-6 or any(
        area.geom_type != "Polygon" or area.intersection(reserve).area > 1e-6
        for area in covers
    ):
        return None
    return tuple(
        LaneStrip(
            area, shapely.union_all(marks), tuple(lines), shapely.union_all(ground)
        )
        for area, marks, lines, ground in zip(
            covers, paint, axes, ground_paint, strict=True
        )
    )


def pack_ramp_lanes(span, deck_width, groups, walking):
    if len(groups) != 2 or groups[0][0].outbound == groups[1][0].outbound:
        return None
    ends = (
        np.array([route.axis.coords[0] for group in groups for route in group])
        - span.origin
    ) @ span.direction
    if np.all(ends > span.length):
        origin, along = span.origin + span.length * span.direction, span.direction
    elif np.all(ends < 0):
        origin, along = span.origin, -span.direction
    else:
        return None
    frame = np.stack((along, span.direction[::-1] * [-1, 1]))
    runs = _runs(groups, origin, frame)
    local = np.r_[frame.ravel(), -(frame @ origin)]
    world = np.r_[frame.T.ravel(), origin]
    guards = tuple(affine_transform(shape, local) for shape in walking)
    fit = _pack(runs, guards, deck_width) if runs else None
    if fit is None:
        return None
    return tuple(
        LaneStrip(
            affine_transform(item.area, world),
            affine_transform(item.paint, world),
            tuple(affine_transform(axis, world) for axis in item.axes),
            affine_transform(item.ground_paint, world),
        )
        for item in fit
    )
