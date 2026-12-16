"""Connect consecutive ground diamonds across independent rail formations."""

from dataclasses import replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.route_sections import PROFILE_SPACING_M

from .rail_approaches import RAIL_CONTACT_TOLERANCE_M
from .rail_diamond_geometry import axis_range, ballast_area, crossing_span
from .rail_junction_beds import (
    RailJunctionContact,
    fit_rail_junction_bed,
)
from .rail_parameters import BALLAST_WIDTH
from .rail_turnouts import (
    ALIGNMENT_ALLOWANCE_M,
    TURN_CHORD_ERROR_M,
    TrackLayout,
    track_layout,
)


def _ordinary(formations, recipe):
    axes = []
    for index, (formation, _) in enumerate(formations):
        if formation.deck_hardware or formation.gauge_m != recipe.gauge_m:
            continue
        layout = formation.layout
        if not formation.running_axes:
            axes.append((index, shapely.LineString(formation.centreline)))
        elif layout is not None and layout.ordinary == formation.running_axes:
            axes.extend((index, axis) for axis in layout.ordinary)
    return axes


def _port_tail(branch, ordinary):
    start = shapely.Point(branch.coords[0])
    inward = np.subtract(branch.coords[1], branch.coords[0])
    inward /= np.linalg.norm(inward)
    matches = []
    for index, axis in ordinary:
        for tail in (axis, axis.reverse()):
            if not start.dwithin(
                shapely.Point(tail.coords[0]), RAIL_CONTACT_TOLERANCE_M
            ):
                continue
            direction = np.subtract(tail.coords[1], tail.coords[0])
            room = np.linalg.norm(direction)
            if (
                np.linalg.norm(inward + direction / room) * BALLAST_WIDTH
                > RAIL_CONTACT_TOLERANCE_M
            ):
                continue
            matches.append(
                (index, substring(tail, min(PROFILE_SPACING_M, room / 2), tail.length))
            )
    return matches[0] if len(matches) == 1 else None


def _preserve_ports(axis, ordinary, ends):
    joined = axis
    ports = []
    for reverse in (False, True):
        inward = axis.reverse() if reverse else axis
        point = shapely.Point(inward.coords[0])
        if not ends.dwithin(point, RAIL_CONTACT_TOLERANCE_M):
            continue
        port = _port_tail(inward, ordinary)
        if port is None:
            return None
        index, tail = port
        xy = tail.coords[0]
        coordinates = (*joined.coords, xy) if reverse else (xy, *joined.coords)
        joined = shapely.LineString(coordinates)
        ports.append((index, tail, reverse))
    return joined, tuple(
        RailJunctionContact(index, joined.reverse() if reverse else joined, tail)
        for index, tail, reverse in ports
    )


def _source_arm(arm, members):
    probe = substring(arm, 0, min(PROFILE_SPACING_M, arm.length))
    members = [
        axis for axis in members if axis.buffer(TURN_CHORD_ERROR_M).covers(probe)
    ]
    if len(members) != 1:
        return None
    (axis,) = members
    if axis.project(shapely.Point(probe.coords[-1])) < axis.project(
        shapely.Point(probe.coords[0])
    ):
        return axis.reverse()
    return axis


def _full_crossing(stock, other, members, recipe):
    local = crossing_span(stock, other, recipe)
    if local is not None:
        return local
    coords = list(other.coords)
    for reverse in (False, True):
        arm = other.reverse() if reverse else other
        source = _source_arm(arm, members)
        if source is None:
            continue
        at = source.project(shapely.Point(arm.coords[0]))
        if at > TURN_CHORD_ERROR_M:
            addition = list(substring(source, 0, at).coords)[:-1]
            coords = [*coords, *addition[::-1]] if reverse else [*addition, *coords]
    return crossing_span(stock, shapely.LineString(coords), recipe)


def _shared_lead(shared, other, members, ordinary):
    axis = _source_arm(shared, members)
    if axis is None:
        return None
    start = float(axis_range(axis, ballast_area((other,))).min()) - BALLAST_WIDTH
    at = axis.project(shapely.Point(shared.coords[0]))
    if not 0 < start < axis.length:
        return None
    point = axis.interpolate(start)
    beyond = axis.interpolate(start + PROFILE_SPACING_M)
    choices = []
    for index, stock in ordinary:
        if not stock.dwithin(point, TURN_CHORD_ERROR_M) or stock.boundary.dwithin(
            point, RAIL_CONTACT_TOLERANCE_M
        ):
            continue
        if stock.project(beyond) < stock.project(point):
            stock = stock.reverse()
        station = stock.project(point)
        around = substring(
            stock, max(0.0, station - PROFILE_SPACING_M), station + PROFILE_SPACING_M
        )
        if axis.buffer(TURN_CHORD_ERROR_M).covers(around):
            choices.append((index, stock, station))
    if len(choices) != 1:
        return None
    ((index, stock, station),) = choices
    tail = substring(stock, station, 0)
    if start < at:
        lead = substring(axis, start, at)
        coords = (*lead.coords[1:-1], *shared.coords)
    else:
        cropped = substring(shared, shared.project(point), shared.length)
        coords = cropped.coords[1:]
    joined = shapely.LineString([tail.coords[0], *coords])
    return joined, RailJunctionContact(index, joined, tail)


def _through_parts(first, second):
    joins = [
        (a, b)
        for axis in first.axes
        for a in (axis, axis.reverse())
        for line in second.axes
        for b in (line, line.reverse())
        if a.coords[-1] == b.coords[0]
    ]
    return joins[0] if len(joins) == 1 else None


def _candidate(first, second, fitted, courses, formations, design_for):
    joined = _through_parts(first, second)
    if joined is None:
        return None
    shared, continuation = joined
    other = next(axis for axis in first.axes if not axis.equals(shared))
    older = next(d for d in fitted.layout.diamonds if d.members == second.members)
    split = shapely.Point(continuation.coords[0])
    matches = [axis for axis in older.axes if axis.dwithin(split, TURN_CHORD_ERROR_M)]
    if len(matches) != 1:
        return None
    (arrived,) = matches
    east = arrived
    beyond = shapely.Point(continuation.coords[1])
    if east.project(beyond) < east.project(split):
        east = east.reverse()
    at = east.project(split)
    if not 0 < at < east.length:
        return None
    east = shapely.LineString(
        [split.coords[0], *substring(east, at, east.length).coords[1:]]
    )
    design = design_for(shared)
    if design is None or design.track.gauge_m != fitted.gauge_m:
        return None
    recipe = design.track
    members = [courses[i][1] for i in sorted(first.members)]
    crossing = _full_crossing(shared, other, members, recipe)
    if crossing is None or any(
        (check := design_for(axis)) is None or check.track != recipe
        for axis in (crossing, *fitted.layout.axes)
    ):
        return None
    ordinary = _ordinary(formations, recipe)
    lead = _shared_lead(shared, crossing, members, ordinary)
    if lead is None:
        return None
    west, incoming = lead
    contacts = [incoming]
    diamonds = [replace(first, axes=(crossing, west))]
    ends = shapely.union_all(fitted.open_ends)
    for diamond in fitted.layout.diamonds:
        axes = []
        for original in diamond.axes:
            retained = _preserve_ports(
                east if original is arrived else original, ordinary, ends
            )
            if retained is None:
                return None
            axis, ports = retained
            axes.append(axis)
            contacts.extend(ports)
        diamonds.append(replace(diamond, axes=tuple(axes)))
    return TrackLayout((), (), tuple(diamonds)), contacts, recipe


def _join_one(
    formations,
    courses,
    network,
    seated,
    extent,
    height,
    blocked,
    tunnels,
    overpasses,
    design_for,
):
    for first in network.diamonds:
        if first.members in seated:
            continue
        for second in network.diamonds:
            if second.members not in seated or not first.members & second.members:
                continue
            owner = seated[second.members]
            fitted, _ = formations[owner]
            proposal = _candidate(
                first, second, fitted, courses, formations, design_for
            )
            if proposal is None:
                continue
            layout, contacts, recipe = proposal
            if len({contact.owner for contact in contacts}) != len(contacts):
                continue
            band = shapely.union_all(layout.axes).buffer(TURN_CHORD_ERROR_M)
            retained = {contact.owner for contact in contacts}
            consumed = [owner]
            for i, (f, _) in enumerate(formations):
                if (
                    i == owner
                    or i in retained
                    or f.deck_hardware
                    or f.gauge_m != recipe.gauge_m
                    or (
                        f.layout is not None
                        and (f.layout.turnouts or f.layout.diamonds)
                    )
                    or len(f.running_axes) > 1
                ):
                    continue
                (axis,) = f.running_axes or (shapely.LineString(f.centreline),)
                if band.covers(axis):
                    consumed.append(i)
            seated_beds = fit_rail_junction_bed(
                layout,
                formations,
                owner,
                consumed,
                contacts,
                extent,
                blocked,
                height,
                tunnels,
                overpasses,
                recipe,
            )
            if seated_beds is not None:
                return [
                    bed
                    for i, old in enumerate(formations)
                    for bed in seated_beds.get(i, (old,))
                ]
    return None


def join_linked_diamonds(
    formations,
    courses,
    paths,
    extent,
    height,
    blocked,
    tunnels,
    overpasses,
    design_for,
):
    network = None
    while True:
        seated = {
            diamond.members: i
            for i, (f, _) in enumerate(formations)
            if not f.deck_hardware
            and f.layout
            and not f.layout.turnouts
            and not f.layout.ordinary
            for diamond in f.layout.diamonds
        }
        if not seated:
            return formations
        if network is None:
            network = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=paths)
        joined = _join_one(
            formations,
            courses,
            network,
            seated,
            extent,
            height,
            blocked,
            tunnels,
            overpasses,
            design_for,
        )
        if joined is None:
            return formations
        formations = joined
