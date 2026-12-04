"""Root seasonally cured grass in observed soil pockets across rocky outcrops."""

from dataclasses import dataclass
from functools import cache, cached_property

import numpy as np
import shapely

from outshine.materials.palette import SURFACES
from outshine.terrain.exposure import PolygonExposure
from outshine.terrain.mineral_surfaces import MINERAL_SURFACES, WEATHERED_GRANITE
from outshine.water.shore_grade import smoothstep

from .graminoid import graminoid_tuft_mesh
from .grass_season import calendar_day
from .landscape_cover import LandscapeCover, geographic_cover_grid, smooth_ramp
from .open_cover import rooted_open_sites
from .plant_sites import patch_density, scatter_mesh, tile_sites
from .plants.heteropogon import contortus
from .rocky_scrub import ROOTABLE_MATERIALS, RockyScrub
from .woodland_sites import stem_reservations

PROFILE = "seasonally-dry-rocky-grassland"
GEOMETRY_REACH_M = 74.0
GEOMETRY_FADE_M = 25.0
ROOTS_PER_M2 = 18.0
HABITAT_REACH_M = 9500.0
CONTORTUS_SHARE = 0.23
MATERIALS = frozenset(
    (
        *ROOTABLE_MATERIALS,
        "regional soil",
        "regional wood",
        "distant terrain",
        *(
            mixed
            for (_, target), mixed in MINERAL_SURFACES.items()
            if target == WEATHERED_GRANITE
        ),
    )
)


def summer_rain_straw(time, latitude):
    """Cure from April into winter, with the rainfall season phase reversed north."""
    day = calendar_day(time.month, time.day)
    phase = (day - calendar_day(11, 7) + (182 if latitude > 0 else 0)) % 365
    growth = smooth_ramp(phase, 0, 60) * (1 - smooth_ramp(phase, 152, 205))
    return 0.92 - 0.72 * growth


def geometry_share(distance):
    return 1 - smooth_ramp(distance, GEOMETRY_FADE_M, GEOMETRY_REACH_M)


@cache
def pocket_tuft(variant, detailed, dry):
    """Represent narrow-bladed companion grasses where the species is unresolved."""
    mesh = graminoid_tuft_mesh(
        0x7A53 + variant,
        22 if detailed else 9,
        5 if detailed else 3,
        length_m=(0.13, 0.39),
        width_m=(0.0040, 0.0085) if detailed else (0.006, 0.012),
        lean_rad=(0.26, 0.74),
        bend_rad=(0.77, 1.82),
    )
    return {
        "savanna straw blades" if dry else "savanna grass blades": (
            mesh["vertices"],
            mesh["faces"],
        )
    }


@dataclass(frozen=True)
class RockyGrassland:
    cover: object
    exposure: PolygonExposure
    domain: shapely.Geometry
    straw: float
    seed: int

    @classmethod
    def from_scene(cls, cover, time, seed, features, excluded):
        if cover is None:
            return None
        source = cover.source
        lon, lat = np.array((source.lon, source.lat))
        dx, dy = HABITAT_REACH_M / source.metres
        window = shapely.box(lon - dx, lat - dy, lon + dx, lat + dy)
        footprint = shapely.union_all(
            [
                shapely.transform(shape, lambda points: source.metric(*points.T))
                for profile, shape in cover.atlas.rocky_grasslands(window)
                if profile == PROFILE
            ]
        )
        if not footprint.area:
            return None
        reach = HABITAT_REACH_M
        local = footprint.intersection(shapely.box(-reach, -reach, reach, reach))
        if not local.area:
            return None
        reserved = stem_reservations(features, local.envelope.buffer(6), margin=0.24)
        domain = local.difference(shapely.union_all((reserved, excluded)))
        if not domain.area:
            return None
        shapely.prepare(domain)
        return cls(
            cover,
            PolygonExposure(footprint, footprint.boundary, 10.0),
            domain,
            summer_rain_straw(time, source.lat),
            seed,
        )

    @property
    def source(self):
        return self.cover.source

    def contains(self, xy):
        return shapely.intersects_xy(self.domain, *xy.T)

    @cached_property
    def scrub(self):
        return RockyScrub.place(
            self.cover, self.domain, self.exposure, self.straw, self.seed
        )

    def fields(self, xy):
        """Root acceptance and cured fraction shared by geometry and optical cover."""
        density, dry = np.zeros(len(xy)), np.zeros(len(xy))
        eligible = self.contains(xy)
        if not eligible.any():
            return density, dry
        points = xy[eligible]
        broad = patch_density(self.source, points, self.seed ^ 0xE263, scale=1.10)
        fine = patch_density(self.source, points, self.seed ^ 0x94DE, scale=0.37)
        patch = 0.67 * broad + 0.33 * fine
        pockets = smoothstep(np.clip((patch - 0.31) / 0.39, 0, 1))
        density[eligible] = self.exposure.sample(points) * (0.023 + 0.88 * pockets)
        if self.scrub is not None:
            density[eligible] *= self.scrub.grass_share(points)
        dry[eligible] = np.clip(self.straw + 0.17 * (0.56 - pockets), 0, 1)
        return density, dry

    def named_fraction(self, xy):
        lon, lat = self.cover.coordinates(xy)
        native = self.cover.atlas.native_mask(lat, lon, contortus.TAXON_ID)
        return CONTORTUS_SHARE * native

    def batches(self, surfaces, eye, *, snow_depth_m=0.0):
        if self.domain.distance(shapely.Point(eye[:2])) >= GEOMETRY_REACH_M:
            return
        batches = list(
            tile_sites(
                self.source,
                eye[:2],
                GEOMETRY_REACH_M,
                self.seed ^ 0xA29D,
                density=ROOTS_PER_M2,
                cell_size=3.0,
                footprint=self.domain,
            )
        )
        if not batches:
            return
        xy, marks = (np.concatenate(parts) for parts in zip(*batches, strict=True))
        density, _ = self.fields(xy)
        share = geometry_share(np.linalg.norm(xy - eye[:2], axis=1))
        selected = marks[:, 2] < density * share
        supported = rooted_open_sites(
            self.cover,
            surfaces,
            eye[:2],
            GEOMETRY_REACH_M,
            xy[selected],
            marks[selected],
            materials=ROOTABLE_MATERIALS,
            habitat=self.domain,
        )
        if supported is None:
            return
        xy, marks, heights, clearance = supported
        _, dry = self.fields(xy)
        named = np.mod(19 * marks[:, 0], 1.0) < self.named_fraction(xy)
        cured = marks[:, 1] < dry
        variants = np.floor(5 * np.mod(41 * marks[:, 1], 1.0)).astype(int)
        size = 0.48 + 0.86 * np.mod(13 * marks[:, 1], 1.0) ** 0.78
        distance = np.linalg.norm(xy - eye[:2], axis=1)
        detailed = distance < 18.0 + 5.0 * marks[:, 0]
        anchors = np.column_stack((xy, heights - snow_depth_m))
        yaw = marks[:, 0] * (2 * np.pi)
        for plant, recipe in ((False, pocket_tuft), (True, contortus.crown)):
            for near in (False, True):
                for straw in (False, True):
                    group = (named == plant) & (detailed == near) & (cured == straw)
                    for variant in np.unique(variants[group]):
                        use = group & (variants == variant)
                        meshes = recipe(int(variant), near, straw)
                        radius = max(
                            np.linalg.norm(points[:, :2], axis=1).max()
                            for points, _ in meshes.values()
                        )
                        scale = np.minimum(size, (clearance - 0.025) / radius)
                        use &= scale > 0.40
                        for name, (points, faces) in meshes.items():
                            visible = use & (points[:, 2].max() * scale > snow_depth_m)
                            if visible.any():
                                yield (
                                    name,
                                    *scatter_mesh(
                                        (points, faces),
                                        anchors[visible],
                                        yaw[visible],
                                        scale[visible],
                                    ),
                                )

    def landscape(self, eye):
        origin = np.array((self.source.lon, self.source.lat))
        lower, upper = np.asarray(self.domain.bounds).reshape(2, 2) + [[-6], [6]]
        points, pitch, transform = geographic_cover_grid(
            self.source,
            origin + lower / self.source.metres,
            origin + upper / self.source.metres,
            54_000,
        )
        xy = points.reshape(-1, 2)
        density, dry = self.fields(xy)
        eligible = density > 0
        xy, density, dry = xy[eligible], density[eligible], dry[eligible]
        named = self.named_fraction(xy)[:, None]
        green = (1 - named) * SURFACES["savanna grass blades"][0] + named * SURFACES[
            contortus.GREEN
        ][0]
        straw = (1 - named) * SURFACES["savanna straw blades"][0] + named * SURFACES[
            contortus.STRAW
        ][0]
        colour = green + dry[:, None] * (straw - green)
        unresolved = 1 - geometry_share(np.linalg.norm(xy - eye[:2], axis=1))
        # The geometric fraction fades into the projected area of the same tufts.
        alpha = -np.expm1(-ROOTS_PER_M2 * density * (0.098 * unresolved + 0.013 * dry))
        pixels = np.zeros((*points.shape[:2], 4), dtype="f4")
        pixels.reshape(-1, 4)[eligible] = np.column_stack(
            (colour * alpha[:, None], alpha)
        )
        if self.scrub is not None:
            pixels = self.scrub.overlay(pixels, pitch, transform, eye, eligible)
        return LandscapeCover(pixels, transform, MATERIALS)
