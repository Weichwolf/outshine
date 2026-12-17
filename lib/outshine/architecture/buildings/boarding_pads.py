"""Fit the landing behind a car door without moving the platform lip."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.wall_ground import WallGround

from .station_stops import DOOR_WIDTH_M

MAXIMUM_CROSSFALL = 0.02


@dataclass(frozen=True, slots=True)
class BoardingPad:
    origin: np.ndarray
    gradient: np.ndarray
    level: float
    core: shapely.Polygon
    extent: shapely.Polygon
    surface: WallGround | None = None

    @property
    def breaks(self):
        yield self.extent.boundary
        corners = np.asarray(self.core.exterior.coords)[:4]
        for corner, end in zip(corners, np.roll(corners, -1, axis=0), strict=True):
            yield shapely.LineString(
                [corner - (end - corner), end + (end - corner)]
            ).intersection(self.extent)
        centre = corners.mean(axis=0)
        for corner in corners:
            yield shapely.LineString([corner, 2 * corner - centre]).intersection(
                self.extent
            )

    def apply(self, xy, heights):
        ids = np.flatnonzero(shapely.contains_xy(self.extent, *xy.T))
        if not len(ids):
            return
        points = xy[ids]
        if self.surface is not None:
            fitted = self.surface.heights(points)
            keep = np.isfinite(fitted)
            heights[ids[keep]] = fitted[keep]
            return
        target = self.level + (points - self.origin) @ self.gradient
        samples = shapely.points(points)
        inside = shapely.distance(samples, self.extent.boundary)
        outside = shapely.distance(samples, self.core)
        heights[ids] += (target - heights[ids]) * inside / (inside + outside)


def _pad(platform, door, landing, *, constrained):
    start = landing[:2]
    normal = start - door[:2]
    reach = np.linalg.norm(normal)
    if reach <= CONTACT_TOLERANCE_M:
        return
    normal /= reach
    side = normal[::-1] * [-1, 1]
    frame = np.stack([normal, side])
    half = DOOR_WIDTH_M / 2
    centre = start + half * normal

    def square(size):
        return shapely.Polygon(
            centre + np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]]) @ frame * size
        )

    # Keep the grade change outside the tested square even after mesh rounding.
    size = half + 0.01
    core = square(size)
    if not platform.footprint.covers(core):
        return
    # The station knots split the underlying profile into planar strips.
    corners = np.asarray(core.exterior.coords)[:-1]
    levels = platform.heights(corners)
    cross = (levels[[3, 2]] - levels[[0, 1]]) / (2 * size)
    stations = (
        np.asarray(square(half).exterior.coords) - platform.origin
    ) @ platform.along
    spans = (platform.stations[1:] > stations.min()) & (
        platform.stations[:-1] < stations.max()
    )
    slopes = np.diff(platform.elevation)[spans] / np.diff(platform.stations)[spans]
    transverse = slopes * (platform.along @ side) + platform.crossfall * (
        platform.across @ side
    )
    if np.max(abs(transverse), initial=0) <= MAXIMUM_CROSSFALL + 1e-12:
        return
    along = (
        platform.heights((start + DOOR_WIDTH_M * normal)[None])[0] - landing[2]
    ) / DOOR_WIDTH_M
    limit = MAXIMUM_CROSSFALL - 0.0002
    grade = np.clip(cross.mean(), -limit, limit)
    gradient = along * normal + grade * side
    delta = np.max(abs(landing[2] + (corners - start) @ gradient - levels))
    shoulder = min(half, core.distance(platform.footprint.boundary) - 0.005)
    if shoulder <= 0:
        return
    # The taper blends both slopes, including the steeper original deck.
    deck_grade = np.hypot(np.max(abs(slopes), initial=0), platform.crossfall)
    base_grade = max(deck_grade, np.linalg.norm(gradient))
    needs_mesh = base_grade + delta / shoulder > MAXIMUM_GRADE
    if needs_mesh != constrained:
        return
    extent = core.buffer(shoulder, join_style="mitre").intersection(
        platform.footprint.buffer(-0.002)
    )
    if extent.geom_type != "Polygon" or not extent.contains(core):
        return
    return BoardingPad(start, gradient, landing[2], core, extent), frame


def available_pads(platform, *, extra=None):
    """Leave existing contacts and overlapping landing zones unchanged."""
    if platform.end_ramp:
        return
    pairs = [
        (door, landing)
        for stop in platform.stops
        for door, landing in zip(stop.doors, stop.landings, strict=True)
    ]
    pads = list(platform.boarding_pads)
    for i, (door, landing) in enumerate(pairs):
        candidate = _pad(platform, door, landing, constrained=extra is not None)
        if candidate is None:
            continue
        pad, frame = candidate
        if extra:
            # Grow only on available paving. Retain the lip setback.
            area = pad.extent.buffer(extra, join_style="mitre").intersection(
                platform.footprint.buffer(-0.005)
            )
            if (
                area.geom_type != "Polygon"
                or area.interiors
                or not area.contains(pad.core)
            ):
                continue
            pad = replace(pad, extent=area)
        if any(pad.extent.intersects(other.extent) for other in pads):
            continue
        # A second door may already have a compliant landing.
        if any(
            pad.extent.dwithin(
                shapely.Point(point[:2]), np.hypot(DOOR_WIDTH_M, DOOR_WIDTH_M / 2)
            )
            for j, (_, point) in enumerate(pairs)
            if i != j
        ):
            continue
        if any(
            pad.extent.dwithin(shapely.LineString(head.edge), head.run)
            or (head.fan and pad.extent.dwithin(head.fan.footprint, head.fan.shoulder))
            for head in platform.landings
        ):
            continue
        pads.append(pad)
        yield pad, frame


def fit_boarding_pads(platform):
    if platform.boarding_pads:
        return platform
    pads = tuple(pad for pad, _ in available_pads(platform))
    return replace(platform, boarding_pads=pads) if pads else platform
