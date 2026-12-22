"""A bounded, coast-connected water film on solved sandy ground."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from math import tau

import numpy as np
import shapely
from scipy.ndimage import binary_propagation, maximum_filter

from outshine.geometry.segment_crossings import segment_index
from outshine.vegetation.plant_sites import patch_density
from outshine.water.connected_water import STILL_WATER
from outshine.water.shore_grade import coast_feet, smoothstep
from outshine.water.water_surface import WaterBody

FILM_DEPTH_M = 0.018
FILM_REFLECTION_TOLERANCE_M = 0.36
FOAM_SURFACE = ((0.62, 0.66, 0.61), 0.84)


@dataclass(frozen=True, slots=True)
class SwashProfile:
    runup_m: float
    reach_m: float
    period_s: float
    phase_spread_rad: float = 1.2
    foam_fraction: float = 0.0

    @classmethod
    def from_recipe(cls, row):
        return cls(
            float(row["runup_m"]), float(row["reach_m"]), float(row["period_s"]),
            float(row.get("phase_spread_rad", 1.2)), float(row.get("foam_fraction", 0)),
        )

    def __post_init__(self):
        if not (
            0 < self.runup_m <= 1.5
            and 0 < self.reach_m <= 24
            and 1 <= self.period_s <= 30
            and 0 <= self.phase_spread_rad <= tau
            and 0 <= self.foam_fraction <= 1
        ):
            raise ValueError("expected bounded sandy beach runup, reach and period")


@dataclass(frozen=True, slots=True)
class ShoreSwash:
    profile: SwashProfile
    body: WaterBody
    contact: shapely.Geometry
    sand: shapely.Geometry
    height: Callable[[np.ndarray], np.ndarray]
    seconds: float

    def film_and_foam(self, source, xy, indices, shape, texel_m, seed):
        """Build the connected film and the broken foam at its advancing edge."""
        film = np.zeros(len(xy))
        foam = np.zeros(len(xy))
        points = shapely.points(xy)
        water = shapely.intersects_xy(self.body.footprint, *xy.T)
        dry = shapely.intersects_xy(self.sand, *xy.T) & ~water
        selected = np.flatnonzero(dry)
        edges, _ = segment_index((self.contact,))
        if not len(edges):
            return film, foam
        links, distance = edges.query_nearest(
            points[dry], max_distance=self.profile.reach_m,
            all_matches=False, return_distance=True,
        )
        rows = selected[links[0]]
        if not len(rows):
            return film, foam
        feet = coast_feet(edges.geometries[links[1]], points[rows])
        scale = np.clip(self.profile.reach_m / 2, 0.5, 4.5)
        bank_xy = shapely.get_coordinates(feet)
        along = patch_density(source, bank_xy, seed, scale=scale)
        phase = tau * self.seconds / self.profile.period_s
        local_phase = phase + self.profile.phase_spread_rad * (along - 0.5)
        pulse = (0.5 + 0.5 * np.cos(local_phase)) ** 1.5
        group = 0.88 + 0.12 * np.cos((np.sqrt(2) - 1) * phase + 1.5 * (along - 0.5))
        head = self.profile.runup_m * (pulse * group - distance / self.profile.reach_m)
        height = self.height(xy[rows])
        rise = height - self.body.heights(source, xy[rows])
        depth = np.where(np.isfinite(rise), head - np.maximum(rise, 0), 0)
        mask = np.zeros(shape, dtype=bool)
        mask.flat[indices[rows]] = depth > 0
        starts = np.zeros_like(mask)
        starts.flat[indices[rows]] = (depth > 0) & (distance <= 1.5 * texel_m)
        wet = binary_propagation(starts, mask=mask)
        film[rows] = smoothstep(np.clip(depth / FILM_DEPTH_M, 0, 1)) * wet.flat[indices[rows]]
        if self.profile.foam_fraction > 0:
            groups = patch_density(source, bank_xy, seed ^ 0xB6D3, scale=0.61)
            flecks = patch_density(source, xy[rows], seed ^ 0xBD6C, scale=0.21)
            gaps = smoothstep(np.clip((groups - 0.40) / 0.27, 0, 1))
            patches = gaps * smoothstep(np.clip((flecks - 0.32) / 0.36, 0, 1))
            front = 1 - smoothstep(np.clip((depth - 0.008) / 0.024, 0, 1))
            advance = np.clip(-np.sin(local_phase), 0, 1)
            foam[rows] = self.profile.foam_fraction * film[rows] * front * patches * (
                0.22 + 0.78 * advance
            )
        # The dry mesh ends at the water contact. Pad its optical mask by one
        # texel into water so bilinear sampling keeps the connected film there.
        sheet = np.zeros(shape)
        sheet.flat[indices] = film
        film[water] = maximum_filter(sheet, size=3, mode="constant").flat[indices[water]]
        return film, foam


def fitted_swashes(shore, contact, sand, height, utc, records):
    """Bind optional prescriptions to solved sandy contacts on mapped bodies."""
    profiles = {}
    for row in records:
        key = row["water_class"], str(row["source_id"])
        if key in profiles or key[0] not in STILL_WATER | {"ocean"} or not key[1]:
            raise ValueError("one swash profile per mapped still-water or ocean body required")
        start = datetime.fromisoformat(row["phase_utc"])
        profiles[key] = SwashProfile.from_recipe(row), (utc - start).total_seconds()
    sand = sand.difference(shore.protection.footprint)
    result = []
    for body, bank in zip(shore.bodies, shore.contacts, strict=True):
        if body.control is not None or (key := (body.water_class, body.source_id)) not in profiles:
            continue
        # Keep the original bank coordinates when clipped contact endpoints
        # have rounded off the same line by a fraction of a millimetre.
        shared = bank.intersection(contact.buffer(0.0001))
        if shared.length > 0:
            profile, seconds = profiles[key]
            result.append(ShoreSwash(profile, body, shared, sand, height, seconds))
    return tuple(result)
