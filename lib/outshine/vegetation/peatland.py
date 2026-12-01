"""Sparse spruce and low cover on documented North American peatland."""

from dataclasses import dataclass
from functools import cache

import numpy as np
import shapely
from scipy.ndimage import gaussian_filter

from outshine.materials.channel_bank import CHANNEL_BANK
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
LOW_GROUND = (*GROUND, CHANNEL_BANK)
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

    def shore_distance(self, xy, reach=3.4):
        points = shapely.points(xy)
        near = shapely.dwithin(self.channels, points, reach)
        distance = np.full(len(xy), reach)
        distance[near] = shapely.distance(self.channels, points[near])
        return distance

    def low_cover(self, xy, seed, shore_distance):
        hummock = self.hummocks(xy, seed)
        colony = patch_density(self.cover.source, xy, seed ^ 0xE714, scale=1.9)
        wet = (1 - smooth_ramp(shore_distance, 0.22, 3.4)) * (1 - 0.46 * hummock)
        shrub = smooth_ramp(0.63 * hummock + 0.37 * colony, 0.20, 0.64) * (1 - 0.78 * wet)
        lon, lat = self.cover.coordinates(xy)
        shrub *= self.cover.atlas.native_mask(lat, lon, calyculata.TAXON_ID)
        straw = STRAW_BY_MONTH[self.cover.month - 1]
        bronze = np.clip(0.05 + 1.03 * straw + 0.45 * (colony - 0.5), 0, 1)
        sedge = (0.17 + 0.65 * smooth_ramp(hummock, 0.16, 0.66)) * (1 - 0.85 * shrub)
        sedge += 0.66 * wet
        return shrub, bronze, np.clip(sedge, 0, 1), straw * (1 - 0.67 * wet)

    def pixels(self, grid, seed):
        xy = grid.reshape(-1, 2)
        fen, swamp = self.classes(xy)
        eligible = fen | swamp
        pixels = np.zeros((len(xy), 4))
        if not eligible.any():
            return pixels.reshape(*grid.shape[:2], 4)
        points = xy[eligible]
        shore = self.shore_distance(points)
        shrub, bronze, sedge, straw = self.low_cover(points, seed, shore)
        green, autumn = (
            np.asarray(calyculata.MATERIALS[name].colour)
            for name in (calyculata.FOLIAGE, calyculata.AUTUMN)
        )
        grass = MOSS + (STRAW - MOSS) * straw[:, None]
        leaves = green + (autumn - green) * bronze[:, None]
        base = PEAT + (grass - PEAT) * sedge[:, None]
        base += (leaves * 0.78 - base) * shrub[:, None]
        base[shore == 0] = 0.63 * PEAT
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
            transform, frozenset((*LOW_GROUND, "regional soil", "regional wood")), detail,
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
        reach = 56.0
        xy, marks = self.candidates(eye[:2], seed ^ 0xF844, reach=reach, density=7, cell_size=3)
        keep = self.contains(xy) & self.available_ground(xy)
        xy, marks = xy[keep], marks[keep]
        shore = self.shore_distance(xy)
        _, _, sedge, straw = self.low_cover(xy, seed, shore)
        distance = np.linalg.norm(xy - eye[:2], axis=1)
        fade = 1 - smooth_ramp(distance, 41, reach)
        keep = marks[:, 2] < sedge * fade
        marks = np.column_stack((marks, shore, straw))
        rooted = rooted_open_sites(
            self.cover, surfaces, eye[:2], reach, xy[keep], marks[keep], materials=LOW_GROUND,
        )
        if rooted is None:
            return
        xy, marks, heights, clearance = rooted
        phase_mark, size_mark, _, shore, straw = marks.T
        mesh = bog_tuft()
        radius = np.linalg.norm(mesh[0][:, :2], axis=1).max()
        scale = np.minimum(0.59 + 1.11 * size_mark, np.minimum(clearance, shore) / radius)
        visible = (scale > 0.42) & (mesh[0][:, 2].max() * scale > snow_depth_m)
        dry = phase_mark <= straw
        anchors = np.column_stack((xy, heights - 0.008))
        phase = 2 * np.pi * np.mod(23 * phase_mark, 1)
        for material, group in (("bog grass blades", ~dry), ("bog grass straw", dry)):
            keep = visible & group
            if keep.any():
                yield material, *scatter_mesh(mesh, anchors[keep], phase[keep], scale[keep])

    def shrubs(self, surfaces, eye, seed, snow_depth_m, focal_pixels):
        reach = 89.0
        xy, marks = self.candidates(eye[:2], seed ^ 0xFDC7, reach=reach, density=7.8, cell_size=4)
        keep = self.contains(xy) & self.available_ground(xy)
        xy, marks = xy[keep], marks[keep]
        shore = self.shore_distance(xy)
        colony, bronze, _, _ = self.low_cover(xy, seed, shore)
        fade = 1 - smooth_ramp(np.linalg.norm(xy - eye[:2], axis=1), 63, reach)
        keep = marks[:, 2] < colony * fade
        marks = np.column_stack((marks, shore, colony, bronze))
        rooted = rooted_open_sites(
            self.cover, surfaces, eye[:2], reach, xy[keep], marks[keep], materials=LOW_GROUND,
        )
        if rooted is None:
            return
        xy, marks, heights, clearance = rooted
        phase_mark, size_mark, _, shore, colony, bronze_fraction = marks.T
        clearance = np.minimum(clearance, shore)
        distance = np.hypot(np.linalg.norm(xy - eye[:2], axis=1), heights - eye[2])
        size = 0.66 + 0.63 * size_mark + 0.21 * colony
        pixels = focal_pixels * calyculata.LEAF_LENGTH_M * size / np.maximum(distance, 1)
        lod = np.select((pixels > 5.8, pixels > 1.55), (0, 28), default=96)
        bronze = np.mod(11 * phase_mark, 1) < bronze_fraction
        phase = 2 * np.pi * np.mod(13 * phase_mark, 1)
        forms = phase_mark > 0.46
        for form in (0, 1):
            for step in np.unique(lod[forms == form]):
                mesh, radius = calyculata.geometry(form, step)
                scale = np.minimum(size, clearance / radius)
                group = (forms == form) & (lod == step)
                height = mesh[calyculata.FOLIAGE][0][:, 2].max()
                group &= (scale >= 0.40) & (height * scale > snow_depth_m + 0.018)
                poses = np.column_stack((xy, heights - 0.018, phase, scale))
                for material, matched in ((calyculata.AUTUMN, bronze), (calyculata.FOLIAGE, ~bronze)):
                    keep = group & matched
                    if not keep.any():
                        continue
                    meshes = {material: mesh[calyculata.FOLIAGE]}
                    if calyculata.BARK in mesh:
                        meshes[calyculata.BARK] = mesh[calyculata.BARK]
                    yield calyculata.SPECIES, int(step) or 1, meshes, poses[keep]
