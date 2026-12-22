"""Building pads and smooth aprons using the native earthwork profile."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.geometry.polygons import FootprintIndex

from .structures import suppressed

PLINTH_M = 0.5
SINK_M = 0.3
PAD_APRON_M = 6.0
MAX_EARTHWORK_M = 30.0
BATTER_RUN = 1.5
TRANSPORT_BLEND_M = 1.5
SMOOTHSTEP_PEAK_GRADE = 1.875
SOIL_APRON_MAX_GRADE = 1 / 3


@dataclass(frozen=True)
class BuildingFoundation:
    footprint: shapely.Polygon
    platform_m: float
    sole_m: float
    apron_m: float

    @property
    def seat_m(self):
        return self.platform_m + PLINTH_M


def uses_foundation(properties):
    return (
        not suppressed(properties)
        and properties.get("render_min_height", 0) == 0
        and properties.get("render_height", 0) > 0
    )


def building_foundations(footprints, height):
    if not len(footprints):
        return []
    footprints = np.asarray(footprints)
    corners, owners = shapely.get_coordinates(
        shapely.get_exterior_ring(footprints), return_index=True
    )
    bounds = shapely.bounds(footprints).reshape(-1, 2, 2)
    dimensions = bounds[:, 1] - bounds[:, 0]
    large = np.flatnonzero(dimensions.max(axis=1) >= 20)
    if len(large):
        quarter = np.array([0.25, 0.5, 0.75])
        offsets = np.stack(np.meshgrid(quarter, quarter), axis=-1).reshape(9, 2)
        interior = bounds[large, :1] + dimensions[large, None] * offsets
        x, y = interior.transpose(2, 0, 1)
        inside = shapely.contains_xy(footprints[large, None], x, y)
        corners = np.concatenate((corners, interior[inside]))
        owners = np.concatenate(
            (owners, np.broadcast_to(large[:, None], inside.shape)[inside])
        )
    elevations = np.broadcast_to(height(corners), owners.shape)
    covered = np.ones(len(footprints), dtype=bool)
    finite = np.isfinite(elevations)
    if not finite.all():
        # Exclude the whole lot before reducing its elevations.
        covered[owners[~finite]] = False
        usable = covered[owners]
        owners, elevations = owners[usable], elevations[usable]
    low = np.full(len(footprints), np.inf)
    high = np.full(len(footprints), -np.inf)
    np.minimum.at(low, owners, elevations)
    np.maximum.at(high, owners, elevations)
    footprints, low, high = footprints[covered], low[covered], high[covered]
    relief = high - low
    sole = low - np.where(relief > SINK_M, 2 * relief, SINK_M)
    apron = np.hypot(
        PAD_APRON_M,
        SMOOTHSTEP_PEAK_GRADE * BATTER_RUN * np.minimum(relief, MAX_EARTHWORK_M),
    )
    # A shallow apron can grade a building pad. A steeper lot needs a retained plinth.
    retained = relief * SMOOTHSTEP_PEAK_GRADE > PAD_APRON_M * SOIL_APRON_MAX_GRADE
    if retained.any():
        anchors = shapely.get_coordinates(
            shapely.point_on_surface(footprints[retained])
        )
        high[retained] = height(anchors) - PLINTH_M
        apron[retained] = 0.0
    return [
        BuildingFoundation(footprint, float(top), float(bottom), float(reach))
        for footprint, top, bottom, reach in zip(
            footprints, high, sole, apron, strict=True
        )
        if np.isfinite(top)
    ]


def seat_foundation_soles(foundations, ground_bounds):
    if ground_bounds is None:
        return foundations
    seated = []
    for foundation in foundations:
        low, _ = ground_bounds(foundation.footprint.boundary)
        if np.isfinite(low) and low - SINK_M < foundation.sole_m:
            foundation = replace(foundation, sole_m=low - SINK_M)
        seated.append(foundation)
    return seated


def smoothstep(fraction):
    t = np.clip(fraction, 0.0, 1.0)
    return t * t * t * (t * (6 * t - 15) + 10)


class BuildingStamps:
    def __init__(self, foundations, protected):
        graded = [foundation for foundation in foundations if foundation.apron_m > 0]
        self.footprints = np.asarray([f.footprint for f in graded], dtype=object)
        self.platforms = np.asarray([f.platform_m for f in graded])
        self.aprons = np.asarray([f.apron_m for f in graded])
        self.reservations = FootprintIndex((protected,))
        limits = shapely.bounds(self.footprints)
        extents = shapely.box(*(limits + self.aprons[:, None] * [-1, -1, 1, 1]).T)
        self.index = shapely.STRtree(extents)

    def breaks(self):
        active = self.aprons > np.hypot(
            PAD_APRON_M, SMOOTHSTEP_PEAK_GRADE * BATTER_RUN * SINK_M
        )
        footprints = self.footprints[active]
        return np.concatenate(
            (
                shapely.boundary(footprints),
                shapely.boundary(
                    shapely.buffer(footprints, self.aprons[active] * 0.5, quad_segs=2)
                ),
            )
        )

    def heights(self, vertices):
        points = shapely.points(vertices[:, :2])
        original = vertices[:, 2]
        sample, stamp = self.index.query(points)
        distance = shapely.distance(points[sample], self.footprints[stamp])
        core = distance <= 1e-6
        platform = np.full(len(points), np.inf)
        np.minimum.at(platform, sample[core], self.platforms[stamp[core]])

        grade = ~core & (distance < self.aprons[stamp])
        fade = smoothstep(distance[grade] / self.aprons[stamp[grade]])
        weight = (1 - fade) / fade
        selected = sample[grade]
        correction = np.clip(
            self.platforms[stamp[grade]] - original[selected],
            -MAX_EARTHWORK_M,
            MAX_EARTHWORK_M,
        )
        total_weight = np.ones(len(points))
        displacement = np.zeros(len(points))
        np.add.at(total_weight, selected, weight)
        np.add.at(displacement, selected, weight * correction)
        updated = np.where(
            np.isfinite(platform), platform, original + displacement / total_weight
        )
        active = updated != original
        if not active.any() or not len(self.reservations.index):
            return updated
        reserved_distance = self.reservations.capped_distance(
            points[active], TRANSPORT_BLEND_M
        )
        updated[active] = original[active] + (
            updated[active] - original[active]
        ) * smoothstep(reserved_distance / TRANSPORT_BLEND_M)
        return updated
