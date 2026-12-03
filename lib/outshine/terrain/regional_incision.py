"""Inferred drainage relief for exposed sedimentary slopes."""

from dataclasses import dataclass

import numpy as np
import shapely
from scipy.ndimage import distance_transform_edt

from outshine.terrain.exposure import TerrainExposure
from outshine.terrain.surface_relief import indexed_boundary_distance
from outshine.water.shore_grade import smoothstep


@dataclass(frozen=True, slots=True)
class RegionalIncision:
    field: TerrainExposure
    contact_fade_m: float

    def intersects(self, bounds):
        lo = self.field.centre - self.field.pitch / 2
        hi = lo + self.field.pitch * self.field.weights.shape[::-1]
        return np.all(lo < bounds[2:]) and np.all(hi > bounds[:2])

    def displacement(self, xy, bounds, local_radius, reserve):
        """Tie to the fitted grid at tile joins and around reserved surfaces."""
        xy = np.asarray(xy)
        lo, hi = np.asarray(bounds).reshape(2, 2)
        tile_distance = np.minimum(xy - lo, hi - xy).min(axis=-1)
        local_distance = np.abs(xy).max(axis=-1) - local_radius
        edge = np.minimum(tile_distance, local_distance)
        weight = smoothstep(np.clip(edge / self.contact_fade_m, 0, 1))
        displacement = self.field.sample(xy) * weight
        if not reserve.is_empty:
            active = np.flatnonzero(displacement)
            points = xy[active]
            distance = indexed_boundary_distance(reserve.boundary)(
                points, self.contact_fade_m
            )
            inside = shapely.intersects_xy(reserve, *points.T)
            contact = smoothstep(np.clip(distance / self.contact_fade_m, 0, 1))
            displacement[active] *= np.where(inside, 0.0, contact)
        return displacement


def regional_channels(area, pitch, recipe):
    """Estimate a smooth valley section around accumulated flow paths."""
    minimum = recipe["minimum_catchment_m2"]
    channels = area >= minimum
    if not channels.any():
        return np.zeros_like(area)
    distance, indices = distance_transform_edt(
        ~channels, sampling=pitch[::-1], return_indices=True
    )
    upslope = area[tuple(indices)]
    discharge = smoothstep(np.clip(np.log(upslope / minimum) / np.log(32.0), 0, 1))
    narrow, wide = recipe["half_width_m"]
    width = narrow + (wide - narrow) * discharge
    depth = recipe["maximum_depth_m"] * (0.15 + 0.85 * discharge)
    bank = 1 - smoothstep(np.clip(distance / width, 0, 1))
    return depth * bank
