"""Fit regenerating woodland to observed canopy heights on solved ground."""

from dataclasses import replace
from functools import cache

import numpy as np
import shapely
from pyproj import Transformer
from scipy.ndimage import gaussian_filter

from outshine.sources.raster_elevation import RasterSamples
from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.forest_inventory import CONIFER_RECIPES
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.plant_sites import tile_sites
from outshine.vegetation.sparse_canopy import (
    SPARSE_TREE_RECIPES,
    crown_sites,
    sparse_trees,
)
from outshine.vegetation.woodland import geometry
from outshine.vegetation.woodland_sites import spaced_sites

LOW_CANOPY_M = (2.4, 8.7)
LOW_COVER_CONFIDENCE = 0.75
SITE_SPACING_M = 1.45
STAND_REACH_M = 250.0
LEAF_STEPS = (2, 8, 32)
SCRUB_LEAF_SIZES = ((0.054, 0.026), (0.070, 0.038), (0.048, 0.023), (0.063, 0.032))
CONIFER_STEPS = (4, 16, 32)
CONIFER_TAXA = {recipe.TAXON_ID: recipe for recipe in CONIFER_RECIPES.values()}


class CanopySurvey:
    def __init__(self, ground, surface_recipe, cache, *, pins, refinement=None):
        receipt = {
            "kind": "canopy raster",
            "url": surface_recipe["url"],
            "sha256": surface_recipe["sha256"],
        }
        if pins is not None and pins.get(receipt["url"]) != receipt["sha256"]:
            raise ValueError("canopy raster must match the capture source pins")
        self.sparse_tree = surface_recipe.get("sparse_tree_taxon")
        max_dimension = (
            2560 if ground is None and self.sparse_tree in SPARSE_TREE_RECIPES else 512
        )
        surface = RasterSamples(surface_recipe, cache, max_dimension=max_dimension)
        self.direct_height = ground is None
        self.refinement = refinement
        self.receipts = (receipt,)
        if refinement is not None:
            if not self.direct_height or refinement.habitat is None:
                raise ValueError("a canopy refinement requires a direct grid and a footprint")
            self.receipts += refinement.receipts
        if ground is not None and (surface.crs, surface.affine, surface.shape) != (
            ground.crs, ground.affine, ground.shape,
        ):
            raise ValueError("canopy and terrain observations require the same grid")
        self.grid = surface if self.direct_height else ground
        self.valid = surface.valid if self.direct_height else ground.valid & surface.valid
        self.mask = self.valid.astype("f4")
        difference = surface.values if self.direct_height else surface.values - ground.values
        self.height = np.where(self.valid, difference, 0)
        low, high = surface_recipe.get("height_band_m", LOW_CANOPY_M)
        smoothing = surface_recipe.get("smoothing_m", 3.2)
        self.minimum_return = surface_recipe.get("minimum_return_m")
        self.maximum_return = high + 0.7
        self.crowns = None
        growth_form = surface_recipe.get("growth_form", "woodland")
        if growth_form not in ("woodland", "scrub"):
            raise ValueError("unknown canopy survey growth form")
        self.scrub = growth_form == "scrub"
        footprint = surface_recipe.get("habitat_lon_lat")
        self.habitat = shapely.Polygon(footprint) if footprint is not None else None
        if not np.isfinite((low, high)).all() or not 0 < low < high:
            raise ValueError("canopy height band requires two increasing positive bounds")
        if not np.isfinite(smoothing) or not 0 < smoothing <= 32:
            raise ValueError("canopy smoothing requires a positive length in metres")
        if self.minimum_return is not None and not 0 <= self.minimum_return <= low:
            raise ValueError("minimum canopy return must be within the lower height bound")
        if self.habitat is not None and (self.habitat.is_empty or not self.habitat.is_valid):
            raise ValueError("canopy habitat requires a valid polygon")
        cohort = surface_recipe.get("conifer_regrowth")
        self.conifer = None
        if cohort is not None:
            taxon = cohort["taxon_id"]
            start, end = cohort["transition_m"]
            if taxon not in CONIFER_TAXA:
                raise ValueError("conifer regrowth requires an available taxon recipe")
            if not np.isfinite((start, end)).all() or not low <= start < end <= high:
                raise ValueError("conifer transition must lie within the survey height band")
            self.conifer = (taxon, start, end)
        supported = self.valid & (self.height >= low) & (self.height < high)
        affine = self.grid.affine
        rows, columns = self.grid.shape
        unproject = Transformer.from_crs(self.grid.crs, 4326, always_xy=True)
        corners = (np.array([0, 0, columns, columns]), np.array([0, rows, 0, rows]))
        self.corners = np.array(unproject.transform(*(affine * corners))).T
        pitch = np.array((np.hypot(affine.b, affine.e), np.hypot(affine.a, affine.d)))
        if self.grid.crs.to_epsg() == 3857:
            pitch *= np.cos(np.deg2rad(self.corners[:, 1].mean()))
        if self.sparse_tree is not None:
            if (
                self.sparse_tree not in SPARSE_TREE_RECIPES
                or not self.direct_height
                or self.scrub
                or self.conifer is not None
                or refinement is not None
                or self.minimum_return is None
                or self.minimum_return <= 0
            ):
                raise ValueError("sparse trees require a direct height grid and positive returns")
            self.crowns = crown_sites(self.height, pitch, self.minimum_return, (low, high))
            if len(self.crowns):
                row, col = self.crowns[:, :2].T
                self.crown_lonlat = np.array(
                    unproject.transform(*(affine * (col + 0.5, row + 0.5)))
                ).T
                # Keep each crown's archetype stable across overlapping crops.
                native_col, native_row, *_ = surface_recipe.get("window", (0, 0))
                self.crowns[:, :2] += (native_row, native_col)
        # Aggregate one-metre returns into stand structure. Edge cells outside
        # the source window provide no evidence.
        sigma = smoothing / pitch
        self.preserve_openings = surface_recipe.get("preserve_openings", False)
        self.low_cover = None
        if self.preserve_openings:
            # Bare returns can exclude inferred tall crowns without spawning
            # shrubs. The positive cover field below controls shrub placement.
            low_canopy = self.valid & (self.height < self.maximum_return)
            self.low_cover = gaussian_filter(low_canopy.astype("f4"), sigma, mode="constant")
        self.cover = gaussian_filter(supported.astype("f4"), sigma, mode="constant")
        weighted_height = gaussian_filter(self.height * supported, sigma, mode="constant")
        self.mean_height = np.divide(
            weighted_height,
            self.cover,
            out=np.zeros_like(self.cover),
            where=self.cover > 0,
        )

    def planting_domain(self, source, woodland):
        if self.habitat is None:
            if not self.direct_height:
                return woodland
            footprint = shapely.Polygon(self.corners[[0, 1, 3, 2]])
        else:
            footprint = self.habitat
        origin = np.array((source.lon, source.lat))
        return shapely.transform(footprint, lambda xy: (xy - origin) * source.metres)

    def sample(self, source, xy):
        confidence, height = self._sample_grid(source, xy)
        if self.refinement is not None:
            patch = self.refinement.planting_domain(source, None)
            inside = shapely.contains_xy(patch, *xy.T)
            if inside.any():
                depth = shapely.distance(shapely.points(xy[inside]), patch.boundary)
                support, stature = self.refinement._sample_grid(source, xy[inside])
                feather = np.clip(depth / 4.0, 0, 1)
                extra = np.maximum(support * feather - confidence[inside], 0)
                combined = confidence[inside] + extra
                height[inside] = np.divide(
                    confidence[inside] * height[inside] + extra * stature,
                    combined,
                    out=height[inside],
                    where=combined > 0,
                )
                confidence[inside] = combined
        return confidence, height

    def openings(self, source, xy):
        """Locate reliable low or bare returns within the surveyed window."""
        low = np.zeros(len(xy), dtype=bool)
        if self.low_cover is None:
            return low
        lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
        pixels = self.grid.pixels(lon, lat)
        inside = self.grid.covers(pixels)
        pixels = pixels[:, inside]
        if pixels.shape[1]:
            valid = self.grid.interpolate(self.mask, pixels) > 0.98
            height = self.grid.interpolate(self.height, pixels)
            fraction = self.grid.interpolate(self.low_cover, pixels)
            low[inside] = valid & (height < self.maximum_return) & (fraction >= LOW_COVER_CONFIDENCE)
        return low

    def _sample_grid(self, source, xy):
        lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
        pixels = self.grid.pixels(lon, lat)
        inside = self.grid.covers(pixels)
        confidence, height = np.zeros((2, len(xy)))
        pixels = pixels[:, inside]
        if not pixels.shape[1]:
            return confidence, height
        cover = self.grid.interpolate(self.cover, pixels)
        measured = self.grid.interpolate(self.height, pixels)
        valid = self.grid.interpolate(self.mask, pixels) > 0.98
        if self.minimum_return is not None:
            valid &= measured >= self.minimum_return
        confidence[inside] = np.where(valid & (measured < self.maximum_return), cover, 0)
        height[inside] = self.grid.interpolate(self.mean_height, pixels)
        return confidence, height


@cache
def regrowth_prototype(form, step, *, scrub=False):
    stem = AxisLevel(
        branches=1,
        length=(1.90 + 0.27 * form) if scrub else (3.9 + 0.32 * form),
        base_radius=0.063,
        tip_radius=0.006,
        bend=0.23 + 0.063 * form,
    )
    limbs = AxisLevel(
        branches=(13 + form % 3) if scrub else (10 + form % 2),
        length=(1.75 if scrub else 2.17) + 0.16 * (form % 3),
        base_radius=0.033,
        tip_radius=0.0037,
        radius_parent_ratio=0.72,
        first=(0.12, 0.19, 0.23, 0.16)[form] if scrub else (0.45, 0.36, 0.51, 0.43)[form],
        last=0.98,
        tip_scale=0.61,
        length_shape="rounded",
        angle=(1.24 + 0.07 * form) if scrub else 1.11,
        angle_tip=0.88 if scrub else 0.61,
        angle_variation=0.20,
        azimuth_variation=0.59,
        attachment_jitter=0.38,
        bend=0.32,
        upward_bias=0.10 if scrub else 0.21,
    )
    shoots = AxisLevel(
        branches=10 if scrub else 8,
        length=(0.55 if scrub else 0.76) + 0.085 * ((form + 1) % 3),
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
        branches=8 if scrub else 6,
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
        leaf_internode=0.0125 if scrub else 0.029,
        leaf_sky_alignment=0.64,
    )
    leaf_sizes = SCRUB_LEAF_SIZES if scrub else (
        (0.109, 0.065), (0.135, 0.083), (0.102, 0.056), (0.121, 0.074),
    )
    length, width = leaf_sizes[form]
    blade = Blade(
        length=length,
        width=width,
        widest=0.43,
        fold=0.21,
        bend=0.065,
        petiole=0.008,
        lobes=0,
    )
    plan = PlantPlan(8423 + 71 * form, (stem, limbs, shoots, tips), (blade,))
    products = geometry(plan, step, has_stem=True, species="regrowth")
    foliage = "shrub leaves" if scrub and form % 2 else "woodland low leaves"
    meshes = {
        "shrub wood": tuple(map(np.asarray, products["regrowth bark"])),
        foliage: tuple(map(np.asarray, products["foliage"])),
    }
    vertices = np.concatenate([product[0] for product in meshes.values()])
    radius = np.linalg.norm(vertices[:, :2], axis=1).max()
    height = vertices[:, 2].max()
    return meshes, radius, height


@cache
def conifer_prototype(taxon, form, step):
    recipe = CONIFER_TAXA[taxon]
    plant = recipe.plan(0)
    if form:
        plant = replace(plant, wood=replace(plant.wood, seed=plant.wood.seed + 757))
    meshes = geometry(plant, step, has_stem=True, species=recipe.SPECIES)
    vertices = np.concatenate([product[0] for product in meshes.values()])
    return meshes, np.linalg.norm(vertices[:, :2], axis=1).max(), vertices[:, 2].max()


def surveyed_regrowth(
    survey, source, domain, cover, surfaces, eye, seed, *, eye_route=None, focal_pixels=None,
):
    if domain is None or domain.is_empty:
        return
    if survey.sparse_tree is not None:
        yield from sparse_trees(survey, source, domain, cover, surfaces, eye, STAND_REACH_M, eye_route)
        return
    corners = (survey.corners - [source.lon, source.lat]) * source.metres
    lower = np.maximum(corners.min(axis=0), -STAND_REACH_M)
    upper = np.minimum(corners.max(axis=0), STAND_REACH_M)
    if np.any(lower >= upper):
        return
    centre = (lower + upper) / 2
    spacing = 1.75 if survey.scrub else SITE_SPACING_M
    radius = np.linalg.norm(upper - centre) + spacing
    batches = list(
        tile_sites(
            source, centre, radius, seed ^ 0x65B8, density=0.80, cell_size=4,
            footprint=domain,
        )
    )
    if not batches:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*batches, strict=True))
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
    stature = 0.90 + 0.20 * np.mod(13 * marks[:, 1], 1) if survey.direct_height else (
        1.08 + 0.25 * np.mod(13 * marks[:, 1], 1)
    )
    target = marks[:, 3] * stature
    distance = (
        np.linalg.norm(xy - eye, axis=1)
        if eye_route is None
        else shapely.distance(shapely.points(xy), eye_route)
    )
    lods = np.searchsorted((13.0, 46.0), distance, side="right")
    prototypes = [
        tuple(regrowth_prototype(form, step, scrub=survey.scrub) for step in LEAF_STEPS)
        for form in range(4)
    ]
    conifer = survey.conifer
    if conifer is not None:
        taxon, start, end = conifer
        # This is a local composition prior. Heights bound stature while the
        # stable site mark selects an inferred growth form in the overlap.
        fraction = np.clip((marks[:, 3] - start) / (end - start), 0, 1)
        needled = np.mod(29 * marks[:, 0], 1) < fraction
        forms[needled] = 4 + forms[needled] % 2
        if needled.any():
            prototypes.extend(
                tuple(conifer_prototype(taxon, form, step) for step in CONIFER_STEPS)
                for form in range(2)
            )
    model = np.array([[prototype[1:] for prototype in lod] for lod in prototypes])
    radius = model[:, :, 0].max(axis=1)[forms]
    height = model[:, 1, 1][forms]
    preferred = target / height
    fitted = np.minimum(preferred, (clearance - 0.075) / radius)
    eligible = np.flatnonzero(fitted >= 0.72 * preferred)
    selected = eligible[spaced_sites(xy[eligible], marks[eligible, 0], spacing)]
    if survey.scrub and focal_pixels is not None:
        shrubs = selected[forms[selected] < len(SCRUB_LEAF_SIZES)]
        blade_width = np.asarray(SCRUB_LEAF_SIZES)[forms[shrubs], 1] * fitted[shrubs]
        projected_width = focal_pixels * blade_width / np.maximum(distance[shrubs], 0.1)
        # A magnified leaf still needs a small representation of its shoot.
        projected_lod = np.searchsorted((-5.5, -1.8), -projected_width)
        lods[shrubs] = np.minimum(lods[shrubs], projected_lod)
    for form, variants in enumerate(prototypes):
        for lod, (meshes, _, _) in enumerate(variants):
            group = selected[(forms[selected] == form) & (lods[selected] == lod)]
            if len(group):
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
