"""Fit a circular or three-centred soffit to a protected bridge passage."""

from dataclasses import dataclass

import numpy as np

from outshine.architecture.transport.water_span import DECK_PROFILE_ERROR_M

SPRING_SUBMERGENCE_M = 0.10
MINIMUM_COVER_M = 0.25
ARCH_STONE = "bridge limestone"


@dataclass(frozen=True)
class StairBridgeArch:
    stations: np.ndarray
    heights: np.ndarray

    def height(self, stations):
        return np.interp(stations, self.stations, self.heights)


def _arc_samples(a, b, spring, stations, heights):
    middle, half = (a + b) / 2, (b - a) / 2
    x, y = stations - middle, heights - spring
    if half <= 0 or np.any(abs(x) >= half) or np.any(y <= 0):
        return None
    relative_centre = float(np.max((x * x + y * y - half * half) / (2 * y)))
    if relative_centre >= 0:
        return None
    radius = np.hypot(half, relative_centre)
    sweep = np.arcsin(half / radius)
    step = 2 * np.arccos(1 - DECK_PROFILE_ERROR_M / radius)
    count = max(2, 2 * int(np.ceil(sweep / step)))
    angles = np.linspace(-sweep, sweep, count + 1)
    x = np.unique(np.r_[a, middle + radius * np.sin(angles[1:-1]), stations, b])
    h = spring + relative_centre + np.sqrt(radius * radius - (x - middle) ** 2)
    return x, h


def _three_centred_shape(half, rise):
    shoulder = rise / 2
    crown = half * half / rise - half + rise
    angle = np.arctan2(half - shoulder, crown - rise)
    return shoulder, crown, angle


def _three_centred_height(offset, half, rise):
    shoulder, crown, angle = _three_centred_shape(half, rise)
    x = np.abs(offset)
    delta = np.maximum(0, half - x)
    flank = np.sqrt(delta * np.maximum(0, 2 * shoulder - delta))
    centre = rise - x * x / (crown + np.sqrt(np.maximum(0, crown * crown - x * x)))
    return np.where(x <= crown * np.sin(angle), centre, flank)


def _three_centred_samples(a, b, spring, stations, heights):
    middle, half = (a + b) / 2, (b - a) / 2
    x, required = stations - middle, heights - spring
    if half <= 0 or np.any(abs(x) >= half) or np.any(required <= 0):
        return None
    minimum, maximum = 0.0, half
    if np.any(_three_centred_height(x, half, maximum) < required):
        return None
    for _ in range(40):
        rise = (minimum + maximum) / 2
        if np.all(_three_centred_height(x, half, rise) >= required):
            maximum = rise
        else:
            minimum = rise
    shoulder, crown, angle = _three_centred_shape(half, maximum)

    def samples(radius, start, end):
        step = 2 * np.arccos(1 - min(DECK_PROFILE_ERROR_M / radius, 1.0))
        count = max(1, int(np.ceil((end - start) / step)))
        return radius * np.sin(np.linspace(start, end, count + 1))

    right = np.r_[
        samples(crown, 0, angle),
        half - shoulder + samples(shoulder, angle, np.pi / 2)[1:],
    ]
    inner = middle + np.r_[-right[-2:0:-1], right[:-1]]
    x = np.unique(np.r_[a, inner, stations, b])
    return x, spring + _three_centred_height(x - middle, half, maximum)


def fit_stair_bridge_arch(
    steps, wet_stations, water_top, depth, navigation, *, centres=1
):
    spring = water_top - SPRING_SUBMERGENCE_M
    a, b = min(wet_stations), max(wet_stations)
    anchors, plain = steps.anchors, steps.heights - depth
    if not anchors[0] < a < b < anchors[3]:
        return None
    protected = anchors[1:-1]
    required = plain[1:-1]
    if navigation is not None:
        limits, headroom = navigation
        protected = np.r_[protected, limits]
        required = np.r_[required, np.full(len(limits), water_top + headroom)]
    sample = _three_centred_samples if centres == 3 else _arc_samples
    arc = sample(a, b, spring, protected, required)
    if arc is None:
        return None
    x, h = arc
    contacts = [
        np.interp(spring, plain[:2], anchors[:2]),
        np.interp(spring, plain[2:][::-1], anchors[2:][::-1]),
    ]
    dry = np.asarray([anchors[0], *contacts, anchors[-1]])
    dry = np.unique(dry[(dry < a) | (dry > b)])
    stations = np.r_[dry[dry < a], x, dry[dry > b]]
    heights = np.interp(stations, x, h)
    outside = (stations < a) | (stations > b)
    heights[outside] = np.minimum(
        heights[outside], np.interp(stations[outside], anchors, plain)
    )
    arch = StairBridgeArch(stations, heights)
    risers = steps.stations[1:-1]
    probes = np.unique(np.r_[steps.stations, anchors, stations])
    indices = np.searchsorted(risers, probes, side="left")
    right = np.searchsorted(risers, probes, side="right")
    treads = steps.tread_height(
        probes, np.minimum(steps.treads[indices], steps.treads[right])
    )
    if np.min(treads - arch.height(probes)) < MINIMUM_COVER_M:
        return None
    return arch
