"""Fit isolated crests on paved walks beside permanent still water."""

from dataclasses import dataclass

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

from .passage_pavement import MAXIMUM_GRADE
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


@dataclass(frozen=True)
class Promenade:
    line: shapely.LineString
    stations: np.ndarray
    profile: np.ndarray
    support_radius: float

    def fit(self, points, elevations, correction):
        distance = shapely.distance(points, self.line)
        nearby = np.flatnonzero(distance < SHORE_REACH_M)
        if not len(nearby):
            return
        at = shapely.line_locate_point(self.line, points[nearby])
        level = np.interp(at, self.stations, self.profile)
        depth = elevations[nearby] - level
        along = np.minimum(at, self.stations[-1] - at)
        depth *= np.minimum(1, along / SHORE_REACH_M)
        # Carry the walk into its verge, then return to native ground.
        edge = self.support_radius
        weight = np.clip(
            (SHORE_REACH_M - distance[nearby]) / (SHORE_REACH_M - edge), 0, 1
        )
        change = depth * weight
        use = np.abs(change) > np.abs(correction[nearby])
        correction[nearby[use]] = change[use]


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
            obstacles.append(shape)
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
                obstacles.append(shape.buffer(width / 2) if width else shape)
    if not walks:
        return
    water = shapely.STRtree(lakes)
    fixed = shapely.STRtree([bounds.boundary, *obstacles])
    for line, half_width in walks:
        reach = half_width + STEEP_BANK_CONTACT_M
        if not len(water.query(line, "dwithin", reach)):
            continue
        stations = np.linspace(0, line.length, int(np.ceil(line.length)) + 1)
        points = shapely.line_interpolate_point(line, stations)
        eligible = shapely.contains(bounds, points)
        eligible[fixed.query(points, "dwithin", SHORE_REACH_M)[0]] = False
        beside = np.zeros(len(points), dtype=bool)
        beside[water.query(points, "dwithin", reach)[0]] = True
        beside[water.query(points, "intersects")[0]] = False
        for run in _runs(beside & eligible):
            if run.stop - run.start >= 3:
                yield (
                    line,
                    half_width,
                    stations[run],
                    shapely.get_coordinates(points[run]),
                    water,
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


def promenade_grades(features, bounds, height, *, cell_diagonal):
    """Share the same absolute walk profile with the adjoining bank and paving."""
    for line, half_width, stations, xy, water in _candidates(features, bounds):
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
            yield Promenade(
                substring(line, stations[start], stations[stop]),
                stations[span] - stations[start],
                fitted[span],
                support,
            )
