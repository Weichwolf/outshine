"""Fit a segmental soffit to a stair deck and its protected passage."""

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


def fit_stair_bridge_arch(steps, wet_stations, water_top, depth, navigation):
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
    arc = _arc_samples(a, b, spring, protected, required)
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
