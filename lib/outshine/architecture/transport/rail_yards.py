"""Select and simplify cramped ground siding throats before fitting their rails."""

from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import combinations, pairwise

import numpy as np
import shapely
from shapely.ops import substring

from .rail_parameters import BALLAST_WIDTH
from .rail_switch_hardware import DEFAULT_RECIPE
from .rail_turnouts import ALIGNMENT_ALLOWANCE_M, STEM_TOLERANCE_M
from .route_tiles import WORLD_CELLS

SIDING_SERVICES = frozenset({"siding", "spur", "yard"})
APPROACH_SAMPLE_M = 8 * BALLAST_WIDTH
YARD_REACH_M = 96 * BALLAST_WIDTH
PARALLEL_COSINE = float(np.cos(np.deg2rad(DEFAULT_RECIPE.maximum_turn_deg)))


@dataclass(frozen=True, slots=True)
class YardPlan:
    courses: tuple
    lines: tuple
    turnouts: frozenset

    def turnout_members_in(self, domain):
        members = defaultdict(set)
        for i, (nodes, line) in enumerate(self.courses):
            for end in (0, -1):
                node = nodes[end]
                if node in self.turnouts and domain.covers(
                    shapely.Point(line.coords[end])
                ):
                    members[node].add(i)
        return {frozenset(indices) for indices in members.values()}


@dataclass(frozen=True, slots=True)
class _Arm:
    index: int
    nodes: tuple
    axis: shapely.LineString

    def reversed(self):
        return _Arm(self.index, self.nodes[::-1], self.axis.reverse())

    @property
    def direction(self):
        chord = np.subtract(self.axis.coords[1], self.axis.coords[0])
        return chord / np.linalg.norm(chord)


def _siding_edges(paths):
    services = {}
    for path in paths:
        if path.attributes.kind != "rail":
            continue
        tags = dict(path.attributes.tags)
        optional = (
            tags.get("service") in SIDING_SERVICES
            and tags.get("usage") != "main"
            and "gauge" not in tags
        )
        for first, second in pairwise(path.nodes):
            edge = frozenset((first, second))
            services[edge] = services.get(edge, True) and optional
    return services


def _approaches(arms):
    if min(arm.axis.length for arm in arms) < APPROACH_SAMPLE_M:
        return None
    directions = np.stack([arm.direction for arm in arms])
    probes = [arm.axis.interpolate(APPROACH_SAMPLE_M) for arm in arms]
    facing = directions @ directions.T
    close = [
        (a, b)
        for a, b in combinations(range(4), 2)
        if facing[a, b] > PARALLEL_COSINE
        and probes[a].distance(probes[b]) < DEFAULT_RECIPE.gauge_m
    ]
    if len(close) != 1:
        return None
    pair = close[0]
    exits = tuple(i for i in range(4) if i not in pair)
    if np.max(facing[np.ix_(pair, exits)]) > -PARALLEL_COSINE:
        return None
    stock, lead = sorted(
        pair, key=lambda i: (min(facing[i, exits]), arms[i].nodes[-1].point)
    )
    return arms[stock], arms[lead], tuple(arms[i] for i in exits)


def _split_stock(stock, station):
    xy = np.asarray(stock.axis.coords)
    stations = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(xy, axis=0), axis=1))]
    after = int(np.searchsorted(stations, station))
    low, high = stations[after - 1 : after + 1]
    x, y = stock.nodes[after - 1].point
    a, b = stock.nodes[after].point
    t = (station - low) / (high - low)
    delta = (a - x + WORLD_CELLS // 2) % WORLD_CELLS - WORLD_CELLS // 2
    point = (x + round(t * delta)) % WORLD_CELLS, y + round(t * (b - y))
    node = replace(stock.nodes[0], point=point, cut=None)
    if high - station <= STEM_TOLERANCE_M:
        node = stock.nodes[after]
        station = high
        after += 1
    elif station - low <= STEM_TOLERANCE_M:
        node = stock.nodes[after - 1]
        station = low
    front = substring(stock.axis, 0, station)
    back = substring(stock.axis, station, stock.axis.length)
    return (
        (
            stock.nodes[:after]
            if stock.nodes[after - 1] == node
            else stock.nodes[:after] + (node,),
            front,
        ),
        ((node,) + stock.nodes[after:], back),
        node,
    )


def _relocate(stock, lead, blocked):
    stations = np.arange(
        BALLAST_WIDTH, min(lead.axis.length, YARD_REACH_M), BALLAST_WIDTH
    )
    probes = shapely.line_interpolate_point(lead.axis, stations)
    clear = np.flatnonzero(
        shapely.distance(probes, stock.axis)
        >= BALLAST_WIDTH + DEFAULT_RECIPE.gauge_m / 2
    )
    if not len(clear):
        return None
    index = clear[0]
    anchor = probes[index]
    station = stock.axis.project(anchor) - 9 * BALLAST_WIDTH
    if not APPROACH_SAMPLE_M <= station <= stock.axis.length - BALLAST_WIDTH:
        return None
    front, back, node = _split_stock(stock, station)
    tail = substring(lead.axis, stations[index], lead.axis.length)
    connector = shapely.LineString([front[1].coords[-1], *tail.coords])
    edit = shapely.LineString(connector.coords[:2])
    if not connector.is_simple or edit.buffer(BALLAST_WIDTH / 2).intersects(blocked):
        return None
    stations_on_lead = np.r_[
        0.0, np.cumsum(np.linalg.norm(np.diff(lead.axis.coords, axis=0), axis=1))
    ]
    first = int(np.searchsorted(stations_on_lead, stations[index]))
    return front, back, ((node,) + lead.nodes[first:], connector), node, edit


def _terminal(ends, protected, node):
    return node.cut is None and node not in protected and len(ends[node]) == 1


def _continue_exit(arm, ends, optional, protected):
    if arm.axis.length > 12 * BALLAST_WIDTH:
        return None
    stop = arm.nodes[-1]
    exits = [branch for branch in ends[stop] if branch.index != arm.index]
    if (
        len(exits) != 2
        or stop in protected
        or not all(b.index in optional for b in exits)
    ):
        return None
    inbound = arm.reversed().direction
    through, spur = sorted(
        exits, key=lambda b: (inbound @ b.direction, b.nodes[-1].point)
    )
    if inbound @ through.direction > -PARALLEL_COSINE or not _terminal(
        ends, protected, spur.nodes[-1]
    ):
        return None
    joined = shapely.LineString([*arm.axis.coords, *through.axis.coords[1:]])
    if not joined.is_simple:
        return None
    return (arm.nodes + through.nodes[1:], joined), (
        arm.index,
        through.index,
        spur.index,
    )


def _overrunning_sidelines(exit_axis, courses, tree, ends, optional, protected):
    reach = substring(exit_axis, 0, min(30 * BALLAST_WIDTH, exit_axis.length))
    for i in tree.query(reach, "crosses"):
        nodes, axis = courses[i]
        if i not in optional or not all(
            _terminal(ends, protected, node) for node in (nodes[0], nodes[-1])
        ):
            continue
        hit = axis.intersection(reach)
        if hit.geom_type == "Point" and hit.distance(axis.boundary) <= BALLAST_WIDTH:
            yield i


def _protected_nodes(graph):
    protected = {contact.rail for contact in getattr(graph, "contacts", ())}
    protected.update(
        port.ground for port in (*graph.portals, *getattr(graph, "rail_cut_links", ()))
    )
    if graph.rail_geometry is not None:
        for crossover in graph.rail_geometry.crossovers:
            protected.update(crossover.turnouts)
            protected.update(crossover.crossings)
    return protected


def _overruns(courses, ends, protected, blocked, design_for, tolerance):
    """Trim a loose rail end crossing its stock within the alignment allowance."""
    axes = tuple(line for _, line in courses)
    tree = shapely.STRtree(axes)
    for node, arms in ends.items():
        if node.domain[0] != "rail" or not _terminal(ends, protected, node):
            continue
        lead = arms[0]
        tip = shapely.Point(lead.axis.coords[0])
        near = [
            i for i in tree.query(tip, "dwithin", BALLAST_WIDTH / 2) if i != lead.index
        ]
        if len(near) != 1:
            continue
        i = near[0]
        nodes, line = courses[i]
        if (
            nodes[0].domain != node.domain
            or len(nodes) != len(line.coords)
            or len(lead.nodes) != len(lead.axis.coords)
            or node in nodes
        ):
            continue
        if not line.dwithin(tip, tolerance):
            continue
        hit = line.intersection(shapely.LineString(lead.axis.coords[:2]))
        if (
            hit.geom_type != "Point"
            or hit.is_empty
            or not hit.dwithin(tip, BALLAST_WIDTH)
            or line.boundary.dwithin(hit, BALLAST_WIDTH)
            or blocked.dwithin(hit, BALLAST_WIDTH / 2)
        ):
            continue
        design = design_for(line)
        if (
            design is None
            or design.track != DEFAULT_RECIPE
            or design_for(lead.axis) != design
        ):
            continue
        stock = _Arm(i, tuple(nodes), line)
        front, back, fork = _split_stock(stock, line.project(hit))
        if fork in ends or fork in protected or fork.cut is not None:
            continue
        branch = shapely.LineString([front[1].coords[-1], *lead.axis.coords[1:]])
        if (
            not branch.is_simple
            or branch.length < BALLAST_WIDTH
            or not branch.intersection(line)
            .difference(hit.buffer(STEM_TOLERANCE_M))
            .is_empty
        ):
            continue
        yield stock, lead, front, back, fork, ((fork, *lead.nodes[1:]), branch)


def _overrun_turnouts(courses, lines, ends, protected, blocked, design_for):
    planned = list(courses)
    changed, forks = set(), set()
    for stock, lead, front, back, fork, spur in _overruns(
        courses, ends, protected, blocked, design_for, ALIGNMENT_ALLOWANCE_M
    ):
        i = stock.index
        if lead.index in changed or i in changed or fork in forks:
            continue
        planned[i] = front
        planned.append(back)
        planned[lead.index] = spur
        changed.update((i, lead.index))
        forks.add(fork)
    return YardPlan(tuple(planned), tuple(lines), frozenset(forks)) if forks else None


def _course_ends(courses):
    ends = defaultdict(list)
    for i, (nodes, line) in enumerate(courses):
        arm = _Arm(i, tuple(nodes), line)
        ends[arm.nodes[0]].append(arm)
        ends[arm.nodes[-1]].append(arm.reversed())
    return ends


def siding_ladders(courses, graph, blocked, design_for, extent):
    """Try the whole siding ladder before falling back to adjacent pairs."""
    ends = _course_ends(courses)
    protected = _protected_nodes(graph)
    services = _siding_edges(graph.rail_paths)
    groups = defaultdict(list)
    forks = defaultdict(list)
    for stock, lead, front, back, fork, spur in _overruns(
        courses, ends, protected, blocked, design_for, DEFAULT_RECIPE.gauge_m / 2
    ):
        if (
            extent.covers(shapely.Point(spur[1].coords[0]))
            and services.get(frozenset(lead.nodes[:2]))
            and protected.isdisjoint(lead.nodes)
            and protected.isdisjoint(stock.nodes)
        ):
            groups[stock.index].append((front[1].length, front, back, spur))
            arms = ends[lead.nodes[-1]]
            onward = [arm for arm in arms if arm.index != lead.index]
            if (
                len(onward) == 2
                and extent.covers(shapely.Point(lead.axis.coords[-1]))
                and all(
                    services.get(frozenset(arm.nodes[:2]))
                    and protected.isdisjoint(arm.nodes)
                    and design_for(arm.axis) == design_for(lead.axis)
                    for arm in onward
                )
            ):
                forks[stock.index].extend((arm.nodes, arm.axis) for arm in onward)
    for index, entries in groups.items():
        entries.sort(key=lambda entry: entry[0])
        if len(entries) < 2:
            continue
        exits = forks[index]
        if len(entries) > 2 or exits:
            chain = _ladder_courses(index, entries)
            if chain:
                yield (*chain, *exits)
        for pair in pairwise(entries):
            if chain := _ladder_courses(index, pair):
                yield chain


def _ladder_courses(index, entries):
    _, front, _, first = entries[0]
    courses = [front, first]
    for (station, _, _, spur), (stop, prefix, _, next_spur) in pairwise(entries):
        if stop - station < BALLAST_WIDTH or spur[0][0] == next_spur[0][0]:
            return None
        _, middle, _ = _split_stock(_Arm(index, *prefix), station)
        courses.extend((middle, next_spur))
    return (*courses, entries[-1][2])


def plan_yard_throats(courses, lines, graph, blocked, design_for):
    ends = _course_ends(courses)
    junctions = [
        node
        for node, arms in ends.items()
        if len(arms) == 4 and node.cut is None and node.domain[0] == "rail"
    ]
    protected = _protected_nodes(graph)
    if not junctions:
        return _overrun_turnouts(courses, lines, ends, protected, blocked, design_for)
    services = _siding_edges(graph.rail_paths)
    optional = {
        i
        for i, (nodes, line) in enumerate(courses)
        if protected.isdisjoint(nodes)
        and len(nodes) == len(line.coords)
        and all(services.get(frozenset(edge), False) for edge in pairwise(nodes))
    }
    axes = tuple(line for _, line in courses)
    tree = shapely.STRtree(axes)
    replaced, proposed, turnouts = set(), [], set()
    for node in sorted(junctions, key=lambda node: node.point):
        arms = ends[node]
        if any(arm.index not in optional or arm.index in replaced for arm in arms):
            continue
        choice = _approaches(arms)
        if choice is None:
            continue
        stock, lead, exits = choice
        if any(
            (design := design_for(arm.axis)) is None or design.track != DEFAULT_RECIPE
            for arm in arms
        ):
            continue
        relocation = _relocate(stock, lead, blocked)
        if relocation is None:
            continue
        front, back, branch, fork, edit = relocation
        removed = {stock.index, lead.index}
        added = [front, back, branch]
        for exit_arm in exits:
            continuation = _continue_exit(exit_arm, ends, optional, protected)
            if continuation is None:
                continue
            path, used = continuation
            removed.update(used)
            removed.update(
                _overrunning_sidelines(
                    path[1], courses, tree, ends, optional, protected
                )
            )
            added.append(path)
        if removed & replaced or any(
            i not in removed for i in tree.query(edit, "crosses")
        ):
            continue
        replaced.update(removed)
        proposed.extend(added)
        turnouts.update((node, fork))

    if not proposed:
        return _overrun_turnouts(courses, lines, ends, protected, blocked, design_for)
    removed_axes = [axes[i] for i in sorted(replaced)]
    band = shapely.union_all(removed_axes).buffer(STEM_TOLERANCE_M)
    selected_lines = []
    for line in lines:
        if line.intersection(band).length > BALLAST_WIDTH:
            selected_lines.extend(
                part
                for part in shapely.get_parts(line.difference(band))
                if part.geom_type == "LineString" and part.length >= BALLAST_WIDTH
            )
        else:
            selected_lines.append(line)
    selected_lines.extend(line for _, line in proposed)
    proposed.extend(course for i, course in enumerate(courses) if i not in replaced)
    return YardPlan(tuple(proposed), tuple(selected_lines), frozenset(turnouts))
