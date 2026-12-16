"""Fit connected footbridges over already fitted ground railway corridors."""

from collections import defaultdict
from heapq import heappop, heappush
from itertools import pairwise, product
from math import ceil, dist

import numpy as np
import shapely
from shapely.ops import substring

from .deck_clearance import LOWER_CLEARANCE
from .pedestrian_overpasses import (
    CORRIDOR_MARGIN_M,
    DECK_DEPTH_M,
    MAX_SUPPORT_SPAN_M,
    WIDTH_M,
    PedestrianOverpass,
    walking_deck_footprint,
    walking_deck_supports,
)
from .rail_hardware import RAIL_TOP_ABOVE_BED
from .route_class import route_storey
from .route_graph import NON_PUBLIC
from .stairs import fit_stairway_with_rest

LANDING_LENGTH_M = 1.5
RISERS_PER_FLIGHT = 17
CONTACT_REACH_M = MAX_SUPPORT_SPAN_M
OVERLAY_GRID_M = 1e-6
MINIMUM_STAIR_RISE_M = 0.10


def _walking_lines(features):
    for name, geometry, tags in features:
        if (
            name != "transportation"
            or tags.get("class") != "path"
            or tags.get("subclass") not in {"footway", "pedestrian", "path", "steps"}
            or any(route_storey(tags))
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
        ):
            continue
        role = tags.get("brunnel", "")
        layer = tags.get("layer", 1 if role == "bridge" else 0)
        if not ((role == "bridge" and layer == 1) or (not role and not layer)):
            continue
        for line in shapely.get_parts(geometry):
            if line.geom_type == "LineString" and not line.is_empty:
                clean = shapely.set_precision(line, OVERLAY_GRID_M)
                if clean.is_simple and not clean.is_ring and not clean.is_empty:
                    yield clean, layer


def _links(lines, extent):
    result = defaultdict(set)
    for line in lines:
        for a, b in pairwise(line.coords):
            if (
                a != b
                and extent.covers(shapely.Point(a))
                and extent.covers(shapely.Point(b))
            ):
                result[a].add(b)
                result[b].add(a)
    return result


def _walk_to_ground(start, avoid, elevated, ground):
    queue = [(0.0, (start,))]
    visited = set(avoid)
    while queue:
        distance, walk = heappop(queue)
        here = walk[-1]
        if here in visited:
            continue
        if here in ground:
            return walk
        visited.add(here)
        for there in elevated[here] - visited:
            step = distance + dist(here, there)
            if step <= CONTACT_REACH_M:
                heappush(queue, (step, (*walk, there)))
    return None


def _outer_lead(walk, ground):
    start, next_point = walk[:2]
    direction = np.subtract(start, next_point)
    length = np.linalg.norm(direction)
    candidates = []
    for end in ground[start]:
        chord = np.subtract(end, start)
        span = np.linalg.norm(chord)
        if span > 0 and (chord @ direction) / (span * length) >= 0.707:
            candidates.append((span, end))
    if not candidates:
        return start
    span, end = max(candidates)
    if span > CONTACT_REACH_M:
        return start
    return end


def _joined_walk(guide, elevated, ground):
    nodes = tuple(guide.coords)
    ends = [
        _walk_to_ground(axis[0], axis[1:], elevated, ground)
        for axis in (nodes, nodes[::-1])
    ]
    if any(end is None for end in ends):
        return None
    left, right = ends
    walk = (*left[::-1], *nodes[1:], *right[1:])
    if walk[0] == walk[-1]:
        return None
    return walk


def _crest(rails, volumes, band, height):
    heads = []
    for rail in rails:
        if not rail.footprint.intersects(band):
            continue
        mesh = rail.surface.mesh
        triangles = mesh.vertices[mesh.triangles]
        hit = shapely.intersects(shapely.polygons(triangles[:, :, :2]), band)
        if hit.any():
            heads.append(float(triangles[hit, :, 2].max()) + RAIL_TOP_ABOVE_BED)
    if not heads:
        return None
    high = max(heads) + LOWER_CLEARANCE["rail"]
    for volume in volumes:
        if volume.footprint.intersects(band):
            high = max(high, volume.top)
    ground = height(shapely.get_coordinates(band))
    if not np.isfinite(ground).all():
        return None
    return max(high, ground.max()) + DECK_DEPTH_M + CORRIDOR_MARGIN_M


def _stair_runs(rise):
    if rise < MINIMUM_STAIR_RISE_M:
        return ()
    minimum = ceil(rise / 0.20)
    preferred = ceil(rise / 0.16)
    rests = (
        max(1 + int(preferred > RISERS_PER_FLIGHT), ceil(minimum / RISERS_PER_FLIGHT))
        - 1
    )
    rest_length = rests * LANDING_LENGTH_M
    short = minimum * 0.27 + rest_length + WIDTH_M
    long = preferred * 0.31 + rest_length + WIDTH_M
    return long, short, (long + short) / 2


def _fit_bridge(
    owned, axis, protected, height, forbidden, rail_space, clearance, extent
):
    bottom = height(np.asarray(axis.coords)[[0, -1]])
    if not np.isfinite(bottom).all():
        return None
    for west, east in product(*(_stair_runs(clearance - level) for level in bottom)):
        if axis.length - west - east <= 2 * WIDTH_M:
            continue
        walk = substring(axis, west, axis.length - east)
        flights = (
            substring(axis, 0, west),
            substring(axis, axis.length, axis.length - east),
        )
        footprint = walking_deck_footprint(walk, flights)
        if (
            footprint is None
            or footprint.intersection(protected).area > OVERLAY_GRID_M
            or not extent.covers(footprint)
        ):
            continue
        stairs = tuple(
            fit_stairway_with_rest(
                flight,
                WIDTH_M,
                floor,
                clearance,
                "sidewalk",
                rest_depth=LANDING_LENGTH_M,
                max_risers=RISERS_PER_FLIGHT,
            )
            for flight, floor in zip(flights, bottom, strict=True)
        )
        if any(
            stair is None
            or not extent.covers(stair.footprint)
            or stair.footprint.intersection(forbidden).area > OVERLAY_GRID_M
            for stair in stairs
        ):
            continue
        piers = walking_deck_supports(walk, footprint, forbidden)
        if not piers:
            continue
        return PedestrianOverpass(
            footprint,
            clearance,
            1,
            "sidewalk",
            owned,
            (),
            stairs,
            footprint.intersection(rail_space),
            piers,
            replaced_walk=owned,
        )
    return None


def plan_connected_rail_footbridges(
    features, extent, rails, volumes, height, reserved, *, platforms=(), fixed=()
):
    if not rails:
        return ()
    lines = tuple(_walking_lines(features))
    bridges = tuple(line for line, layer in lines if layer > 0)
    if not bridges:
        return ()
    ground = _links((line for line, layer in lines if layer == 0), extent)
    elevated = _links(bridges, extent)
    if not elevated.keys() & ground.keys():
        return ()
    running = shapely.STRtree(
        [
            axis
            for rail in rails
            for axis in rail.running_axes or (shapely.LineString(rail.centreline),)
        ]
    )
    rail_space = shapely.union_all([rail.footprint for rail in rails])
    solid = shapely.union_all([volume.footprint for volume in volumes])
    protected = shapely.union_all([*reserved, *(span.footprint for span in fixed)])
    forbidden = shapely.union_all(
        (rail_space, solid, protected, *(platform.footprint for platform in platforms))
    )
    accepted = []
    for guide in sorted(
        set(map(shapely.normalize, bridges)), key=lambda axis: (-axis.length, axis.wkb)
    ):
        if (
            guide.length > 4 * MAX_SUPPORT_SPAN_M
            or not extent.covers(guide)
            or not len(running.query(guide, "crosses"))
        ):
            continue
        if any(
            span.source.buffer(OVERLAY_GRID_M).covers(guide)
            for span in (*fixed, *accepted)
        ):
            continue
        joined = _joined_walk(guide, elevated, ground)
        if joined is None:
            continue
        owned = shapely.LineString(joined)
        if not owned.is_simple:
            continue
        band = owned.buffer(WIDTH_M, cap_style="flat")
        clearance = _crest(rails, volumes, band, height)
        if clearance is None:
            continue
        left = _outer_lead(joined, ground)
        right = _outer_lead(joined[::-1], ground)
        for a, b in product(
            dict.fromkeys((joined[0], left)), dict.fromkeys((joined[-1], right))
        ):
            path = shapely.remove_repeated_points(shapely.LineString([a, *joined, b]))
            if not path.is_simple:
                continue
            span = _fit_bridge(
                owned, path, protected, height, forbidden, rail_space, clearance, extent
            )
            if span is not None:
                accepted.append(span)
                protection = shapely.union_all(
                    [span.footprint, *(s.footprint for s in span.stairs)]
                )
                protected = protected.union(protection)
                forbidden = forbidden.union(protection)
                break
    return tuple(accepted)
