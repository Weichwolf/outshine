"""Procedural cover on mapped Atlantic and mountain blanket peat."""

from dataclasses import dataclass
from functools import cache

import numpy as np
import shapely
from scipy.ndimage import gaussian_filter

from outshine.terrain.open_trails import TRAIL_BLEND_TARGETS

from .graminoid import graminoid_tuft_mesh
from .landscape_cover import CoverDetail, LandscapeCover, raster_window, smooth_ramp
from .open_cover import rooted_open_sites
from .plant_sites import patch_density, scatter_mesh, tile_sites

ATLANTIC_BLANKET_BOG = "IE-IPSM:2"
MOUNTAIN_BLANKET_BOG = "IE-IPSM:3"
BLANKET_PEAT = frozenset((ATLANTIC_BLANKET_BOG, MOUNTAIN_BLANKET_BOG))
IRISH_PEAT_BOUNDS = (-11.0, 51.3, -5.9, 55.5)
PEAT_SURFACES = ("ground", "grass", "meadow", "scrub", "wetland", "regional soil")
PEAT = np.array((0.064, 0.042, 0.025))
MOSS = np.array((0.103, 0.127, 0.042))
GREEN = np.array((0.076, 0.170, 0.034))
STRAW = np.array((0.226, 0.179, 0.093))
STRAW_BY_MONTH = (
    0.87,
    0.87,
    0.82,
    0.72,
    0.56,
    0.42,
    0.34,
    0.35,
    0.51,
    0.68,
    0.81,
    0.87,
)


@cache
def bog_tuft():
    mesh = graminoid_tuft_mesh(
        120397, blades=9, segments=3, length_m=(0.12, 0.26), width_m=(0.006, 0.011)
    )
    return mesh["vertices"], mesh["faces"]


@dataclass(frozen=True, slots=True)
class AtlanticBlanketBog:
    cover: object
    water: shapely.Geometry

    @classmethod
    def from_scene(cls, cover, bodies):
        if cover is None or not BLANKET_PEAT.intersection(
            getattr(cover.atlas, "geology_indices", ())
        ):
            return None
        west, south, east, north = IRISH_PEAT_BOUNDS
        if not (
            west <= cover.source.lon <= east and south <= cover.source.lat <= north
        ):
            return None
        extent = shapely.box(-180, -180, 180, 180)
        wet = shapely.union_all(
            [body.footprint for body in bodies if body.footprint.intersects(extent)]
        )
        shapely.prepare(wet)
        return cls(cover, wet)

    def contains(self, xy):
        lon, lat = self.cover.coordinates(xy)
        atlas = self.cover.atlas
        soil = atlas.geology_cells(lat, lon)
        allowed = atlas.geology_mask(soil, BLANKET_PEAT)
        if allowed.any():
            points = xy[allowed]
            land, _ = self.cover.land_cells(points, include_wetland=True)
            allowed[allowed] = np.isin(land, (20, 30, 90, 100)) & (
                ~shapely.intersects_xy(self.water, *points.T)
            )
        return allowed

    def fields(self, xy, seed):
        source = self.cover.source
        hummocks = patch_density(source, xy, seed ^ 0x1BF9, scale=0.69)
        fine = patch_density(source, xy, seed ^ 0x418C, scale=0.17)
        scatter = patch_density(source, xy, seed ^ 0x7D15, scale=0.073)
        texture = 0.31 * hummocks + 0.45 * fine + 0.24 * scatter
        damp = 1 - smooth_ramp(texture, 0.24, 0.65)
        if not self.water.is_empty:
            points = shapely.points(xy)
            near = shapely.dwithin(self.water, points, 3.0)
            distance = shapely.distance(self.water, points[near])
            damp[near] = np.maximum(damp[near], 1 - smooth_ramp(distance, 0.2, 3.0))
        tuft_cover = smooth_ramp(texture, 0.23, 0.67)
        tuft_cover *= 1 - 0.58 * damp
        straw = np.clip(
            STRAW_BY_MONTH[self.cover.month - 1] + 0.51 * (hummocks - 0.5), 0, 1
        )
        return damp, tuft_cover, straw

    def pixels(self, points, seed, sigma):
        xy = points.reshape(-1, 2)
        allowed = self.contains(xy)
        rgba = np.zeros((len(xy), 4))
        if allowed.any():
            damp, tuft_cover, straw = self.fields(xy[allowed], seed)
            floor = MOSS + 0.72 * (PEAT - MOSS) * damp[:, None] ** 1.7
            grass = GREEN + (STRAW - GREEN) * straw[:, None]
            rgba[allowed, :3] = 0.95 * (floor + (grass - floor) * tuft_cover[:, None])
            rgba[allowed, 3] = 0.95
        raster = gaussian_filter(rgba.reshape(*points.shape[:2], 4), (sigma, sigma, 0))
        raster[[0, -1], :] = 0
        raster[:, [0, -1]] = 0
        return np.rint(255 * raster).astype(np.uint8)

    def landscape(self, seed):
        window = raster_window(self.cover, "geology")
        if window is None:
            return None
        points, _, transform = window
        pixels = self.pixels(points, seed, 1.15)
        if not pixels[..., 3].any():
            return None
        resolution = 144_000
        source = self.cover.source
        origin = np.array((source.lon, source.lat))
        pitch = source.metres / resolution
        start = np.floor(origin * resolution - 123 / pitch)
        end = np.ceil(origin * resolution + 123 / pitch)
        corner = (start / resolution - origin) * source.metres
        width, height = (end - start).astype(int)
        east, north = np.meshgrid(
            corner[0] + (np.arange(width) + 0.5) * pitch[0],
            corner[1] + (np.arange(height) + 0.5) * pitch[1],
        )
        samples = self.pixels(np.stack((east, north), axis=-1), seed, 0.56)
        scale = tuple(1 / (np.array((width, height)) * pitch))
        detail = CoverDetail(samples, (*corner, *scale), (78, 120))
        return LandscapeCover(
            pixels, transform, frozenset((*PEAT_SURFACES, *TRAIL_BLEND_TARGETS)), detail
        )

    def batches(self, surfaces, eye, seed, *, snow_depth_m=0.0):
        reach = 31.0
        sites = list(
            tile_sites(
                self.cover.source,
                eye[:2],
                reach,
                seed ^ 0x1D73,
                density=10,
                cell_size=2,
            )
        )
        if not sites:
            return
        xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
        allowed = self.contains(xy)
        xy, marks = xy[allowed], marks[allowed]
        if not len(xy):
            return
        _, tuft_cover, straw = self.fields(xy, seed)
        distance = np.linalg.norm(xy - eye[:2], axis=1)
        fade = 1 - smooth_ramp(distance, 12, reach)
        present = marks[:, 2] < (0.08 + 0.83 * tuft_cover) * fade
        marked = np.column_stack((marks, tuft_cover, straw))
        rooted = rooted_open_sites(
            self.cover,
            surfaces,
            eye[:2],
            reach,
            xy[present],
            marked[present],
            materials=PEAT_SURFACES,
        )
        if rooted is None:
            return
        xy, marks, heights, clearance = rooted
        mesh = bog_tuft()
        radius = np.linalg.norm(mesh[0][:, :2], axis=1).max()
        scale = np.minimum(
            0.46 + 0.95 * marks[:, 3] + 0.38 * marks[:, 0], clearance / radius
        )
        visible = (scale > 0.4) & (scale * mesh[0][:, 2].max() > snow_depth_m)
        anchors = np.column_stack((xy, heights - snow_depth_m - 0.005))
        dry = marks[:, 1] < marks[:, 4]
        angles = 2 * np.pi * marks[:, 0]
        for material, group in (("bog grass blades", ~dry), ("bog grass straw", dry)):
            keep = visible & group
            if keep.any():
                yield (
                    material,
                    *scatter_mesh(mesh, anchors[keep], angles[keep], scale[keep]),
                )
