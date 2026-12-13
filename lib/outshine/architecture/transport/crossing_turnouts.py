"""Retain mapped branches on rail corridors fitted through road crossings."""

import numpy as np
import shapely
from shapely.ops import substring

from .crossing_corridors import crossing_windows
from .rail_hardware import RailRecipe
from .rail_parameters import BALLAST_WIDTH
from .rail_turnouts import (
    ALIGNMENT_ALLOWANCE_M,
    TrackLayout,
    Turnout,
    common_switch_stem,
    course_ends,
    join_track_axes,
    minimum_switch_stem,
    round_exit_bends,
)
from .rail_vehicle import passenger_path_clear


def mapped_forks(courses, extent, design_for, recipe):
    for node, arms in course_ends(courses).items():
        if len(arms) != 3 or node.domain != ("rail", 0, "", "", False):
            continue
        legs = tuple(
            courses[i][1].reverse() if side else courses[i][1] for i, side in arms
        )
        point = shapely.Point(legs[0].coords[0])
        if not extent.contains(point):
            continue
        if all(
            (d := design_for(line)) is not None and d.track == recipe for line in legs
        ):
            yield point, tuple(i for i, _ in arms), legs


def _divergence(main, pivot, leg, extent, recipe, extend, protected, prefix=None):
    at = main.project(pivot)
    if min(at, main.length - at) < minimum_switch_stem(recipe):
        return
    incoming = substring(main, at, 0)
    if incoming.geom_type != "LineString":
        return
    stem = np.asarray(incoming.coords)
    vector = np.subtract(leg.coords[1], leg.coords[0])
    tangent = stem[0] - stem[1]
    if vector @ tangent < np.linalg.norm(tangent) * np.linalg.norm(vector) * np.cos(
        np.deg2rad(recipe.maximum_turn_deg)
    ):
        return
    if extent.covers(leg):
        leg = extend(leg, leg.length + extent.length / 2)
    if extent.covers(leg):
        return
    for branch in _joined_branches(main, stem, leg, extent, recipe):
        if _exit_clear(branch, prefix, protected):
            yield branch
            continue
        # Keep the common stem fixed. Only the unused exit can move.
        rounded = round_exit_bends(leg, BALLAST_WIDTH)
        if rounded is leg:
            continue
        for alternative in _joined_branches(main, stem, rounded, extent, recipe):
            if _exit_clear(alternative, prefix, protected):
                yield alternative


def _exit_clear(branch, prefix, protected):
    if prefix is not None:
        branch = shapely.LineString([*prefix.coords, *branch.coords[1:]])
    return passenger_path_clear(branch, protected)


def _joined_branches(main, stem, leg, extent, recipe):
    joined = join_track_axes(stem, np.asarray(leg.coords), ALIGNMENT_ALLOWANCE_M)
    if joined is None:
        return
    for part in shapely.get_parts(joined[0].intersection(extent)):
        if part.geom_type != "LineString" or part.coords[0] != main.coords[0]:
            continue
        if main.distance(shapely.Point(part.coords[-1])) < 2 * recipe.sleeper_length_m:
            continue
        if common_switch_stem(main, part) >= minimum_switch_stem(recipe):
            yield part


def mapped_layouts(through, previous, forks, inner, recipe, extend, protected):
    for point, members, legs in forks:
        if not through.dwithin(point, ALIGNMENT_ALLOWANCE_M):
            continue
        # The unused leg must leave a pair of mapped arms already followed
        # by the fitted route. Do not invent a junction from proximity.
        samples = [
            leg.interpolate(min(leg.length, recipe.sleeper_length_m * 3))
            for leg in legs
        ]
        unused = [
            leg
            for leg, sample in zip(legs, samples, strict=True)
            if not through.dwithin(sample, ALIGNMENT_ALLOWANCE_M)
        ]
        if len(unused) != 1:
            continue
        if previous is None:
            for axis in (through, through.reverse()):
                for branch in _divergence(
                    axis, point, unused[0], inner, recipe, extend, protected
                ):
                    yield TrackLayout((), (Turnout(members, axis, branch),)), branch
            continue
        (first,) = previous.turnouts
        entry = common_switch_stem(first.main, first.branch)
        at = first.main.project(point)
        if at - entry < 2 * minimum_switch_stem(recipe):
            continue
        # Adjacent switches meet on a tangent, away from the blades.
        cut = (entry + at) / 2
        prefix = substring(first.main, 0, cut)
        if (
            first.branch.distance(shapely.Point(prefix.coords[-1]))
            < recipe.sleeper_length_m
        ):
            continue
        rest = substring(first.main, cut, first.main.length)
        for branch in _divergence(
            rest, point, unused[0], inner, recipe, extend, protected, prefix
        ):
            yield (
                TrackLayout(
                    (),
                    (
                        Turnout(first.members, prefix, first.branch),
                        Turnout(members, rest, branch),
                    ),
                ),
                branch,
            )


def branch_footprint(path, shared, protected, paving, routes, reach, gap):
    """Keep the sleeper envelope clear and trim only the outer ballast shoulder."""
    area = path.buffer(BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre")
    if area.geom_type != "Polygon" or area.distance(protected) < gap:
        return None
    new_paving = area.difference(shared, grid_size=1e-6).intersection(
        paving, grid_size=1e-6
    )
    if new_paving.is_empty:
        return area
    windows = shapely.union_all(list(crossing_windows(path, routes, reach)))
    fringe = new_paving.difference(windows)
    if path.dwithin(fringe, RailRecipe().sleeper_length_m / 2 + gap):
        return None
    area = area.difference(fringe.buffer(gap))
    return area if area.geom_type == "Polygon" else None


def shared_approach(main, clipped, contact, recipe):
    """Divert from the clear stem and rejoin the clipped leg before the road."""
    at = main.project(shapely.Point(clipped.coords[0]))
    reach = clipped.project(contact)
    if at <= minimum_switch_stem(recipe) or reach <= BALLAST_WIDTH:
        return None
    stem = substring(main, 0, at)
    tail = substring(clipped, reach / 2, clipped.length)
    # Round just the connector so the stem and the road contact stay fixed.
    link = shapely.LineString([*stem.coords[-2:], *tail.coords[:2]])
    branch = shapely.LineString(
        [*stem.coords[:-2], *round_exit_bends(link, 0).coords, *tail.coords[2:]]
    )
    if not branch.is_simple or not branch.dwithin(contact, 1e-6):
        return None
    if common_switch_stem(main, branch) < minimum_switch_stem(recipe):
        return None
    return branch
