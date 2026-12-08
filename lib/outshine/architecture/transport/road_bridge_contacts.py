"""Recover bridge ramp joins within vector tile quantization."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from math import sqrt
from typing import TYPE_CHECKING

import numpy as np
import shapely

from .route_geometry import insert_route_nodes, route_axis
from .route_tiles import opposing_spokes

if TYPE_CHECKING:
    from .route_graph import RouteNode, RoutePath


@dataclass(frozen=True, slots=True)
class RoadBridgeJoin:
    ramp_source: tuple
    road_source: tuple
    original: RouteNode
    contact: RouteNode


@dataclass(frozen=True, slots=True)
class RoadBridgeGeometry:
    paths: tuple[RoutePath, ...]
    joins: tuple[RoadBridgeJoin, ...]


def _motor_bridge(path):
    family, level, role, floor, indoor = path.attributes.domain
    return (
        family == "land"
        and level is not None
        and level > 0
        and role == "bridge"
        and not (floor or indoor)
        and "motor" in path.attributes.public_modes
    )


def _ramp(path):
    return dict(path.attributes.tags).get("ramp") in (1, "1", "yes", "true")


def _bridge_continuations(paths):
    """Carry a confirmed deck domain across an untagged section between decks."""
    candidates = {
        i
        for i, path in enumerate(paths)
        if (domain := path.attributes.domain)[0] == "land"
        and domain[1] is not None
        and domain[1] > 0
        and domain[2:] == ("", "", False)
        and "motor" in path.attributes.public_modes
        and len(path.nodes) > 1
        and path.nodes[0] != path.nodes[-1]
        and path.nodes[0].cut is None
        and path.nodes[-1].cut is None
    }
    if not candidates:
        return paths
    points = {
        (node.point, node.domain[1]) for i in candidates for node in paths[i].nodes
    }
    incidence = defaultdict(list)
    for i, path in enumerate(paths):
        if "motor" not in path.attributes.public_modes:
            continue
        for at, node in enumerate(path.nodes):
            key = (node.point, node.domain[1])
            if node.cut is None and key in points:
                incidence[key].append((i, at))

    def joins_bridge(i, end):
        path = paths[i]
        node = path.nodes[end]
        peers = incidence[node.point, node.domain[1]]
        if len(peers) != 2:
            return False
        match = [(j, at) for j, at in peers if j != i]
        if len(match) != 1:
            return False
        ((j, at),) = match
        other = paths[j]
        if (
            not _motor_bridge(other)
            or other.attributes.kind != path.attributes.kind
            or at not in (0, len(other.nodes) - 1)
            or len(other.nodes) < 2
        ):
            return False
        direction = 1 if end == 0 else -1
        opposite = 1 if at == 0 else -1
        near = path.nodes[end + direction].point
        far = other.nodes[at + opposite].point
        return opposing_spokes(node.point, near, far) and all(
            ("motor" in path.attributes.modes_in(sign * direction))
            == ("motor" in other.attributes.modes_in(-sign * opposite))
            for sign in (-1, 1)
        )

    revised = None
    for i in sorted(candidates):
        path = paths[i]
        if any(
            len(incidence[node.point, node.domain[1]]) != 1 for node in path.nodes[1:-1]
        ) or not (joins_bridge(i, 0) and joins_bridge(i, -1)):
            continue
        if revised is None:
            revised = list(paths)
        domain = ("land", path.attributes.domain[1], "bridge", "", False)
        revised[i] = replace(
            path,
            attributes=replace(path.attributes, domain=domain),
            nodes=tuple(replace(node, domain=domain) for node in path.nodes),
        )
    return tuple(revised) if revised is not None else paths


def _terminal_join(axis, end, reach, receiver_ids, cells, index, largest):
    xy = np.asarray(axis.coords)
    point = xy[end]
    direction = point - xy[1 if end == 0 else -2]
    length = np.linalg.norm(direction)
    if length == 0:
        return None
    direction /= length
    choices = []
    for slot in index.query(
        shapely.Point(point), "dwithin", (reach + largest) / sqrt(2)
    ):
        receiver = receiver_ids[slot]
        line = index.geometries[slot]
        tolerance = (reach + cells[receiver]) / sqrt(2)
        contact = shapely.LineString(
            [point, point + tolerance * direction]
        ).intersection(line)
        if contact.geom_type != "Point" or contact.is_empty:
            continue
        station = line.project(contact)
        if not tolerance < station < line.length - tolerance:
            continue
        existing = line.intersection(axis)
        if not existing.is_empty and not existing.equals(contact):
            continue
        choices.append((receiver, station, contact))
    return choices[0] if len(choices) == 1 else None


def recover_road_bridge_joins(paths, cells, protected):
    original = paths
    paths = _bridge_continuations(paths)
    bridges = [i for i, path in enumerate(paths) if _motor_bridge(path)]
    ramps = {i for i in bridges if _ramp(paths[i])}
    if not ramps:
        return RoadBridgeGeometry(paths, ()) if paths is not original else None
    incidence = Counter(
        node.point
        for path in paths
        if "motor" in path.attributes.public_modes
        for node in path.nodes
    )
    compatible = defaultdict(list)
    ramp_groups = {
        (paths[i].attributes.domain, paths[i].attributes.kind) for i in ramps
    }
    for i in bridges:
        path = paths[i]
        key = path.attributes.domain, path.attributes.kind
        if (
            i not in ramps
            and key in ramp_groups
            and (axis := route_axis(path)) is not None
        ):
            compatible[key].append((i, axis))
    indices = {
        group: (ids, shapely.STRtree(axes), max(cells[i] for i in ids))
        for group, entries in compatible.items()
        for ids, axes in [zip(*entries, strict=True)]
    }
    candidates = []
    for i in sorted(ramps):
        path = paths[i]
        index = indices.get((path.attributes.domain, path.attributes.kind))
        axis = route_axis(path)
        if index is None or axis is None:
            continue
        ids, tree, largest = index
        for end in (0, -1):
            node = path.nodes[end]
            if node.cut is not None or node in protected or incidence[node.point] != 1:
                continue
            match = _terminal_join(axis, end, cells[i], ids, cells, tree, largest)
            if match is None:
                continue
            receiver, station, point = match
            target = replace(
                node, point=tuple(round(value) for value in point.coords[0])
            )
            if incidence[target.point] and target not in paths[receiver].nodes:
                continue
            candidates.append((i, end, receiver, station, target))
    geometry = _joined_paths(paths, indices, candidates)
    if geometry is None and paths is not original:
        return RoadBridgeGeometry(paths, ())
    return geometry


def _joined_paths(paths, indices, candidates):
    if not candidates:
        return None
    claims = Counter(contact for _, _, _, _, contact in candidates)
    resolved = list(paths)
    additions = defaultdict(list)
    joins = []
    for ramp, end, road, station, contact in candidates:
        if claims[contact] != 1:
            continue
        path = resolved[ramp]
        revised = list(path.nodes)
        original = revised[end]
        revised[end] = contact
        resolved[ramp] = replace(path, nodes=tuple(revised))
        additions[road].append((station, contact))
        joins.append(RoadBridgeJoin(path.source, paths[road].source, original, contact))
    if not joins:
        return None
    for road, contacts in additions.items():
        path = paths[road]
        ids, tree, _ = indices[path.attributes.domain, path.attributes.kind]
        resolved[road] = insert_route_nodes(
            path, tree.geometries[ids.index(road)], contacts
        )
    return RoadBridgeGeometry(tuple(resolved), tuple(joins))
