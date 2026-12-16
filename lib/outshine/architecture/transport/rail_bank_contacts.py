"""Join independently fitted rail along an evidenced course at a bank contact."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.route_sections import PROFILE_SPACING_M, route_sections

from .rail_approaches import RAIL_CONTACT_TOLERANCE_M
from .rail_ballast import RailBallastAnchor
from .rail_design import DEFAULT_RAIL_DESIGN
from .rail_formation_contacts import retain_rail_tail
from .rail_parameters import BALLAST_WIDTH
from .rail_turnouts import TrackLayout
from .shared_rail import fit_rail_bed

TOLERANCE_M = RAIL_CONTACT_TOLERANCE_M
MAXIMUM_CONTACT_GAP_M = DEFAULT_RAIL_DESIGN.track.sleeper_length_m / 2 + 4 * TOLERANCE_M


@dataclass(frozen=True, slots=True)
class _RailEnd:
    index: int
    axis: shapely.LineString

    @property
    def point(self):
        return shapely.Point(self.axis.coords[0])


def _ends(bed, index):
    axes = bed.running_axes or (shapely.LineString(bed.centreline),)
    limits = shapely.union_all(bed.open_ends)
    for axis in axes:
        for inward in (axis, axis.reverse()):
            end = _RailEnd(index, inward)
            if not limits.dwithin(end.point, TOLERANCE_M):
                yield end


def _find_contacts(existing, bank, routes, design_for):
    outer = [
        end for index, (bed, _) in enumerate(existing) for end in _ends(bed, index)
    ]
    inner = [
        end
        for index, (bed, _) in enumerate(bank)
        if not bed.running_axes
        for end in _ends(bed, index)
    ]
    if not outer or not inner:
        return ()
    course_index = shapely.STRtree(routes)
    outer_points = [end.point for end in outer]
    inner_points = [end.point for end in inner]
    first, second = shapely.STRtree(inner_points).query(
        outer_points, "dwithin", MAXIMUM_CONTACT_GAP_M
    )
    matches = []
    for left, right in zip(first, second, strict=True):
        a, b = outer[left], inner[right]
        ab = outer_points[left].distance(inner_points[right])
        if ab <= TOLERANCE_M:
            continue
        probes = tuple(
            substring(end.axis, 0, min(PROFILE_SPACING_M, end.axis.length))
            for end in (a, b)
        )
        choices = []
        for route in course_index.geometries[
            course_index.query(a.point, "dwithin", TOLERANCE_M)
        ]:
            if not route.dwithin(b.point, TOLERANCE_M):
                continue
            starts = np.array([route.project(a.point), route.project(b.point)])
            insides = np.array(
                [route.project(shapely.Point(probe.coords[-1])) for probe in probes]
            )
            travel = starts[1] - starts[0]
            if (
                abs(travel) <= MAXIMUM_CONTACT_GAP_M
                and (insides[0] - starts[0]) * travel < 0
                and (insides[1] - starts[1]) * travel > 0
                and shapely.covers(route.buffer(TOLERANCE_M), probes).all()
            ):
                choices.append(route)
        if len(choices) != 1:
            continue
        course = choices[0]
        gap = substring(course, course.project(a.point), course.project(b.point))
        design = design_for(gap)
        if (
            design is not None
            and existing[a.index][0].gauge_m
            == bank[b.index][0].gauge_m
            == design.track.gauge_m
            and all(
                (side := design_for(probe)) is not None and side.track == design.track
                for probe in probes
            )
        ):
            matches.append((left, right, course, design.track))
    left_counts = np.bincount([a for a, _, _, _ in matches], minlength=len(outer))
    right_counts = np.bincount([b for _, b, _, _ in matches], minlength=len(inner))
    return tuple(
        (outer[a], inner[b], route, recipe)
        for a, b, route, recipe in matches
        if left_counts[a] == right_counts[b] == 1
    )


def _current_axis(end, pair):
    for candidate in _ends(pair[0], end.index):
        if end.point.dwithin(candidate.point, TOLERANCE_M):
            return candidate.axis
    return None


def _tail(pair, axis, run, anchor):
    if run:
        return retain_rail_tail(*pair, substring(axis, run, axis.length), anchor)
    bed, products = pair
    return replace(bed, open_ends=(*bed.open_ends, anchor.section)), products


def _joined_patch(
    left,
    right,
    axes,
    runs,
    course,
    blocked,
    extent,
    height,
    tunnels,
    overpasses,
    recipe,
):
    first, last = tuple(
        axis.interpolate(run) for axis, run in zip(axes, runs, strict=True)
    )
    if not shapely.dwithin(course, (first, last), TOLERANCE_M).all():
        return None
    span = substring(course, course.project(first), course.project(last))
    layout = route_sections(span, BALLAST_WIDTH)
    if layout is None:
        return None
    outline = layout[-1]
    if not extent.covers(outline) or outline.intersection(blocked).area > 1e-6:
        return None
    anchors = (
        RailBallastAnchor(span, shapely.LineString(layout[1][0]), left[0].surface),
        RailBallastAnchor(
            span.reverse(), shapely.LineString(layout[1][-1]), right[0].surface
        ),
    )
    tails = tuple(
        _tail(pair, axis, run, anchor)
        for pair, axis, run, anchor in zip(
            (left, right), axes, runs, anchors, strict=True
        )
    )
    if any(
        tail is None or outline.intersection(tail[0].footprint).area > 1e-6
        for tail in tails
    ):
        return None
    tracks = TrackLayout((span,), ())
    fit = fit_rail_bed(
        outline,
        tracks,
        tracks.axes,
        height,
        tuple(
            t for t in tunnels if outline.intersects(t.footprint.difference(t.openings))
        ),
        tuple(d for d in overpasses if outline.intersects(d.footprint)),
        anchors=anchors,
        recipe=recipe,
    )
    if fit is None:
        return None
    formation, products = fit.product()
    return (*tails, (replace(formation, layout=None), products))


def _windows(axes, shared):
    available = [max(0.0, axis.length - PROFILE_SPACING_M) for axis in axes]
    if shared:
        available[0] = 0.0
    reach = 2 * PROFILE_SPACING_M
    tried = set()
    while True:
        for a, b in ((0.0, reach), (reach, reach)):
            window = (min(a, available[0]), min(b, available[1]))
            if window not in tried:
                yield window
                tried.add(window)
        if reach >= max(available):
            break
        reach *= 2


def join_bank_rail(
    existing, bank, routes, blocked, extent, height, tunnels, overpasses, design_for
):
    contacts = _find_contacts(existing, bank, routes, design_for)
    if not contacts:
        return [*existing, *bank]
    older, added, joins = list(existing), list(bank), []
    for a, b, course, recipe in contacts:
        left, right = older[a.index], added[b.index]
        axes = (_current_axis(a, left), _current_axis(b, right))
        if any(axis is None for axis in axes):
            continue
        occupied = shapely.union_all(
            [
                blocked,
                *(f.footprint for i, (f, _) in enumerate(older) if i != a.index),
                *(f.footprint for i, (f, _) in enumerate(added) if i != b.index),
                *(f.footprint for f, _ in joins),
            ]
        )
        for runs in _windows(axes, bool(left[0].running_axes)):
            fit = _joined_patch(
                left,
                right,
                axes,
                runs,
                course,
                occupied,
                extent,
                height,
                tunnels,
                overpasses,
                recipe,
            )
            if fit is not None:
                older[a.index], added[b.index], bridge = fit
                joins.append(bridge)
                break
    return [*older, *added, *joins]
