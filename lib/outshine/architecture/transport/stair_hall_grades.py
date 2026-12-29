"""Fit two stair heads and their shared hall before cutting the ground."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    at_grade_width,
)

from .passage_pavement import MAXIMUM_GRADE
from .stair_branches import StairApron
from .stair_hall_landings import shared_landing_level, with_landing_level
from .stair_walk_profile import MAX_CUT_FILL_M
from .stairs import receiving_walks
from .walk_clearance import WALK_HEADROOM_M

# Leave room for projection onto the shared terrain grid.
_GRADE = MAXIMUM_GRADE - 0.0002


def _end_level(start, target, run, bounds):
    """Intersect the admissible end heights of one ramp and its two level pads."""
    lower, upper = start - _GRADE * run, start + _GRADE * run
    for weights, low, high in bounds:
        fixed = weights == 0
        low, high = np.broadcast_arrays(low, high, weights)[:2]
        if np.any(fixed & ((start < low) | (start > high))):
            return None
        if np.all(fixed):
            continue
        w = weights[~fixed]
        lower = max(lower, start + np.max((low[~fixed] - start) / w))
        upper = min(upper, start + np.min((high[~fixed] - start) / w))
        if lower > upper:
            return None
    return np.clip(target, lower, upper)


@dataclass(frozen=True)
class _HallWalk:
    spine: shapely.Geometry
    origin: np.ndarray
    along: np.ndarray
    width: float
    start: float
    stop: float
    levels: tuple[float, float]
    blend_end: float | None = None
    indoor_floor: shapely.Polygon | None = None
    receiver: object | None = None

    @property
    def reach(self):
        return 2 * self.width

    def breaks(self):
        # Partition at both ends of the incline. Otherwise triangles cut
        # through a level turning area and transfer its slope to the stairs.
        for distance in (self.width / 2, self.reach):
            yield self.spine.buffer(distance, quad_segs=4).boundary
        side = self.along[::-1] * [-self.reach, self.reach]
        for station in (self.start, self.stop, self.blend_end):
            if station is None:
                continue
            centre = self.origin + station * self.along
            yield shapely.LineString([centre + side, centre - side])

    def _run(self, points):
        return (points - self.origin) @ self.along

    def floor_range(self, area):
        run = self._run(shapely.get_coordinates(area))
        limits = np.interp([run.min(), run.max()], [self.start, self.stop], self.levels)
        return limits.min(), limits.max()

    def to_concourse(self, axis, width, strip, landing):
        """Join two fixed floors with a level turn at each end of the incline."""
        length = axis.length
        first, last = np.asarray(axis.coords)
        levels = self.levels[-1], landing.elevation
        # A half-width of overlap and a full turning width beyond each doorway.
        pad = width * 1.5
        if length <= 2 * pad or abs(levels[1] - levels[0]) > _GRADE * (
            length - 2 * pad
        ):
            return
        return _HallWalk(
            axis,
            first,
            (last - first) / length,
            width,
            pad,
            length - pad,
            levels,
            indoor_floor=strip,
            receiver=landing,
        )

    def to_indoor_door(self, path, width, height, *, clearances=()):
        """Keep every turn level once the walk reaches its indoor landing."""
        corners = shapely.get_coordinates(path)
        first = corners[1] - self.origin
        normal = self.along[::-1] * [-1, 1]
        if first @ self.along <= 0 or abs(first @ normal) > CONTACT_TOLERANCE_M:
            return
        pad = width / np.sqrt(2)
        stop = np.min(self._run(corners[1:])) - pad
        if stop <= pad:
            return
        end = height(corners[-1:])[0]
        start = self.levels[0]
        if not np.isfinite(end):
            return
        samples = shapely.get_coordinates(path.segmentize(width / 2))
        ground = height(samples)
        if not np.isfinite(ground).all():
            return
        run = stop - pad

        def weights(points):
            return np.clip((self._run(points) - pad) / run, 0, 1)

        if clearances:
            bounds = [
                (weights(samples), ground - MAX_CUT_FILL_M, ground + MAX_CUT_FILL_M)
            ]
            for area, low, high in clearances:
                bounds.append((weights(shapely.get_coordinates(area)), low, high))
            end = _end_level(start, end, run, bounds)
            if end is None:
                return
        elif abs(end - start) > _GRADE * run or not np.all(
            abs(start + weights(samples) * (end - start) - ground) <= MAX_CUT_FILL_M
        ):
            return
        return replace(
            self,
            spine=path,
            width=width,
            start=pad,
            stop=stop,
            levels=(start, end),
            blend_end=None,
        )

    def fit(self, xy, ground, distance):
        run = self._run(xy)
        level = np.interp(run, [self.start, self.stop], self.levels)
        weight = np.minimum(
            1,
            (self.reach - distance)
            / (self.reach - self.width / 2 - CONTACT_TOLERANCE_M),
        )
        if self.blend_end is not None:
            # Return the full cross-section to the original walk before its
            # next bend. A radial falloff would twist the outside edge.
            weight *= np.clip(
                (self.blend_end - run) / (self.blend_end - self.stop), 0, 1
            )
        return ground + weight * (level - ground)


def _head_links(hall, heads):
    """Match two mapped stair ends to the same junction on the entry walk."""
    main = list(hall.route.coords)
    if len(main) < 3:
        return
    if main[-1] in heads:
        main.reverse()
    if main[0] not in heads:
        return
    for line in hall.ground_branches:
        coords = list(line.coords)
        if coords[-1] in heads:
            coords.reverse()
        if coords[0] in heads and coords[0] != main[0] and coords[1] == main[1]:
            return main, coords


def _side_walks(hall, main, width, height, features, exit_level):
    """Continue each lateral entrance along its mapped approach beyond the facade."""
    points = {
        point
        for line in hall.ground_branches
        for point in (line.coords[0], line.coords[-1])
        if point not in main.coords and main.dwithin(shapely.Point(point), width / 2)
    }
    if not points:
        return []
    sides = {}
    for point, _, material, direction in receiving_walks(features, points):
        if direction is None or material not in PAVED_WALK_MATERIALS:
            continue
        if point in sides:
            return
        origin = np.asarray(point)
        length = np.linalg.norm(direction)
        pad = width / np.sqrt(2)
        finish = min(length - 2 * width, MAX_CUT_FILL_M / MAXIMUM_GRADE)
        stop = finish - width
        if stop <= pad:
            return
        along = direction / length
        end = origin + finish * along
        level = height(end[None])[0]
        if not np.isfinite(level) or abs(level - exit_level) > _GRADE * (stop - pad):
            return
        sides[point] = _HallWalk(
            shapely.LineString([origin, end]),
            origin,
            along,
            width,
            pad,
            stop,
            (exit_level, level),
            blend_end=finish,
        )
    if sides.keys() == points:
        return list(sides.values())


def _fit_entry(pair, hall, features, height):
    ends = [0 if s.heights[0] > s.heights[-1] else -1 for s in pair]
    heads = [s.ports[k] for s, k in zip(pair, ends, strict=True)]
    if not all(hall.corridor.covers(shapely.LineString(p.edge)) for p in heads):
        return
    match = _head_links(hall, {p.point for p in heads})
    width = at_grade_width(hall.properties)
    if not match or not width:
        return
    main, branch = match
    joint, exit_point = np.asarray(main[1:3])
    corridor = shapely.LineString([joint, exit_point])
    exit_level = height(exit_point[None])[0]
    if not np.isfinite(exit_level) or exit_level + WALK_HEADROOM_M > hall.crown_m:
        return
    laterals = _side_walks(hall, corridor, width, height, features, exit_level)
    if laterals is None:
        return
    # A circumscribed circle keeps both stair turns level. The far end must
    # also accommodate the landing and the collar of a folded walk.
    pad = width / np.sqrt(2)
    stop = corridor.length - 1.5 * width
    for side in laterals:
        stop = min(stop, corridor.project(shapely.Point(side.origin)) - pad)
    if stop <= pad:
        return
    along = (exit_point - joint) / corridor.length
    if any(np.max((p.edge - joint) @ along) > pad for p in heads):
        return
    gain = (stop - pad) * _GRADE
    level = shared_landing_level(
        pair,
        upper=True,
        bounds=(
            max(hall.floor_m, exit_level - gain),
            min(hall.crown_m - WALK_HEADROOM_M, exit_level + gain),
        ),
    )
    if level is None:
        return
    arms = [[joint, exit_point], *([p.point, joint] for p in heads)]
    if len(branch) == 3 and np.linalg.norm(np.subtract(branch[2], joint)) <= 2 * width:
        arms.append([joint, branch[2]])
    spine = shapely.MultiLineString(arms)
    floor = _HallWalk(spine, joint, along, width, pad, stop, (level, exit_level))
    return [with_landing_level(s, k, level) for s, k in zip(pair, ends, strict=True)], (
        floor,
        *laterals,
    )


def plan_hall_grades(stairs, pairs, passages, features, height, extent, blocked):
    """Adjust a paired flight only when the complete upper walk has room."""
    if not pairs:
        return ()
    indices = {id(stair): i for i, stair in enumerate(stairs)}
    halls = [p for p in passages if len(p.ground_branches) > 2]
    plans = []
    for _, pair in pairs:
        for hall in halls:
            fit = _fit_entry(pair, hall, features, height)
            if fit is None:
                continue
            flights, walks = fit
            area = shapely.union_all([w.spine.buffer(w.width / 2) for w in walks])
            if not extent.covers(area) or blocked.intersects(area):
                continue
            ids = [indices[id(s)] for s in pair]
            if any(
                area.intersects(s.footprint)
                for i, s in enumerate(stairs)
                if i not in ids
            ):
                continue
            for i, stair in zip(ids, flights, strict=True):
                stairs[i] = stair
            pair[:] = flights
            plans.append(walks)
            blocked = blocked.union(area)
            break
    return plans


def _grade(points, faces, walks):
    spines = np.array([w.spine for w in walks])
    lower, upper = shapely.total_bounds(spines).reshape(2, 2)
    reach = max(w.reach for w in walks)
    bounds = (*lower - reach, *upper + reach)
    inside = scan_window_faces(points, faces, bounds)
    if not len(inside):
        return points
    ids = np.unique(faces[inside])
    xy = points[ids, :2]
    distances = shapely.distance(spines[:, None], shapely.points(xy))
    # Use a single target at every shared pavement, tread and bank vertex.
    nearest = distances.argmin(axis=0)
    result = points.copy()
    for i, walk in enumerate(walks):
        use = (nearest == i) & (distances[i] < walk.reach)
        if not use.any():
            continue
        result[ids[use], 2] = walk.fit(xy[use], points[ids[use], 2], distances[i, use])
    return result


def grade_hall_floors(partitions, plans, tops, graded):
    if not plans:
        yield from partitions
        return
    receivers = [walk for walks in plans for walk in walks if walk.receiver is not None]
    for name, points, faces in partitions:
        if (
            name in PAVED_WALK_MATERIALS
            or name in SOIL_MATERIALS
            or name in tops
            or (name in graded and type(graded[name][0]) is StairApron)
        ):
            for walks in plans:
                points = _grade(points, faces, walks)
        elif name in graded:
            # Seat the earthwork rim at the receiving floor. A raw terrain
            # height here would add a retaining face across the new doorway.
            links = [walk for walk in receivers if walk.receiver is graded[name][0]]
            if links:
                points = _grade(points, faces, links)
        yield name, points, faces
