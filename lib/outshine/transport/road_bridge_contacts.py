"""Recover bridge ramp joins within vector tile quantization."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from math import sqrt
from typing import TYPE_CHECKING

import numpy as np
import shapely

from .route_geometry import insert_route_nodes, route_axis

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
    bridges = [i for i, path in enumerate(paths) if _motor_bridge(path)]
    ramps = {i for i in bridges if _ramp(paths[i])}
    if not ramps:
        return None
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
    return _joined_paths(paths, indices, candidates)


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
