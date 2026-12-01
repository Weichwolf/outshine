"""Sparse spruce and low cover on documented North American peatland."""

from dataclasses import dataclass
from functools import cache

import numpy as np
import shapely
from scipy.ndimage import gaussian_filter

from outshine.vegetation.atlantic_bog import STRAW_BY_MONTH, bog_tuft
from outshine.vegetation.landscape_cover import (
    CoverDetail,
    LandscapeCover,
    raster_window,
    smooth_ramp,
)
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites
from outshine.vegetation.plants.chamaedaphne import calyculata
from outshine.vegetation.plants.picea import mariana
from outshine.vegetation.woodland import geometry
from outshine.vegetation.woodland_sites import spaced_sites

FEN = "CA-ON-WETLAND:Fen"
SWAMP = "CA-ON-WETLAND:Swamp"
PEATLAND_CLASSES = (FEN, SWAMP)
GROUND = ("ground", "grass", "meadow", "forest floor", "wetland", "scrub")
PEAT = np.array((0.085, 0.062, 0.039))
MOSS = np.array((0.152, 0.166, 0.063))
STRAW = np.array((0.226, 0.148, 0.070))


@cache
def spruce_template(form, step):
    return geometry(mariana.plan(form), step, has_stem=True, species=mariana.SPECIES)


@dataclass(frozen=True, slots=True)
class Peatland:
    cover: object
    channels: shapely.Geometry

    @classmethod
    def from_scene(cls, cover, water_bodies):
        if cover is None or mariana.TAXON_ID not in cover.atlas.species.records:
            return None
        source = cover.source
        lon, lat = cover.coordinates(np.array([[-250, -250], [250, 250]]))
        if not cover.atlas.contains_observations(
            (lon[0], lat[0], lon[1], lat[1]), PEATLAND_CLASSES,
        ):
            return None
        extent = shapely.box(-255, -255, 255, 255)
        mapped = shapely.union_all([
            body.footprint for body in water_bodies if extent.intersects(body.footprint)
        ])
        # Keep unresolved streams clear without widening fitted shorelines.
        allowance = mapped.buffer(2.0)
        unresolved = shapely.union_all([
            line.difference(allowance).buffer(
                5.0 if tags.get("class") == "river" else 1.8, quad_segs=3,
            )
            for layer, line, tags in source.features
            if layer == "waterway" and tags.get("brunnel") != "tunnel" and extent.intersects(line)
        ])
        channels = mapped.union(unresolved)
        shapely.prepare(channels)
        return cls(cover, channels)

    def classes(self, xy):
        lon, lat = self.cover.coordinates(xy)
        atlas = self.cover.atlas
        indices, _ = atlas.observed_cells(lat, lon)
        return atlas.observation_mask(indices, (FEN,)), atlas.observation_mask(indices, (SWAMP,))

    def contains(self, xy):
        fen, swamp = self.classes(xy)
        return fen | swamp

    def available_ground(self, xy):
        return ~shapely.intersects_xy(self.channels, *xy.T)

    def hummocks(self, xy, seed):
        source = self.cover.source
        patches = patch_density(source, xy, seed ^ 0x9587, scale=0.37)
        local = patch_density(source, xy, seed ^ 0x6493, scale=1.3)
        return 0.66 * patches + 0.34 * local

    def pixels(self, grid, seed):
        xy = grid.reshape(-1, 2)
        fen, swamp = self.classes(xy)
        eligible = fen | swamp
        pixels = np.zeros((len(xy), 4))
        if not eligible.any():
            return pixels.reshape(*grid.shape[:2], 4)
        points = xy[eligible]
        mound = self.hummocks(points, seed)
        growth = smooth_ramp(mound, 0.24, 0.69)
        warm = STRAW_BY_MONTH[self.cover.month - 1] * np.where(swamp[eligible], 0.62, 1)
        plants = MOSS + (STRAW - MOSS) * warm[:, None]
        base = PEAT + (plants - PEAT) * (0.29 + 0.71 * growth[:, None])
        channel = ~self.available_ground(points)
        base[channel] *= 0.68
        pixels[eligible, :3] = base
        pixels[eligible, 3] = 1
        return pixels.reshape(*grid.shape[:2], 4)

    def landscape(self, seed):
        window = raster_window(self.cover, "observed_vegetation")
        if window is None:
            return None
        grid, _, transform = window
        coarse = gaussian_filter(self.pixels(grid, seed), (0.78, 0.78, 0))
        if not coarse[..., 3].any():
            return None
        fine_window = raster_window(
            self.cover, "observed_vegetation", reach_m=118, cells_per_degree=96_000,
        )
        detail = None
        if fine_window is not None:
            fine_grid, _, fine_transform = fine_window
            fine = gaussian_filter(self.pixels(fine_grid, seed), (0.55, 0.55, 0))
            fine[[0, -1], :] = 0
            fine[:, [0, -1]] = 0
            detail = CoverDetail(np.rint(255 * fine).astype(np.uint8), fine_transform, (68, 112))
        return LandscapeCover(
            np.rint(255 * coarse).astype(np.uint8),
            transform, frozenset((*GROUND, "regional soil", "regional wood")), detail,
        )

    def candidates(self, centre, seed, *, reach, density, cell_size):
        chunks = list(tile_sites(
            self.cover.source, centre, reach, seed, density=density, cell_size=cell_size,
        ))
        if not chunks:
            return np.empty((0, 2)), np.empty((0, 3))
        xy, marks = (np.concatenate(values) for values in zip(*chunks, strict=True))
        return xy, marks

    def woody(self, surfaces, eye, seed, focal_pixels):
        centre, reach = eye[:2], 248.0
        xy, marks = self.candidates(centre, seed ^ 0x68E1, reach=reach, density=0.035, cell_size=16)
        fen, swamp = self.classes(xy)
        keep = (
            (fen | swamp) & self.available_ground(xy)
            & (np.linalg.norm(xy - centre, axis=1) < reach)
        )
        xy, marks, swamp = xy[keep], marks[keep], swamp[keep]
        lon, lat = self.cover.coordinates(xy)
        height_patch = self.hummocks(xy, seed)
        native = self.cover.atlas.native_mask(lat, lon, mariana.TAXON_ID)
        probability = np.where(swamp, 0.37 + 0.55 * height_patch, 0.01 + 0.14 * height_patch**3)
        keep = native & (marks[:, 2] < probability)
        xy, marks, swamp = xy[keep], marks[keep], swamp[keep]
        if not len(xy):
            return
        keep = spaced_sites(xy, marks[:, 2], 2.35)
        proposals = np.column_stack((marks, swamp))
        rooted = rooted_open_sites(
            self.cover, surfaces, centre, reach, xy[keep], proposals[keep], materials=GROUND,
        )
        if rooted is None:
            return
        xy, marks, heights, clearance = rooted
        form = (marks[:, 3] > 0) & (marks[:, 0] >= 0.45)
        size = 0.58 + 0.66 * marks[:, 1]
        allowed = clearance > np.where(form, 1.1, 0.62) * size
        distance = np.hypot(np.linalg.norm(xy - centre, axis=1), heights - eye[2])
        pixels = focal_pixels * mariana.NEEDLE_LENGTH_M * size / np.maximum(distance, 1)
        steps = np.select((pixels > 3.4, pixels > 1.1, pixels > 0.36), (1, 4, 16), default=32)
        poses = np.column_stack((xy, heights - 0.036, 2 * np.pi * marks[:, 0], size))
        for age in (0, 1):
            for step in np.unique(steps[allowed & (form == age)]):
                mask = allowed & (form == age) & (steps == step)
                yield mariana.SPECIES, step, spruce_template(age, step), poses[mask]

    def field(self, surfaces, eye, seed, snow_depth_m):
        reach = 47.0
        xy, marks = self.candidates(eye[:2], seed ^ 0xF844, reach=reach, density=6, cell_size=3)
        keep = self.contains(xy) & self.available_ground(xy)
        xy, marks = xy[keep], marks[keep]
        growth = smooth_ramp(self.hummocks(xy, seed), 0.13, 0.70)
        distance = np.linalg.norm(xy - eye[:2], axis=1)
        fade = 1 - smooth_ramp(distance, 32, reach)
        keep = marks[:, 2] < (0.11 + 0.81 * growth) * fade
        rooted = rooted_open_sites(
            self.cover, surfaces, eye[:2], reach, xy[keep], marks[keep], materials=GROUND,
        )
        if rooted is None:
            return
        xy, marks, heights, clearance = rooted
        mesh = bog_tuft()
        radius = np.linalg.norm(mesh[0][:, :2], axis=1).max()
        scale = np.minimum(0.59 + 1.11 * marks[:, 1], clearance / radius)
        visible = (scale > 0.42) & (mesh[0][:, 2].max() * scale > snow_depth_m)
        dry = marks[:, 0] <= STRAW_BY_MONTH[self.cover.month - 1]
        anchors = np.column_stack((xy, heights - 0.008))
        phase = 2 * np.pi * np.mod(23 * marks[:, 0], 1)
        for material, group in (("bog grass blades", ~dry), ("bog grass straw", dry)):
            keep = visible & group
            if keep.any():
                yield material, *scatter_mesh(mesh, anchors[keep], phase[keep], scale[keep])

    def shrubs(self, surfaces, eye, seed, snow_depth_m):
        reach = 67.0
        xy, marks = self.candidates(eye[:2], seed ^ 0xFDC7, reach=reach, density=3.6, cell_size=4)
        keep = self.contains(xy) & self.available_ground(xy)
        xy, marks = xy[keep], marks[keep]
        lon, lat = self.cover.coordinates(xy)
        native = self.cover.atlas.native_mask(lat, lon, calyculata.TAXON_ID)
        mound = smooth_ramp(self.hummocks(xy, seed), 0.25, 0.72)
        fade = 1 - smooth_ramp(np.linalg.norm(xy - eye[:2], axis=1), 49, reach)
        keep = native & (marks[:, 2] < (0.09 + 0.88 * mound) * fade)
        rooted = rooted_open_sites(
            self.cover, surfaces, eye[:2], reach, xy[keep], marks[keep], materials=GROUND,
        )
        if rooted is None:
            return
        xy, marks, heights, clearance = rooted
        detailed = np.linalg.norm(xy - eye[:2], axis=1) < 13.0
        bronze = marks[:, 1] < 0.83 * STRAW_BY_MONTH[self.cover.month - 1]
        phase = 2 * np.pi * np.mod(13 * marks[:, 0], 1)
        forms = marks[:, 0] > 0.46
        for form in (0, 1):
            for close in (False, True):
                mesh, radius = calyculata.geometry(form, close)
                scale = np.minimum(0.68 + 0.68 * marks[:, 1], clearance / radius)
                group = (forms == form) & (close == detailed)
                group &= (scale >= 0.48) & (0.32 * scale > snow_depth_m)
                poses = np.column_stack((xy, heights - 0.018, phase, scale))
                for material, matched in ((calyculata.AUTUMN, bronze), (calyculata.FOLIAGE, ~bronze)):
                    keep = group & matched
                    if not keep.any():
                        continue
                    meshes = {
                        calyculata.BARK: mesh[calyculata.BARK],
                        material: mesh[calyculata.FOLIAGE],
                    }
                    yield calyculata.SPECIES, 1 if close else 16, meshes, poses[keep]
