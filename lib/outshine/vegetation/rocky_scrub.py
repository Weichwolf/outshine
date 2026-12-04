"""Low dryland scrub, its rooting openings and filtered crown and litter cover."""

from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely
from scipy.spatial import cKDTree

from outshine.materials.palette import SURFACES
from outshine.sources.tiles import covering_tiles
from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.vegetation.landscape_cover import smooth_ramp
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants._xeric_shrub import xeric_shrub
from outshine.vegetation.plants.grewia import flavescens
from outshine.vegetation.woodland_sites import spaced_sites

ROOTABLE_MATERIALS = (*SOIL_MATERIALS, "scrub")
GEOMETRY_REACH_M = 145.0
GEOMETRY_FADE_M = 65.0
LITTER_COLOUR = (0.122, 0.079, 0.040)


def geometry_share(distance):
    return 1 - smooth_ramp(distance, GEOMETRY_FADE_M, GEOMETRY_REACH_M)


@dataclass(frozen=True)
class RockyScrub:
    cover: object
    domain: shapely.Geometry
    xy: np.ndarray
    radius: np.ndarray
    marks: np.ndarray
    named: np.ndarray
    sparse: np.ndarray

    @classmethod
    def place(cls, cover, domain, exposure, straw, seed):
        lower, upper = np.asarray(domain.bounds).reshape(2, 2)
        source = cover.source
        centre = (lower + upper) * 0.5
        reach = np.linalg.norm(upper - lower) * 0.5 + 1
        lon, lat = (source.lon, source.lat) + centre / source.metres
        tiles = covering_tiles(lat, lon, reach, 14)
        candidates = list(
            tile_sites(
                source,
                centre,
                reach,
                seed ^ 0x32DA,
                density=0.158,
                cell_size=8.0,
                footprint=domain,
                tiles=tiles,
            )
        )
        if not candidates:
            return None
        xy, marks = (np.concatenate(parts) for parts in zip(*candidates, strict=True))
        broad = patch_density(source, xy, seed ^ 0x0E34, scale=1.9)
        pockets = patch_density(source, xy, seed ^ 0xACD2, scale=0.53)
        patch = 0.72 * broad + 0.28 * pockets
        probability = exposure.sample(xy) * (0.024 + 0.91 * patch**1.56)
        planted = marks[:, 2] < probability
        xy, marks = xy[planted], marks[planted]
        radius = 0.31 + 0.76 * marks[:, 1] ** 0.83
        # Established crowns occupy larger openings among the young scrub.
        radius += 0.39 * (np.mod(53 * marks[:, 0], 1.0) < 0.17)
        clearance = shapely.distance(domain.boundary, shapely.points(xy))
        supported = clearance >= (radius + 0.16)
        xy, marks, radius = xy[supported], marks[supported], radius[supported]
        if not len(xy):
            return None
        spaced = spaced_sites(xy, marks[:, 0], 2 * radius + 0.43)
        xy, marks, radius = xy[spaced], marks[spaced], radius[spaced]
        lon, lat = cover.coordinates(xy)
        named = cover.atlas.native_mask(lat, lon, flavescens.TAXON_ID)
        named &= np.mod(23 * marks[:, 0], 1.0) < 0.64
        sparse = named & (
            np.mod(17 * marks[:, 1], 1.0) < max(0.0, (straw - 0.38) * 1.35)
        )
        return cls(cover, domain, xy, radius, marks, named, sparse)

    @cached_property
    def index(self):
        return cKDTree(self.xy)

    def grass_share(self, xy):
        """Lower grass establishment directly under established shrub crowns."""
        distance, nearest = self.index.query(xy)
        return 0.29 + 0.71 * smooth_ramp(distance / self.radius[nearest], 0.16, 1.10)

    def woody(self, surfaces, eye):
        distance = np.linalg.norm(self.xy - eye[:2], axis=1)
        visible = np.mod(self.marks[:, 0] * 43, 1.0) < geometry_share(distance)
        indexes = np.flatnonzero(visible)
        planted = rooted_open_sites(
            self.cover,
            surfaces,
            eye[:2],
            GEOMETRY_REACH_M,
            self.xy[visible],
            np.column_stack((self.marks[visible], indexes)),
            materials=ROOTABLE_MATERIALS,
            habitat=self.domain,
        )
        if planted is None:
            return
        xy, marks, height, clearance = planted
        indexes = marks[:, 3].astype(int)
        radius, named, sparse = (
            v[indexes] for v in (self.radius, self.named, self.sparse)
        )
        detailed = distance[indexes] < 20 + 8 * marks[:, 1]
        variant = np.floor(5 * np.mod(29 * marks[:, 0], 1)).astype(int)
        yaw = 2 * np.pi * marks[:, 1]
        for allowed, profile in (
            (False, "dry-rocky-scrub-1"),
            (True, flavescens.PROFILE),
        ):
            for high in (False, True):
                for thin in (False, True):
                    group = (named == allowed) & (detailed == high) & (sparse == thin)
                    group &= clearance > radius + 0.035
                    for form in np.unique(variant[group]):
                        selected = group & (variant == form)
                        prototype, reach = (
                            flavescens.crown(int(form), high, thin)
                            if allowed
                            else xeric_shrub("shrub", int(form), high, tree=False)
                        )
                        scale = radius[selected] / reach
                        variant_id = (int(high) * 2 + int(thin)) * 5 + int(form)
                        yield (
                            profile,
                            variant_id,
                            prototype,
                            np.column_stack(
                                (
                                    xy[selected],
                                    height[selected] - 0.012,
                                    yaw[selected],
                                    scale,
                                )
                            ),
                        )

    def overlay(self, grass, pitch, transform, eye, suitable):
        """Splat optical area from each unresolved shrub and its settled litter."""
        cell_xy = (self.xy - np.asarray(transform[:2])) / pitch - 0.5
        base = np.floor(cell_xy).astype(int)
        fraction = cell_xy - base
        distance = np.linalg.norm(self.xy - eye[:2], axis=1)
        unresolved = 1 - geometry_share(distance)
        area = np.pi * self.radius**2 / np.prod(pitch)
        foliage = area * unresolved * np.where(self.sparse, 0.35, 0.61)
        litter = area * np.where(self.sparse, 0.27, 0.16)
        green = np.where(
            self.named[:, None],
            SURFACES[flavescens.LEAVES][0],
            SURFACES["shrub leaves"][0],
        )
        cover = np.zeros_like(grass)
        litter_map = np.zeros(grass.shape[:2], dtype=np.float32)
        for corner in ((0, 0), (1, 0), (0, 1), (1, 1)):
            x, y = (base + corner).T
            weight = np.prod(np.where(corner, fraction, 1 - fraction), axis=1)
            valid = (0 <= x) & (x < grass.shape[1]) & (0 <= y) & (y < grass.shape[0])
            cell = (y[valid], x[valid])
            opacity = weight[valid] * foliage[valid]
            premultiplied = green[valid] * opacity[:, None]
            np.add.at(cover, cell, np.column_stack((premultiplied, opacity)))
            np.add.at(litter_map, cell, weight[valid] * litter[valid])
        foliage_share = -np.expm1(-cover[..., 3])
        cover *= np.divide(
            foliage_share,
            cover[..., 3],
            out=np.zeros_like(foliage_share),
            where=cover[..., 3] > 0,
        )[..., None]
        litter_share = -np.expm1(-litter_map)[..., None]
        grass = grass + (1 - grass[..., 3:4]) * litter_share * (*LITTER_COLOUR, 1.0)
        result = cover + (1 - cover[..., 3:4]) * grass
        result.reshape(-1, 4)[~suitable] = 0
        return result.astype(np.float32)
