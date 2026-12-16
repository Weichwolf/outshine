"""Extend paired bores at exact continuation ports."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from .rail_hardware import rail_recipe_from_tags
from .rail_parameters import RAIL_BORE_WIDTH_M
from .route_records import RoutePath

PORT_SNAP_M = 1.0
MAXIMUM_REACH_M = 120.0
MINIMUM_REACH_M = 10 * RAIL_BORE_WIDTH_M
MAXIMUM_HEADING_COS = float(np.cos(np.deg2rad(25.0)))
MAXIMUM_PORT_PATHS = 6


@dataclass(frozen=True, slots=True)
class SubwayApproach:
    path: RoutePath
    source_fractions: tuple[float, float]


@dataclass(frozen=True, slots=True)
class PairedApproach:
    tracks: tuple[SubwayApproach, SubwayApproach]
    controls: np.ndarray


def subway_ports(rows):
    ports = defaultdict(list)
    for path, axis in rows:
        ports[path.nodes[0].point].append((path, axis, 1))
        ports[path.nodes[-1].point].append((path, axis, -1))
    return ports


def _compatible(path, peer, outward, peer_outward):
    recipe, other = (
        rail_recipe_from_tags(dict(route.attributes.tags)) for route in (path, peer)
    )
    return (
        recipe is not None
        and other is not None
        and recipe.gauge_m == other.gauge_m
        and all(
            direction * outward * peer_outward in peer.attributes.directions
            for direction in path.attributes.directions
        )
    )


def _aligned(axis, heading):
    if axis.length < MINIMUM_REACH_M:
        return False
    start, front = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, [0.0, RAIL_BORE_WIDTH_M])
    )
    delta = front - start
    return delta @ heading >= np.linalg.norm(delta) * MAXIMUM_HEADING_COS


def _tail(row, interval, end, heading, ports, paired_paths):
    path, axis = row
    direction = (1 if interval[1] > interval[0] else -1) * (-1 if end == 0 else 1)
    station = interval[end] * axis.length
    terminal = axis.length if direction == 1 else 0.0
    if abs(terminal - station) > PORT_SNAP_M:
        tail = substring(axis, station, terminal)
        return (
            (path, tail, interval[end], direction, axis.length)
            if _aligned(tail, heading)
            else None
        )

    point = path.nodes[-1 if direction == 1 else 0].point
    incident = ports.get(point, ())
    if len(incident) > MAXIMUM_PORT_PATHS:
        return None
    chosen = None
    for peer, way, peer_direction in incident:
        if peer in paired_paths or not _compatible(
            path, peer, direction, peer_direction
        ):
            continue
        tail = way if peer_direction == 1 else shapely.reverse(way)
        if not _aligned(tail, heading):
            continue
        if chosen is not None:
            return None
        chosen = (peer, tail, float(peer_direction == -1), peer_direction, way.length)
    return chosen


def paired_approach(
    rows, intervals, middle, side, end, ports, alignment_band, separator
):
    root, inward = middle[[0, 1] if end == 0 else [-1, -2]]
    tangent = root - inward
    magnitude = np.linalg.norm(tangent)
    if magnitude < 1e-6:
        return None
    heading = tangent / magnitude
    paths = tuple(path for path, _ in rows)
    tails = tuple(
        _tail(row, interval, end, heading, ports, paths)
        for row, interval in zip(rows, intervals, strict=True)
    )
    if any(tail is None for tail in tails):
        return None
    reach = min(MAXIMUM_REACH_M, *(tail[1].length for tail in tails))
    stations = np.linspace(0.0, reach, 17)
    samples = [
        shapely.get_coordinates(shapely.line_interpolate_point(tail[1], stations))
        for tail in tails
    ]
    displacement = samples[0] - samples[1]
    if np.linalg.norm(displacement, axis=1).max() > alignment_band:
        return None
    center = (samples[0] + samples[1]) / 2
    forwards = np.gradient(center, axis=0)
    lengths = np.linalg.norm(forwards, axis=1)
    if lengths.min() < 1e-6:
        return None
    forwards /= lengths[:, None]
    signed = side * (-1 if end == 0 else 1)
    lateral = signed * forwards[:, ::-1] * [-1, 1]
    if np.any(np.einsum("ij,ij->i", displacement, lateral) < -separator):
        return None
    fractions = np.array([1 / 15, 1 / 3, 3 / 4, 1.0])
    marks = [
        shapely.get_coordinates(
            shapely.line_interpolate_point(tail[1], fractions * reach)
        )
        for tail in tails
    ]
    controls = (marks[0] + marks[1]) / 2
    controls[0] = root + heading * (fractions[0] * reach)
    tracks = tuple(
        SubwayApproach(path, (start, start + direction * reach / length))
        for path, _, start, direction, length in tails
    )
    return PairedApproach(tracks, controls)
