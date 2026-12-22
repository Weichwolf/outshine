"""Fit isolated crests on paved walks beside permanent still water."""

from dataclasses import dataclass, replace
from functools import cached_property

import numpy as np
import shapely
from scipy.ndimage import uniform_filter1d
from shapely.ops import substring

from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    at_grade_width,
    path_material,
)
from outshine.water.connected_water import STILL_WATER, is_intermittent
from outshine.water.shore_grade import (
    NATURAL_BANK_GRADE,
    SHORE_REACH_M,
    STEEP_BANK_CONTACT_M,
)

from .passage_pavement import MAXIMUM_GRADE, PROFILE_REACH_M
from .road_grade_contacts import GRADE_CHANGE_PER_M


def _runs(mask):
    boundaries = np.flatnonzero(np.diff(np.r_[False, mask, False]))
    for start, stop in boundaries.reshape(-1, 2):
        yield slice(start, stop)


def _crest_profile(stations, heights):
    """Cut only excursions which can rejoin the original surface at both ends."""
    # A triangulated cell combines two independently sampled axial slopes.
    grade = MAXIMUM_GRADE / np.sqrt(2)
    rise = stations * grade
    left = np.minimum.accumulate(heights - rise) + rise
    right = np.minimum.accumulate((heights + rise)[::-1])[::-1] - rise
    envelope = np.minimum(left, right)
    # A triangular summit changes grade by twice the approach grade.
    window = int(np.ceil(2 * grade / GRADE_CHANGE_PER_M))
    result = heights.copy()
    slopes = np.diff(heights) / np.diff(stations)
    for run in _runs(heights > envelope + 1e-6):
        if run.start == 0 or run.stop == len(heights):
            continue
        grades = slopes[run.start - 1 : run.stop]
        if grades.max() <= MAXIMUM_GRADE or grades.min() >= -MAXIMUM_GRADE:
            continue
        if not np.any(heights[run] > np.maximum(left[run], right[run]) + 1e-6):
            continue
        # Round the crown over several strides, keeping the two ties fixed.
        smooth = uniform_filter1d(envelope[run], window, mode="nearest")
        result[run] = np.minimum(envelope[run], smooth)
    return result


def _weight(distance, support):
    return np.clip((SHORE_REACH_M - distance) / (SHORE_REACH_M - support), 0, 1)


@dataclass(frozen=True)
class Departure:
    line: shapely.LineString
    start: float
    end: float
    support_radius: float

    def levels(self, points):
        # Distance from both ties stays continuous across a bend where
        # nearest-point projection can jump from one arm to the other.
        a, b = shapely.Point(self.line.coords[0]), shapely.Point(self.line.coords[-1])
        progress = (
            shapely.distance(points, a) - shapely.distance(points, b)
        ) / a.distance(b)
        return self.start + (0.5 + 0.5 * progress) * (self.end - self.start)

    def fit(self, points, elevations, correction, lateral):
        distance = shapely.distance(points, self.line)
        np.minimum(lateral, distance, out=lateral)
        rows = np.flatnonzero(distance < SHORE_REACH_M)
        if not len(rows):
            return
        at = shapely.line_locate_point(self.line, points[rows])
        depth = elevations[rows] - self.levels(points[rows])
        depth *= np.minimum(1, (self.line.length - at) / SHORE_REACH_M)
        change = depth * _weight(distance[rows], self.support_radius)
        use = np.abs(change) > np.abs(correction[rows])
        correction[rows[use]] = change[use]


@dataclass(frozen=True)
class Promenade:
    line: shapely.LineString
    stations: np.ndarray
    profile: np.ndarray
    support_radius: float
    branches: tuple[Departure, ...] = ()

    @cached_property
    def bounds(self):
        boxes = np.array([self.line.bounds, *(b.line.bounds for b in self.branches)])
        return (
            boxes[:, :2].min(axis=0) - SHORE_REACH_M,
            boxes[:, 2:].max(axis=0) + SHORE_REACH_M,
        )

    def fit(self, xy, elevations, correction):
        # Most of a terrain tile lies outside the influence of a single walk.
        (west, south), (east, north) = self.bounds
        x, y = xy.T
        indices = np.flatnonzero(
            (x >= west) & (x <= east) & (y >= south) & (y <= north)
        )
        if not len(indices):
            return
        points = shapely.points(xy[indices])
        elevations = elevations[indices]
        distance = shapely.distance(points, self.line)
        rows = np.flatnonzero(distance < SHORE_REACH_M)
        if not len(rows) and not self.branches:
            return
        at = shapely.line_locate_point(self.line, points[rows])
        depth = elevations[rows] - np.interp(at, self.stations, self.profile)
        along = np.minimum(at, self.stations[-1] - at)
        depth *= np.minimum(1, along / SHORE_REACH_M)
        weight = _weight(distance[rows], self.support_radius)
        change = np.zeros(len(indices), dtype=correction.dtype)
        if self.branches:
            lateral = np.full_like(distance, SHORE_REACH_M)
            for branch in self.branches:
                branch.fit(points, elevations, change, lateral)
            # In a junction, blend toward the nearer axis while preserving
            # the central strip of the through route.
            d = distance[rows] / 2
            fraction = d**2 / np.maximum(1e-12, d**2 + lateral[rows] ** 2)
            weight *= 1 - fraction * _weight(lateral[rows], self.support_radius)
        change[rows] += weight * (depth - change[rows])
        use = np.abs(change) > np.abs(correction[indices])
        correction[indices[use]] = change[use]


def _obstacles(obstacles, bounds):
    """Buffer a road only when its envelope can reach a station or a departure."""
    fixed = [bounds.boundary]
    roads, radii = [], []
    for shape, width in obstacles:
        if not width or shapely.get_precision(shape):
            fixed.append(shape.buffer(width / 2) if width else shape)
        else:
            roads.append(shape)
            radii.append(width / 2)
    structures = shapely.STRtree(shapely.get_parts(fixed))
    parts, owners = shapely.get_parts(roads, return_index=True)
    limits = shapely.bounds(parts)
    pad = np.asarray(radii)[owners, None] + SHORE_REACH_M + 1e-6
    envelopes = shapely.STRtree(shapely.box(*(limits[:, :2] - pad).T, *(limits[:, 2:] + pad).T))
    strips = {}

    def blocked(points):
        hits = structures.query(points, "dwithin", SHORE_REACH_M)[0]
        keep = np.ones(len(points), dtype=bool)
        keep[hits] = False
        if keep.any() and roads:
            window = shapely.box(*shapely.total_bounds(points[keep]))
            for i in np.unique(owners[envelopes.query(window)]):
                if i not in strips:
                    strips[i] = shapely.STRtree(shapely.get_parts(roads[i].buffer(radii[i])))
                rows = np.flatnonzero(keep)
                keep[rows[strips[i].query(points[rows], "dwithin", SHORE_REACH_M)[0]]] = False
                if not keep.any():
                    break
        return np.flatnonzero(~keep)

    return blocked


def _candidates(features, bounds):
    lakes = [
        shape
        for name, shape, tags in features
        if name == "water"
        and tags.get("class") in STILL_WATER
        and not is_intermittent(tags)
    ]
    if not lakes:
        return
    walks, obstacles = [], []
    for name, shape, tags in features:
        if name == "building":
            obstacles.append((shape, None))
        elif name == "transportation":
            width = at_grade_width(tags)
            if (
                width
                and tags.get("class") == "path"
                and tags.get("subclass") == "footway"
                and path_material(tags) in PAVED_WALK_MATERIALS
                and not tags.get("incline")
                and width < SHORE_REACH_M
            ):
                walks.extend(
                    (line, width / 2)
                    for line in shapely.get_parts(shape)
                    if line.geom_type == "LineString"
                )
            else:
                obstacles.append((shape, width))
    if not walks:
        return
    water = shapely.STRtree(lakes)
    fixed = None
    for line, half_width in walks:
        reach = half_width + STEEP_BANK_CONTACT_M
        if not len(water.query(line, "dwithin", reach)):
            continue
        stations = np.linspace(0, line.length, int(np.ceil(line.length)) + 1)
        points = shapely.line_interpolate_point(line, stations)
        beside = np.zeros(len(points), dtype=bool)
        beside[water.query(points, "dwithin", reach)[0]] = True
        beside[water.query(points, "intersects")[0]] = False
        beside &= shapely.contains(bounds, points)
        # A long walk can touch a lake for just a few metres. Only those
        # stations need clearance from buildings and other transport.
        near = np.flatnonzero(beside)
        if len(near) < 3:
            continue
        if fixed is None:
            fixed = _obstacles(obstacles, bounds)
        blocked = fixed(points[near])
        beside[near[blocked]] = False
        for run in _runs(beside):
            if run.stop - run.start >= 3:
                yield (
                    line,
                    half_width,
                    stations[run],
                    shapely.get_coordinates(points[run]),
                    water,
                    walks,
                    fixed,
                )


def _open_bank(water, height, reach, xy, z, cut):
    """Require a broad, continuous water side and reject abrupt transverse cliffs."""
    centres = xy[cut]
    direction = xy[cut.start + 1 : cut.stop + 1] - xy[cut.start - 1 : cut.stop - 1]
    normal = direction[:, ::-1] * [1.0, -1.0]
    lengths = np.linalg.norm(normal, axis=1)
    if (lengths == 0).any():
        return False
    normal /= lengths[:, None]
    for sign in (-1, 1):
        cross = height(centres + sign * normal * STEEP_BANK_CONTACT_M)
        if not np.all(abs(cross - z[cut]) < STEEP_BANK_CONTACT_M):
            return False
    for sign in (-1, 1):
        start = centres + sign * normal * reach
        end = centres + sign * normal * SHORE_REACH_M
        sections = shapely.linestrings(np.stack((start, end), axis=1))
        hits, _ = water.query(sections, "covered_by")
        if len(np.unique(hits)) == len(centres):
            return True
    return False


def _connections(plan, walks, fixed, water, height, cell_diagonal):
    """Tie each departing footway back to its last free section before a fixed contact."""
    branches = []
    for path, width in walks:
        for end in (0, -1):
            joint = shapely.Point(path.coords[end])
            if plan.line.distance(joint) > 1e-5:
                continue
            at = plan.line.project(joint)
            if min(at, plan.line.length - at) < SHORE_REACH_M:
                continue
            line = path if end == 0 else path.reverse()
            length = min(line.length, 2 * PROFILE_REACH_M)
            stations = np.linspace(0, length, int(np.ceil(length)) + 1)
            points = shapely.line_interpolate_point(line, stations)
            blocked = fixed(points)
            stop = int(blocked.min()) if len(blocked) else len(points)
            if stop < 2 or stations[stop - 1] < SHORE_REACH_M:
                return None
            s = stations[:stop]
            axis = substring(line, 0, s[-1])
            support = width + cell_diagonal
            if (
                support >= SHORE_REACH_M
                or axis.is_closed
                or len(water.query(axis, "intersects"))
            ):
                return None
            tie = np.interp(at, plan.stations, plan.profile)
            z = height(shapely.get_coordinates(points[:stop]))
            if (
                not np.isfinite(z).all()
                or abs(z[-1] - tie) > NATURAL_BANK_GRADE * s[-1]
            ):
                return None
            branch = Departure(axis, tie, z[-1], support)
            target = branch.levels(points[:stop])
            if abs(target - z).max() > NATURAL_BANK_GRADE * (SHORE_REACH_M - width):
                return None
            branches.append(branch)
    return replace(plan, branches=tuple(branches))


def promenade_grades(features, bounds, height, *, cell_diagonal):
    """Share the same absolute walk profile with the adjoining bank and paving."""
    for line, half_width, stations, xy, water, walks, fixed in _candidates(
        features, bounds
    ):
        z = height(xy)
        if not np.isfinite(z).all():
            continue
        reach = half_width + STEEP_BANK_CONTACT_M
        # Every node of a triangle carrying the paved strip must follow the
        # profile, even when a diagonal crosses the outside edge of the walk.
        support = max(reach, half_width + cell_diagonal)
        if support >= SHORE_REACH_M:
            continue
        profile = _crest_profile(stations, z)
        for cut in _runs(z - profile > 1e-6):
            if (z - profile)[cut].max() > NATURAL_BANK_GRADE * (SHORE_REACH_M - reach):
                continue
            if not _open_bank(water, height, reach, xy, z, cut):
                continue
            # Blend crossfall outside the cut so the centreline reaches both ties.
            lo = stations[cut.start - 1] - SHORE_REACH_M
            hi = stations[cut.stop] + SHORE_REACH_M
            start = max(0, np.searchsorted(stations, lo) - 1)
            stop = min(len(stations) - 1, np.searchsorted(stations, hi))
            span = slice(start, stop + 1)
            fitted = z.copy()
            fitted[cut] = profile[cut]
            walk = Promenade(
                substring(line, stations[start], stations[stop]),
                stations[span] - stations[start],
                fitted[span],
                support,
            )
            connected = _connections(walk, walks, fixed, water, height, cell_diagonal)
            if connected is not None:
                yield connected
