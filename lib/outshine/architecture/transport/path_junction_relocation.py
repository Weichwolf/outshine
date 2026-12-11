"""Reconnect a ground path bend outside a proposed ramp."""

from dataclasses import dataclass
from time import monotonic

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    GroundRouteReplacement,
    at_grade_width,
    route_area,
)

from .bridge_walk_relocation import RelocatedWalk
from .bridge_walk_sharing import MAXIMUM_DETOUR_M
from .road_connection import ALIGNMENT_ERROR_M, axis_direction, cubic_road_connection
from .route_class import route_class
from .route_graph import NON_PUBLIC


@dataclass(frozen=True, slots=True)
class _Arm:
    axis: shapely.LineString
    tags: dict
    width: float


def _ground_paths(features, area):
    return tuple(
        _Arm(part, tags, width)
        for name, shape, tags in features
        if name == "transportation"
        and route_class(tags) == "path"
        and (width := at_grade_width(tags)) is not None
        and shape.intersects(area)
        for part in shapely.get_parts(shape)
        if part.geom_type == "LineString" and not part.is_ring and part.intersects(area)
    )


def _movable(arm):
    tags = arm.tags
    return (
        tags.get("id") is not None
        and tags.get("subclass") in {"footway", "pedestrian", "path", "cycleway"}
        and tags.get("access") not in NON_PUBLIC
    )


def _port(arm, node, other_paths):
    reverse = arm.axis.coords[-1] == node
    outward = arm.axis.reverse() if reverse else arm.axis
    reach = min(outward.length, MAXIMUM_DETOUR_M / 2)
    local = substring(outward, 0, reach)
    contacts = local.intersection(other_paths)
    if contacts.length > CONTACT_TOLERANCE_M:
        return None
    points = shapely.get_coordinates(contacts)
    stations = shapely.line_locate_point(outward, shapely.points(points))
    interior = stations[stations > CONTACT_TOLERANCE_M]
    distance = min(reach, interior.min(initial=reach))
    if distance <= arm.width:
        return None
    old = substring(outward, 0, distance)
    return old, axis_direction(outward, distance), reverse


def _reconnect(arms, node, others, blocked, footprint, usable):
    ports = tuple(_port(arm, node, others) for arm in arms)
    if any(port is None for port in ports):
        return None
    (old_a, into_a, _), (old_b, into_b, _) = ports
    endpoints = shapely.MultiPoint([old_a.coords[-1], old_b.coords[-1]])
    terminal_contact = endpoints.buffer(CONTACT_TOLERANCE_M)
    width = max(arm.width for arm in arms)
    chord = cubic_road_connection(
        (old_a.coords[-1], -into_a),
        (old_b.coords[-1], into_b),
        handles=(1 / 3, 1 / 3),
        minimum_radius_m=width,
        error_m=ALIGNMENT_ERROR_M,
    )
    if (
        chord is None
        or chord.length > old_a.length + old_b.length + MAXIMUM_DETOUR_M
        or not chord.intersection(others).difference(terminal_contact).is_empty
    ):
        return None
    bands = route_area(chord, width)
    if bands.intersection(blocked).area > CONTACT_TOLERANCE_M**2 or not usable(bands):
        return None
    cut = chord.length * old_a.length / (old_a.length + old_b.length)
    limits = ((0, cut), (cut, chord.length))
    moved = []
    for i, (arm, (old, _, reversed_arm), (a, b)) in enumerate(
        zip(arms, ports, limits, strict=True)
    ):
        course = substring(chord, a, b)
        if reversed_arm == bool(i):
            course = course.reverse()
        tags = arm.tags.copy()
        for key in ("id", "seam_source_ids"):
            tags.pop(key, None)
        moved.append(
            RelocatedWalk(
                GroundRouteReplacement(arm.tags["id"], old),
                course,
                arm.width,
                bands.difference(footprint),
                course.length - old.length,
                tuple(sorted(tags.items())),
            )
        )
    return tuple(moved)


def relocate_path_junctions(
    features, footprint, ground_area, blocked, usable, deadline
):
    if ground_area.is_empty:
        return
    area = ground_area.buffer(MAXIMUM_DETOUR_M / 2)
    paths = _ground_paths(features, area)
    if len(paths) < 2:
        return
    lookup = shapely.STRtree([arm.axis for arm in paths])
    nodes = {
        xy
        for arm in paths
        if _movable(arm)
        for xy in (arm.axis.coords[0], arm.axis.coords[-1])
        if shapely.covers(ground_area, shapely.Point(xy))
    }
    for node in sorted(nodes):
        if monotonic() >= deadline:
            return
        point = shapely.Point(node)
        attached = lookup.query(point, "dwithin", distance=CONTACT_TOLERANCE_M)
        if len(attached) != 2:
            continue
        arms = tuple(paths[i] for i in sorted(attached))
        if not all(
            _movable(arm) and node in (arm.axis.coords[0], arm.axis.coords[-1])
            for arm in arms
        ):
            continue
        neighbours = lookup.query(point.buffer(MAXIMUM_DETOUR_M / 2), "intersects")
        others = shapely.union_all(
            lookup.geometries[np.setdiff1d(neighbours, attached)]
        )
        moved = _reconnect(
            arms, node, others, blocked.union(footprint), footprint, usable
        )
        if moved:
            yield moved
