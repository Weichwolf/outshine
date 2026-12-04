"""Procedural cover on exposed ground in mapped herbaceous wetlands."""

from dataclasses import dataclass
from functools import cache

import numpy as np
import shapely
from scipy.ndimage import gaussian_filter

from outshine.materials.palette import SURFACES
from outshine.terrain.exposure import TerrainExposure
from outshine.vegetation.floodplain_forest import PANTANAL, unresolved_crown_cover
from outshine.vegetation.graminoid import graminoid_tuft_mesh
from outshine.vegetation.landscape_cover import (
    CoverDetail,
    LandscapeCover,
    raster_window,
    reserved_routes,
    seasonal_grass_pixels,
    smooth_ramp,
)
from outshine.vegetation.open_cover import OPEN_SURFACES, rooted_open_sites
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites

REACH_M = 88.0
SUPPORTS = (*OPEN_SURFACES, "wetland", "scrub")
LANDSCAPE_SUPPORTS = frozenset((*SUPPORTS, "regional soil", "distant terrain"))
FLOODPLAIN_FLOORS = frozenset(("grass", "meadow", "scrub", "wetland"))
OPEN_CLASSES = (20, 30, 90)
OPEN_FEATURES = frozenset(("grass", "meadow", "scrub", "wetland"))
FRESH = "marsh grass blades"
STRAW = "marsh straw blades"


def open_ground(cover, water, xy, classes):
    """Keep satellite wetland evidence through compatible mapped land uses."""
    eligible = np.isin(classes, OPEN_CLASSES)
    for name, footprint in cover.overrides:
        if name not in OPEN_FEATURES:
            eligible &= ~shapely.intersects_xy(footprint, *xy.T)
    if not water.is_empty:
        eligible &= ~shapely.intersects_xy(water, *xy.T)
    return eligible


def season(source, sample, month):
    region = sample.ecoregion_id if sample is not None else None
    biome = sample.biome_id if sample is not None else None
    warm = biome in (1, 2, 3, 7) or (biome == 9 and abs(source.lat) < 32)
    if region == PANTANAL:
        # A seasonal live/dead mixture for exposed pasture. Stage is solved separately.
        return 1.0, (
            0.17,
            0.16,
            0.17,
            0.20,
            0.24,
            0.29,
            0.36,
            0.45,
            0.49,
            0.38,
            0.27,
            0.20,
        )[month - 1]
    northern_month = month if source.lat >= 0 else (month + 5) % 12 + 1
    growth = 0.5 - 0.5 * np.cos((northern_month - 1) * np.pi / 6)
    return (1.0, 0.23) if warm else (0.68 + 0.25 * growth, 0.71 - 0.55 * growth)


@cache
def tuft(tall, detailed, variant):
    mesh = graminoid_tuft_mesh(
        0xDA21 + 81 * variant + 313 * tall,
        blades=(12 if tall else 16) if detailed else (6 if tall else 7),
        segments=4 if detailed else 2,
        length_m=(0.37, 0.83) if tall else (0.19, 0.38),
        width_m=(0.008, 0.018) if tall else (0.010, 0.023),
        lean_rad=(0.09, 0.42) if tall else (0.46, 0.94),
        bend_rad=(0.44, 1.15) if tall else (0.80, 1.52),
    )
    vertices = mesh["vertices"] * (1.18, 1.18, 1.0)
    return (vertices, mesh["faces"]), np.linalg.norm(vertices[:, :2], axis=1).max()


@dataclass(frozen=True)
class HerbaceousWetland:
    cover: object
    water: shapely.Geometry
    field: TerrainExposure
    transform: tuple[float, float, float, float]
    stature: float
    straw: float

    @classmethod
    def from_scene(cls, cover, water_plan, sample, *, surveyed=()):
        if cover is None or (window := raster_window(cover, "worldcover")) is None:
            return None
        points, pitch, transform = window
        xy = points.reshape(-1, 2)
        lon, lat = cover.coordinates(xy)
        classes, _ = cover.atlas.land_cells(lat, lon)
        wet = classes == 90
        if not wet.any():
            return None
        if surveyed:
            lon, lat = cover.coordinates(np.array([points[0, 0], points[-1, -1]]))
            if cover.atlas.contains_observations(
                (lon[0], lat[0], lon[1], lat[1]), surveyed
            ):
                return None
        water = shapely.union_all([body.footprint for body in water_plan])
        shapely.prepare(water)
        wet[wet] = open_ground(cover, water, xy[wet], classes[wet])
        if not wet.any():
            return None
        weights = gaussian_filter(
            wet.reshape(points.shape[:2]).astype("f4"), 0.65, mode="constant"
        )
        stature, straw = season(cover.source, sample, cover.month)
        return cls(
            cover,
            water,
            TerrainExposure(weights, points[0, 0], pitch),
            transform,
            stature,
            straw,
        )

    def confidence(self, xy):
        weight = self.field.sample(xy)
        present = weight > 0.05
        if not present.any():
            return np.zeros_like(weight)
        lon, lat = self.cover.coordinates(xy[present])
        classes, _ = self.cover.atlas.land_cells(lat, lon)
        weight[present] *= open_ground(self.cover, self.water, xy[present], classes)
        weight[~present] = 0
        return smooth_ramp(weight, 0.07, 0.85)

    def patches(self, xy, seed):
        source = self.cover.source
        broad = patch_density(source, xy, seed ^ 0x81A2, scale=2.6)
        fine = patch_density(source, xy, seed ^ 0x9E35, scale=0.32)
        return 0.71 * broad + 0.29 * fine

    def landscape(self, seed, *, woodland_view=None, upland_grass=None):
        shape = self.field.weights.shape
        gx, gy = np.meshgrid(np.arange(shape[1]), np.arange(shape[0]))
        coarse = np.stack((gx, gy), axis=-1) * self.field.pitch + self.field.centre
        pixels = self.raster(
            coarse, self.field.pitch, seed, woodland_view=woodland_view,
            upland_grass=upland_grass,
        )
        window = raster_window(
            self.cover, "worldcover", reach_m=124, cells_per_degree=96000
        )
        detail = None
        if window is not None:
            points, pitch, transform = window
            detail = CoverDetail(
                self.raster(
                    points, pitch, seed, woodland_view=woodland_view, upland_grass=upland_grass,
                ),
                transform,
                (59.0, 114.0),
            )
        materials = LANDSCAPE_SUPPORTS
        if woodland_view is not None:
            materials |= {"forest floor"}
        return LandscapeCover(pixels, self.transform, materials, detail)

    def raster(self, points, pitch, seed, *, woodland_view=None, upland_grass=None):
        xy = points.reshape(-1, 2)
        weight = self.confidence(xy)
        bounds = (*(points[0, 0] - pitch / 2), *(points[-1, -1] + pitch / 2))
        reserved = reserved_routes(self.cover.source, xy, pitch, bounds)
        weight[reserved] = 0
        active = weight > 0
        patch = self.patches(xy[active], seed)
        weight = weight[active] * (0.76 + 0.23 * patch)
        fresh, straw = (np.asarray(SURFACES[name][0]) for name in (FRESH, STRAW))
        colour = ((1 - self.straw) * fresh + self.straw * straw) * (
            0.59 + 0.30 * patch[:, None]
        )
        pixels = np.zeros((len(xy), 4), dtype="f4")
        pixels[active, :3] = colour * weight[:, None]
        pixels[active, 3] = weight
        if woodland_view is not None:
            base = self.floodplain_cover(xy, seed, *woodland_view)
            pixels += (1 - pixels[:, 3:]) * base
            pixels[reserved] = 0
        pixels = gaussian_filter(
            pixels.reshape(*points.shape[:2], 4), (0.60, 0.60, 0), mode="constant"
        )
        if woodland_view is None and upland_grass is not None:
            straw, abundance = upland_grass
            grass = seasonal_grass_pixels(
                self.cover, points, pitch, seed, straw, abundance=abundance,
            )
            if grass is not None:
                blocked = reserved | shapely.intersects_xy(self.water, *xy.T)
                grass.reshape(-1, 4)[blocked] = 0
                pixels += (1 - pixels[..., 3:]) * (grass.astype("f4") / 255)
        pixels[[0, -1], :, :] = 0
        pixels[:, [0, -1], :] = 0
        return np.rint(255 * pixels).astype(np.uint8)

    def floodplain_cover(self, xy, seed, eye, focal_pixels):
        """Underlay of litter and short cover on a common sediment substrate."""
        lon, lat = self.cover.coordinates(xy)
        classes, _ = self.cover.atlas.land_cells(lat, lon)
        dry = np.isin(classes, (20, 30)) & open_ground(self.cover, self.water, xy, classes)
        wood = classes == 10
        for name, footprint in self.cover.overrides:
            if name not in OPEN_FEATURES and name != "wood":
                wood &= ~shapely.intersects_xy(footprint, *xy.T)
        if not self.water.is_empty:
            wood &= ~shapely.intersects_xy(self.water, *xy.T)
        pixels = np.zeros((len(xy), 4), dtype="f4")
        patch = self.patches(xy[dry], seed)
        live, dead = (np.asarray(SURFACES[name][0]) for name in (FRESH, STRAW))
        dry_colour = live + (0.28 + 0.52 * self.straw) * (dead - live)
        pixels[dry, 3] = 0.60 + 0.31 * patch
        pixels[dry, :3] = pixels[dry, 3:] * (0.69 + 0.27 * patch[:, None]) * dry_colour
        if wood.any():
            xyz = np.column_stack((xy[wood], np.zeros(np.count_nonzero(wood))))
            proxy = unresolved_crown_cover(xyz, eye, focal_pixels)[:, None]
            litter = np.asarray(SURFACES["forest floor"][0])
            canopy = np.asarray(SURFACES["regional wood"][0])
            pixels[wood, :3] = litter + proxy * (canopy - litter)
            pixels[wood, 3] = 1
        return pixels

    def sites(self, surfaces, eye, seed):
        candidates = list(
            tile_sites(
                self.cover.source,
                eye[:2],
                REACH_M,
                seed ^ 0x4BC1,
                density=21.0,
                cell_size=3,
            )
        )
        if not candidates:
            return None
        xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
        strength = self.confidence(xy)
        eligible = strength > 0
        xy, marks, strength = (values[eligible] for values in (xy, marks, strength))
        patch = self.patches(xy, seed)
        distance = np.linalg.norm(xy - eye[:2], axis=1)
        density = 1 - 0.90 * smooth_ramp(distance, 10, 44)
        keep = marks[:, 2] < strength * (0.44 + 0.54 * patch) * density
        marks = np.column_stack((marks, patch))
        rooted = rooted_open_sites(
            self.cover,
            surfaces,
            eye[:2],
            REACH_M,
            xy[keep],
            marks[keep],
            materials=SUPPORTS,
        )
        if rooted is not None and not self.water.is_empty:
            xy, _, _, clearance = rooted
            np.minimum(
                clearance,
                shapely.distance(self.water, shapely.points(xy)),
                out=clearance,
            )
        return rooted

    def batches(self, surfaces, eye, seed, *, snow_depth_m=0.0):
        rooted = self.sites(surfaces, eye, seed)
        if rooted is None:
            return
        xy, marks, heights, clearance = rooted
        angle, size, _, patch = marks.T
        distance = np.linalg.norm(xy - eye[:2], axis=1)
        heights -= 0.007 + snow_depth_m
        anchors = np.column_stack((xy, heights))
        tall = np.mod(29 * angle, 1) < 0.05 + 0.45 * patch**2
        detailed = np.mod(37 * size, 1) >= smooth_ramp(distance, 7, 17)
        dry = np.mod(19 * size, 1) < self.straw
        variants = (4 * size).astype(int)
        scale = self.stature * (0.68 + 0.54 * size + 0.20 * patch)
        scale *= 1 - smooth_ramp(distance, 58, REACH_M)
        for variant in range(4):
            for high in (False, True):
                _, radius = tuft(high, True, variant)
                fitted = np.minimum(scale, (clearance - 0.015) / radius)
                for detail in (False, True):
                    mesh, _ = tuft(high, detail, variant)
                    selected = (
                        (variants == variant) & (tall == high) & (detail == detailed)
                    )
                    selected &= (fitted > 0.19) & (
                        fitted * mesh[0][:, 2].max() > snow_depth_m
                    )
                    for material, phase in ((FRESH, ~dry), (STRAW, dry)):
                        keep = selected & phase
                        if keep.any():
                            yield (
                                material,
                                *scatter_mesh(
                                    mesh,
                                    anchors[keep],
                                    2 * np.pi * angle[keep],
                                    fitted[keep],
                                ),
                            )
