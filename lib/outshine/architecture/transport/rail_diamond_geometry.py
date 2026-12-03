"""Define crossings and their ballast footprint from running axes."""

from collections import defaultdict
from dataclasses import replace

import shapely
from shapely.ops import substring

from .rail_parameters import BALLAST_WIDTH
from .rail_switch_hardware import plan_switch_hardware, rail_frogs
from .rail_turnouts import (
    STEM_TOLERANCE_M,
    TrackLayout,
    common_switch_stem,
    minimum_switch_stem,
)
from .tram_rails import FLANGEWAY_WIDTH_M, RAIL_HEAD_WIDTH_M, track_strips


def axis_range(axis, area):
    return shapely.line_locate_point(
        axis, shapely.points(shapely.get_coordinates(area))
    )


def ballast_area(axes):
    return shapely.union_all(
        shapely.buffer(axes, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"),
        grid_size=1e-6,
    )


def crossing_span(stock, crossing, recipe):
    axes = (stock, crossing)
    heads = (recipe.gauge_m + RAIL_HEAD_WIDTH_M) / 2
    if rail_frogs(axes, heads) is None:
        return None
    flange = (recipe.gauge_m - FLANGEWAY_WIDTH_M) / 2
    # Include both running rails and the full flangeway through each frog.
    tread = [
        shapely.union_all(track_strips((axis,), heads, RAIL_HEAD_WIDTH_M))
        for axis in axes
    ]
    channels = [
        shapely.union_all(track_strips((axis,), flange, FLANGEWAY_WIDTH_M))
        for axis in axes
    ]
    grooves = (
        tread[0].intersection(channels[1]).union(tread[1].intersection(channels[0]))
    )
    stations = axis_range(crossing, grooves)
    if not len(stations):
        return None
    margin = recipe.sleeper_width_m / 2
    start, stop = stations.min() - margin, stations.max() + margin
    return (
        substring(crossing, start, stop) if 0 < start < stop < crossing.length else None
    )


def _seat_against_turnout(diamond, arm, end, turnout, recipe):
    axis, other = diamond.axes[arm], diamond.axes[1 - arm]
    if end == 0:
        axis = axis.reverse()
    room = common_switch_stem(turnout.main, turnout.branch) - minimum_switch_stem(
        recipe
    )
    if room <= STEM_TOLERANCE_M:
        return None
    lead = substring(turnout.main, 0, room)
    extended = shapely.LineString([*axis.coords, *lead.coords[1:]])
    span = crossing_span(other, extended, recipe)
    if span is None:
        return None
    tip = shapely.Point(span.coords[-1])
    if extended.project(tip) <= axis.length:
        return None
    station = turnout.main.project(tip)
    main = substring(turnout.main, station, turnout.main.length)
    branch = substring(
        turnout.branch, turnout.branch.project(tip), turnout.branch.length
    )
    if not shapely.dwithin(shapely.Point(branch.coords[0]), tip, STEM_TOLERANCE_M):
        return None
    branch = shapely.LineString([main.coords[0], *branch.coords[1:]])
    if common_switch_stem(main, branch) < minimum_switch_stem(recipe):
        return None
    joined = substring(extended, 0, extended.project(tip))
    joined = shapely.LineString([*joined.coords[:-1], main.coords[0]])
    if end == 0:
        joined = joined.reverse()
    axes = list(diamond.axes)
    axes[arm] = joined
    crossing = replace(diamond, axes=tuple(axes))
    switch = replace(turnout, main=main, branch=branch)
    layout = TrackLayout((), (switch,), (crossing,))
    domain = ballast_area(layout.axes)
    if (
        domain.geom_type != "Polygon"
        or plan_switch_hardware(layout, layout.axes, domain, recipe) is None
    ):
        return None
    return crossing, switch


def seat_diamonds_at_turnouts(layout, recipe, *, fixed_terminal):
    starts = defaultdict(list)
    for index, turnout in enumerate(layout.turnouts):
        starts[turnout.main.coords[0]].append(index)
    diamonds, turnouts = list(layout.diamonds), list(layout.turnouts)
    for i, diamond in enumerate(diamonds):
        first, second = diamond.axes
        for arm, end in ((0, 0), (0, -1), (1, 0), (1, -1)):
            terminal = diamond.axes[arm].coords[end]
            candidates = starts.get(terminal, ())
            if terminal == fixed_terminal or len(candidates) != 1:
                continue
            (index,) = candidates
            turnout = turnouts[index]
            if turnout.main.coords[0] != terminal or diamond.members.isdisjoint(
                turnout.members
            ):
                continue
            if (
                crossing_span(first, second, recipe) is not None
                and crossing_span(second, first, recipe) is not None
            ):
                break
            seated = _seat_against_turnout(diamond, arm, end, turnout, recipe)
            if seated is not None:
                diamonds[i], turnouts[index] = seated
                break
    return replace(layout, diamonds=tuple(diamonds), turnouts=tuple(turnouts))
