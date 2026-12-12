"""Recover rail geometry contacts from tagged routes and uncertain source ends."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from math import hypot

import numpy as np
import shapely
from shapely.ops import substring

from .route_geometry import insert_route_nodes, route_axis

_ALIGNED = 0.95
BRANCH_SERVICES = frozenset({"yard", "siding", "spur"})


@dataclass(frozen=True, slots=True)
class RailCrossover:
    source: tuple
    turnouts: tuple
    crossings: tuple


@dataclass(frozen=True, slots=True)
class RailGeometry:
    paths: tuple
    crossovers: tuple[RailCrossover, ...]
    terminal_joins: tuple = ()


@dataclass(frozen=True, slots=True)
class _Contact:
    hosts: frozenset[int]
    point: shapely.Point
    station: float


def _direction(line, station, step):
    ends = shapely.get_coordinates(
        shapely.line_interpolate_point(line, [max(station - step, 0), station + step])
    )
    direction = ends[1] - ends[0]
    return direction / np.linalg.norm(direction)


def _terminal(axis, side, cell, hosts, cells, tree, maximum):
    end = shapely.Point(axis.coords[side])
    terminal = 0.0 if side == 0 else axis.length
    tangent = _direction(axis, terminal, cell)
    adjacent = shapely.Point(axis.coords[1 if side == 0 else -2])
    reach = min(end.distance(adjacent), axis.length / 2)
    choices = []
    for index in tree.query(end, "dwithin", maximum):
        host = tree.geometries[index]
        owner = hosts[index]
        uncertainty = hypot(cell, cell) / 2 + hypot(cells[owner], cells[owner]) / 2
        if host.distance(end) > uncertainty:
            continue
        hits = axis.intersection(host)
        if not hits.is_empty and hits.geom_type != "Point":
            continue
        contact = host.interpolate(host.project(end)) if hits.is_empty else hits
        station = host.project(contact)
        if not uncertainty < station < host.length - uncertainty:
            continue
        direction = _direction(host, station, cells[owner])
        if abs(float(tangent @ direction)) < _ALIGNED:
            continue
        if hits.is_empty:
            choices.append(_Contact(frozenset({index}), contact, terminal))
            continue
        if host.boundary.distance(contact) <= uncertainty:
            continue
        at = axis.project(contact)
        trim = abs(at - terminal)
        sine = abs(tangent[0] * direction[1] - tangent[1] * direction[0])
        if sine > 0 and trim < reach and trim * sine <= uncertainty:
            choices.append(_Contact(frozenset({index}), contact, at))
    return choices[0] if len(choices) == 1 else None


def _trace(axis, cell, hosts, cells, tree, maximum, known):
    first = known[0] or _terminal(axis, 0, cell, hosts, cells, tree, maximum)
    last = known[1] or _terminal(axis, -1, cell, hosts, cells, tree, maximum)
    if first is None or last is None:
        return None
    if first.hosts & last.hosts or not (first.hosts or last.hosts):
        return None
    if last.station - first.station < 2 * cell:
        return None
    trimmed = substring(axis, first.station, last.station)
    line = shapely.LineString(
        [first.point.coords[0], *trimmed.coords[1:-1], last.point.coords[0]]
    )
    if not line.is_simple:
        return None
    terminals = {host: end.point for end in (first, last) for host in end.hosts}
    crossings = []
    for index in tree.query(line, "intersects"):
        rail = tree.geometries[index]
        hits = line.intersection(rail)
        if index in terminals:
            if not hits.difference(terminals[index].buffer(1)).is_empty:
                return None
        elif (
            hits.geom_type == "Point"
            and line.crosses(rail)
            and min(line.boundary.distance(hits), rail.boundary.distance(hits)) > cell
        ):
            crossings.append(_Contact(frozenset({index}), hits, line.project(hits)))
        else:
            return None
    stations = sorted([0.0, line.length, *(x.station for x in crossings)])
    if np.min(np.diff(stations)) < cell:
        return None
    return line, first, last, sorted(crossings, key=lambda contact: contact.station)


def _derived_node(template, point):
    return replace(template, point=tuple(round(c) for c in point))


def _branch_ends(path, cell, axis, hosts, cells, tree, maximum, incidence, protected):
    for side, station in ((0, 0.0), (-1, axis.length)):
        end = path.nodes[side]
        if end.cut is not None or end in protected or len(incidence[end]) != 1:
            continue
        contact = _terminal(axis, side, cell, hosts, cells, tree, maximum)
        if contact is not None:
            yield side, station, contact


def _rail_axes(paths, cells, stock):
    by_domain = defaultdict(list)
    for i in stock:
        if (axis := route_axis(paths[i])) is not None:
            by_domain[paths[i].attributes.domain].append((i, axis))
    return {
        domain: (
            ids,
            {owner: index for index, owner in enumerate(ids)},
            shapely.STRtree(lines),
            max(cells[i] for i in ids),
        )
        for domain, entries in by_domain.items()
        for ids, lines in [zip(*entries, strict=True)]
    }


def _rail_incidence(paths, ground):
    incidence = defaultdict(set)
    for i in ground:
        for node in paths[i].nodes:
            incidence[node].add(i)
    return incidence


def _yard_fork_contacts(paths, cells, ground, stock, branches, protected):
    bundles = Counter((paths[i].source, paths[i].attributes.domain) for i in branches)
    eligible = [
        i
        for i in sorted(branches)
        if bundles[paths[i].source, paths[i].attributes.domain] > 1
    ]
    if not eligible:
        return paths, ()
    indices = _rail_axes(paths, cells, stock)
    incidence = _rail_incidence(paths, ground)
    changes = {}
    for i in eligible:
        path = paths[i]
        domain = path.attributes.domain
        if domain not in indices or (axis := route_axis(path)) is None:
            continue
        hosts, _, tree, largest = indices[domain]
        maximum = hypot(1, 1) * (cells[i] + largest) / 2
        choices = []
        for side, station, contact in _branch_ends(
            path, cells[i], axis, hosts, cells, tree, maximum, incidence, protected
        ):
            [host] = contact.hosts
            owner = hosts[host]
            if contact.station != station and owner not in branches:
                continue
            if owner in branches and paths[owner].source != path.source:
                continue
            target = tree.geometries[host]
            end, adjacent = (
                shapely.Point(axis.coords[k]) for k in (side, 1 if side == 0 else -2)
            )
            if target.distance(adjacent) - target.distance(end) < max(
                cells[i], cells[owner]
            ):
                continue
            node = _derived_node(path.nodes[side], contact.point.coords[0])
            if incidence.get(node, set()) - {i, owner}:
                continue
            choices.append((owner, target.project(contact.point), side, node))
        if not any(owner in branches for owner, *_ in choices):
            continue
        nodes = list(path.nodes)
        for _, _, side, node in choices:
            nodes[side] = node
        revised = replace(path, nodes=tuple(nodes))
        if route_axis(revised) is not None:
            changes[i] = (choices, revised)
    claims = Counter(node for choices, _ in changes.values() for *_, node in choices)
    additions, joins = defaultdict(list), []
    for i, (choices, revised) in changes.items():
        if any(owner in changes or claims[node] != 1 for owner, _, _, node in choices):
            continue
        paths[i] = revised
        for owner, station, _, node in choices:
            additions[owner].append((station, node))
            joins.append(node)
    for owner, nodes in additions.items():
        paths[owner] = insert_route_nodes(paths[owner], route_axis(paths[owner]), nodes)
    return paths, tuple(joins)


def recover_rail_geometry(paths, cells, structure_joints=(), *, protected_ends=()):
    ground = [
        i
        for i, path in enumerate(paths)
        if path.attributes.kind == "rail"
        and path.attributes.domain[1:] == (0, "", "", False)
    ]
    crossovers = [
        i for i in ground if ("service", "crossover") in paths[i].attributes.tags
    ]
    branches = {
        i
        for i in ground
        if any(
            key == "service" and value in BRANCH_SERVICES
            for key, value in paths[i].attributes.tags
        )
    }
    if not crossovers and not branches:
        return None
    crossover_set = set(crossovers)
    stock = [i for i in ground if i not in crossover_set]
    indices = _rail_axes(paths, cells, stock)
    incidence = _rail_incidence(paths, ground)
    candidates = []
    for i in crossovers:
        path = paths[i]
        start, end = path.nodes[0], path.nodes[-1]
        if start.cut is not None or end.cut is not None:
            continue
        neighbours = tuple(incidence[n] - {i} for n in (start, end))
        domain = path.attributes.domain
        if domain not in indices or (axis := route_axis(path)) is None:
            continue
        hosts, lookup, tree, largest = indices[domain]
        if any(n - lookup.keys() for n in neighbours):
            continue
        known = tuple(
            _Contact(
                frozenset(lookup[owner] for owner in owners),
                shapely.Point(node.point),
                station,
            )
            if owners or node in structure_joints
            else None
            for owners, node, station in zip(
                neighbours, (start, end), (0.0, axis.length), strict=True
            )
        )
        maximum = hypot(1, 1) * (cells[i] + largest) / 2
        result = _trace(axis, cells[i], hosts, cells, tree, maximum, known)
        if result is None:
            continue
        line, first, last, crossings = result
        connected = bool(neighbours[0] and neighbours[1])
        if connected:
            crossings = [
                hit
                for hit in crossings
                if not (
                    (node := _derived_node(start, hit.point.coords[0])) in path.nodes
                    and node in paths[hosts[next(iter(hit.hosts))]].nodes
                )
            ]
            if not crossings:
                continue

        contacts = (first, *crossings, last)
        nodes = [_derived_node(start, contact.point.coords[0]) for contact in contacts]
        staged = []
        for contact, node in zip(contacts, nodes, strict=True):
            if contact in known:
                continue
            [host] = contact.hosts
            staged.append(
                (hosts[host], tree.geometries[host].project(contact.point), node)
            )
        if any(incidence.get(n, set()) - {i, owner} for owner, _, n in staged):
            continue
        revised = (
            path
            if connected
            else replace(
                path, nodes=tuple(_derived_node(start, p) for p in line.coords)
            )
        )
        revised = insert_route_nodes(
            revised,
            line,
            [(hit.station, n) for hit, n in zip(crossings, nodes[1:-1], strict=True)],
        )
        report = RailCrossover(path.source, (nodes[0], nodes[-1]), tuple(nodes[1:-1]))
        candidates.append((i, line, staged, revised, report))
    crossover_hosts = {
        owner for _, _, staged, _, _ in candidates for owner, _, _ in staged
    }
    crossover_axes = shapely.STRtree([line for _, line, _, _, _ in candidates])
    for i in sorted(branches - crossover_hosts):
        path = paths[i]
        domain = path.attributes.domain
        if domain not in indices or (axis := route_axis(path)) is None:
            continue
        hosts, _, tree, largest = indices[domain]
        maximum = hypot(1, 1) * (cells[i] + largest) / 2
        ends = [
            (side, contact)
            for side, station, contact in _branch_ends(
                path,
                cells[i],
                axis,
                hosts,
                cells,
                tree,
                maximum,
                incidence,
                protected_ends,
            )
            if contact.station != station
        ]
        if len(ends) != 1:
            continue
        ((side, contact),) = ends
        [host] = contact.hosts
        owner = hosts[host]
        if owner in branches:
            continue
        node = _derived_node(path.nodes[side], contact.point.coords[0])
        if incidence.get(node, set()) - {i, owner}:
            continue
        nodes = list(path.nodes)
        nodes[side] = node
        revised = replace(path, nodes=tuple(nodes))
        if (line := route_axis(revised)) is not None and not crossover_axes.query(
            line, "intersects"
        ).size:
            staged = [(owner, tree.geometries[host].project(contact.point), node)]
            candidates.append((i, line, staged, revised, node))
    claims = Counter(n for _, _, staged, _, _ in candidates for _, _, n in staged)
    conflicts = set()
    if candidates:
        lines = [line for _, line, _, _, _ in candidates]
        left, right = shapely.STRtree(lines).query(lines, "intersects")
        conflicts.update(left[left != right])
    geometry = list(paths)
    additions = defaultdict(list)
    reports, terminal_joins = [], []
    for index, (i, _, staged, revised, report) in enumerate(candidates):
        if index in conflicts or any(claims[n] != 1 for _, _, n in staged):
            continue
        for owner, station, n in staged:
            additions[owner].append((station, n))
        geometry[i] = revised
        reports_for_type = (
            reports if isinstance(report, RailCrossover) else terminal_joins
        )
        reports_for_type.append(report)
    for owner, nodes in additions.items():
        geometry[owner] = insert_route_nodes(
            paths[owner], route_axis(paths[owner]), nodes
        )
    geometry, forks = _yard_fork_contacts(
        geometry, cells, ground, stock, branches, protected_ends
    )
    terminal_joins.extend(forks)
    if not reports and not terminal_joins:
        return None
    return RailGeometry(tuple(geometry), tuple(reports), tuple(terminal_joins))
