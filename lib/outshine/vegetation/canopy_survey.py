"""Fit regenerating woodland to paired ground and canopy elevation observations."""

from functools import cache

import numpy as np
import shapely
from pyproj import Transformer
from scipy.ndimage import gaussian_filter

from outshine.sources.raster_elevation import RasterSamples
from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.plant_sites import tile_sites
from outshine.vegetation.woodland import geometry
from outshine.vegetation.woodland_sites import spaced_sites

LOW_CANOPY_M = (2.4, 8.7)
SITE_SPACING_M = 1.45
STAND_REACH_M = 250.0
LEAF_STEPS = (2, 8, 32)


class CanopySurvey:
    def __init__(self, ground, surface_recipe, cache, *, pins):
        self.receipt = {
            "kind": "canopy raster",
            "url": surface_recipe["url"],
            "sha256": surface_recipe["sha256"],
        }
        if pins is not None and pins.get(self.receipt["url"]) != self.receipt["sha256"]:
            raise ValueError("canopy raster must match the capture source pins")
        surface = RasterSamples(surface_recipe, cache)
        if (surface.crs, surface.affine, surface.shape) != (
            ground.crs,
            ground.affine,
            ground.shape,
        ):
            raise ValueError("canopy and terrain observations require the same grid")
        self.ground = ground
        self.valid = ground.valid & surface.valid
        self.mask = self.valid.astype("f4")
        self.height = np.where(self.valid, surface.values - ground.values, 0)
        low, high = LOW_CANOPY_M
        young = self.valid & (self.height >= low) & (self.height < high)
        affine = ground.affine
        rows, columns = ground.shape
        unproject = Transformer.from_crs(ground.crs, 4326, always_xy=True)
        corners = (np.array([0, 0, columns, columns]), np.array([0, rows, 0, rows]))
        self.corners = np.array(unproject.transform(*(affine @ corners))).T
        pitch = np.array((np.hypot(affine.b, affine.e), np.hypot(affine.a, affine.d)))
        # Aggregate one-metre returns into stand structure. Edge cells outside
        # the source window provide no evidence.
        sigma = 3.2 / pitch
        self.cover = gaussian_filter(young.astype("f4"), sigma, mode="constant")
        weighted_height = gaussian_filter(self.height * young, sigma, mode="constant")
        self.mean_height = np.divide(
            weighted_height,
            self.cover,
            out=np.zeros_like(self.cover),
            where=self.cover > 0,
        )

    def sample(self, source, xy):
        lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
        pixels = self.ground.pixels(lon, lat)
        inside = self.ground.covers(pixels)
        confidence, height = np.zeros((2, len(xy)))
        pixels = pixels[:, inside]
        if not pixels.shape[1]:
            return confidence, height
        cover = self.ground.interpolate(self.cover, pixels)
        measured = self.ground.interpolate(self.height, pixels)
        valid = self.ground.interpolate(self.mask, pixels) > 0.98
        confidence[inside] = np.where(valid & (measured < 9.4), cover, 0)
        height[inside] = self.ground.interpolate(self.mean_height, pixels)
        return confidence, height


@cache
def regrowth_prototype(form, step):
    stem = AxisLevel(
        branches=1,
        length=3.9 + 0.32 * form,
        base_radius=0.063,
        tip_radius=0.006,
        bend=0.23 + 0.063 * form,
    )
    limbs = AxisLevel(
        branches=10 + form % 2,
        length=2.17 + 0.16 * (form % 3),
        base_radius=0.033,
        tip_radius=0.0037,
        radius_parent_ratio=0.72,
        first=(0.45, 0.36, 0.51, 0.43)[form],
        last=0.98,
        tip_scale=0.61,
        length_shape="rounded",
        angle=1.11,
        angle_tip=0.61,
        angle_variation=0.20,
        azimuth_variation=0.59,
        attachment_jitter=0.38,
        bend=0.32,
        upward_bias=0.21,
    )
    shoots = AxisLevel(
        branches=8,
        length=0.76 + 0.085 * ((form + 1) % 3),
        base_radius=0.007,
        tip_radius=0.0008,
        radius_parent_ratio=0.63,
        first=0.31,
        last=0.97,
        length_shape="rounded",
        angle=1.01,
        angle_variation=0.28,
        azimuth_variation=0.49,
        bend=0.22,
        upward_bias=0.19,
        attachment_jitter=0.39,
    )
    tips = AxisLevel(
        branches=6,
        length=0.34,
        base_radius=0.0028,
        tip_radius=0.00038,
        radius_parent_ratio=0.62,
        first=0.23,
        last=0.96,
        angle=0.97,
        angle_variation=0.31,
        azimuth_variation=0.59,
        bend=0.17,
        upward_bias=0.21,
        leaf_internode=0.029,
        leaf_sky_alignment=0.64,
    )
    blade = Blade(
        length=(0.109, 0.135, 0.102, 0.121)[form],
        width=(0.065, 0.083, 0.056, 0.074)[form],
        widest=0.43,
        fold=0.21,
        bend=0.065,
        petiole=0.008,
        lobes=0,
    )
    plan = PlantPlan(8423 + 71 * form, (stem, limbs, shoots, tips), (blade,))
    products = geometry(plan, step, has_stem=True, species="regrowth")
    meshes = {
        "shrub wood": tuple(map(np.asarray, products["regrowth bark"])),
        "woodland low leaves": tuple(map(np.asarray, products["foliage"])),
    }
    vertices = np.concatenate([product[0] for product in meshes.values()])
    radius = np.linalg.norm(vertices[:, :2], axis=1).max()
    height = vertices[:, 2].max()
    return meshes, radius, height


def surveyed_regrowth(
    survey, source, domain, cover, surfaces, eye, seed, *, eye_route=None
):
    if domain is None or domain.is_empty:
        return
    corners = (survey.corners - [source.lon, source.lat]) * source.metres
    lower = np.maximum(corners.min(axis=0), -STAND_REACH_M)
    upper = np.minimum(corners.max(axis=0), STAND_REACH_M)
    if np.any(lower >= upper):
        return
    centre = (lower + upper) / 2
    radius = np.linalg.norm(upper - centre) + SITE_SPACING_M
    batches = list(
        tile_sites(source, centre, radius, seed ^ 0x65B8, density=0.80, cell_size=4)
    )
    if not batches:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*batches, strict=True))
    wooded = shapely.contains_xy(domain, *xy.T)
    xy, marks = xy[wooded], marks[wooded]
    confidence, height = survey.sample(source, xy)
    present = (confidence - 0.30) / 0.38 > marks[:, 2]
    rooted = rooted_open_sites(
        cover,
        surfaces,
        np.zeros(2),
        STAND_REACH_M,
        xy[present],
        np.column_stack((marks[present], height[present])),
        materials=SOIL_MATERIALS,
        habitat=domain,
    )
    if rooted is None:
        return
    xy, marks, ground, clearance = rooted
    forms = np.floor(4 * np.mod(17 * marks[:, 1], 1)).astype(int)
    target = marks[:, 3] * (1.08 + 0.25 * np.mod(13 * marks[:, 1], 1))
    distance = (
        np.linalg.norm(xy - eye, axis=1)
        if eye_route is None
        else shapely.distance(shapely.points(xy), eye_route)
    )
    lods = np.searchsorted((13.0, 46.0), distance, side="right")
    model = np.array(
        [
            [regrowth_prototype(form, step)[1:] for step in LEAF_STEPS]
            for form in range(4)
        ]
    )
    radius = model[:, :, 0].max(axis=1)[forms]
    height = model[:, 1, 1][forms]
    preferred = target / height
    fitted = np.minimum(preferred, (clearance - 0.075) / radius)
    eligible = np.flatnonzero(fitted >= 0.72 * preferred)
    selected = eligible[spaced_sites(xy[eligible], marks[eligible, 0], SITE_SPACING_M)]
    for form in range(4):
        for lod, step in enumerate(LEAF_STEPS):
            group = selected[(forms[selected] == form) & (lods[selected] == lod)]
            if len(group):
                meshes, _, _ = regrowth_prototype(form, step)
                yield (
                    "surveyed woodland regrowth",
                    len(LEAF_STEPS) * form + lod,
                    meshes,
                    np.column_stack(
                        (
                            xy[group],
                            ground[group] - 0.026,
                            2 * np.pi * marks[group, 1],
                            fitted[group],
                        )
                    ),
                )
