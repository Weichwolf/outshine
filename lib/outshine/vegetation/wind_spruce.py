"""Sparse wind-shaped red spruce on exposed ridges with eligible root support."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.sources.tiles import covering_tiles
from outshine.terrain.rock_support import rock_support
from outshine.vegetation.landscape_cover import smooth_ramp
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.picea import rubens
from outshine.vegetation.woodland_sites import spaced_sites, stem_reservations

REACH_M = 235.0
FIT_HALO_M = 14.0
ANGLES = np.arange(8) * (np.pi / 4)
NEIGHBOURS = 62 * np.column_stack((np.cos(ANGLES), np.sin(ANGLES)))
UPWIND = np.array(((-22, 0), (-55, 16), (-80, -20)))


def range_suitability(longitude, latitude):
    """Broad eastern North American range of the recipe."""
    return (
        smooth_ramp(longitude, -86, -80) * (1 - smooth_ramp(longitude, -60, -56))
        * smooth_ramp(latitude, 34, 36) * (1 - smooth_ramp(latitude, 48, 51))
    )


def elevation_suitability(latitude, elevation_m):
    """The lower elevation limit falls toward the cool maritime north."""
    lower = np.interp(latitude, (34, 38, 42, 46), (1250, 960, 400, -180))
    return smooth_ramp(elevation_m, lower, lower + 260) * (1 - smooth_ramp(elevation_m, 1650, 2200))


def ridge_exposure(source, xy, height):
    surrounding = xy[:, None] + NEIGHBOURS
    peaks = source.covered_height(surrounding.reshape(-1, 2)).reshape(surrounding.shape[:2])
    upstream = xy[:, None] + UPWIND
    hills = source.covered_height(upstream.reshape(-1, 2)).reshape(upstream.shape[:2])
    prominence = height - np.mean(peaks, axis=1)
    relief = np.ptp(peaks, axis=1)
    shelter = np.max((hills - height[:, None]) / np.linalg.norm(UPWIND, axis=1), axis=1)
    return (
        smooth_ramp(relief, 9, 30)
        * smooth_ramp(prominence, -5, 12)
        * (1 - smooth_ramp(shelter, 0.075, 0.28))
    )


@dataclass(frozen=True, slots=True)
class WindSpruce:
    roots: np.ndarray
    angles: np.ndarray
    forms: np.ndarray
    scale: np.ndarray
    radius: np.ndarray

    @classmethod
    def place(cls, source, surfaces, eye_xy, seed, *, exclusion):
        lon, lat = np.array([source.lon, source.lat]) + eye_xy / source.metres
        if range_suitability(lon, lat) <= 0:
            return None
        reach = REACH_M + FIT_HALO_M
        tiles = covering_tiles(lat, lon, reach, 14)
        candidates = list(tile_sites(
            source, eye_xy, reach, seed ^ 0x3CD5, density=0.010, cell_size=13.0, tiles=tiles,
        ))
        if not candidates:
            return None
        xy, marks = (np.concatenate(parts) for parts in zip(*candidates, strict=True))
        lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
        height = source.covered_height(xy)
        habitat = range_suitability(lon, lat) * elevation_suitability(
            lat, height + source.datum,
        )
        exposure = ridge_exposure(source, xy, height)
        patch = patch_density(source, xy, seed ^ 0x7BA2, scale=3.9)
        planted = marks[:, 2] < habitat * exposure * (0.038 + 0.19 * patch**1.4)
        xy, marks, exposure = xy[planted], marks[planted], exposure[planted]
        if not len(xy):
            return None
        bounds = shapely.box(*(eye_xy - reach), *(eye_xy + reach))
        reserved = stem_reservations(source.features, bounds, margin=0.18)
        support = rock_support(
            surfaces, eye_xy, reach, shapely.union_all((reserved, exclusion)),
        )
        if support is None:
            return None
        height_at, domain = support
        heights = height_at(xy)
        supported = np.isfinite(heights) & shapely.contains_xy(domain, *xy.T)
        xy, marks, exposure, heights = (
            field[supported] for field in (xy, marks, exposure, heights)
        )
        forms = np.floor(rubens.VARIANTS * np.mod(marks[:, 0] * 29, 1.0)).astype(int)
        stature = (2.2 + 5.0 * marks[:, 1] ** 0.84) * (1.0 - 0.19 * exposure)
        scale = stature / rubens.TEMPLATE_HEIGHT_M
        radii = np.array([rubens.crown_radius(int(form)) for form in forms]) * scale
        available = shapely.distance(domain.boundary, shapely.points(xy))
        eligible = available > radii + 0.12
        if not eligible.any():
            return None
        xy, marks, heights, forms, scale, radii = (
            field[eligible] for field in (xy, marks, heights, forms, scale, radii)
        )
        spaced = spaced_sites(xy, marks[:, 0], 2 * radii + 1.0)
        if not spaced.any():
            return None
        xy, marks, heights, forms, scale, radii = (
            field[spaced] for field in (xy, marks, heights, forms, scale, radii)
        )
        # Long-term midlatitude westerlies provide the default lee direction.
        heading = patch_density(source, xy, seed ^ 0xBAE0, scale=5.1)
        yaw = 0.75 * (heading - 0.5) + 0.18 * (marks[:, 1] - 0.5)
        return cls(np.column_stack((xy, heights - 0.036)), yaw, forms, scale, radii)

    @property
    def crown_reservations(self):
        return shapely.union_all(shapely.buffer(shapely.points(self.roots[:, :2]), self.radius))

    def batches(self, eye, focal_pixels):
        distance = np.linalg.norm(self.roots - eye, axis=1)
        needle_px = rubens.NEEDLE_LENGTH_M * self.scale * focal_pixels / np.maximum(
            1.0, distance - self.radius,
        )
        active = np.linalg.norm(self.roots[:, :2] - eye[:2], axis=1) < REACH_M
        steps = np.select((needle_px >= 4.5, needle_px >= 0.8, needle_px >= 0.22), (1, 4, 16), 32)
        for form in np.unique(self.forms[active]):
            group = active & (self.forms == form)
            for step in np.unique(steps[group]):
                accepted = group & (steps == step)
                yield (
                    rubens.SPECIES,
                    (int(form), int(step)),
                    rubens.template(int(form), int(step)),
                    np.column_stack((self.roots[accepted], self.angles[accepted], self.scale[accepted])),
                )
