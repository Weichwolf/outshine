"""Seasonal herb cover in the documented central Peruvian fog-oasis community."""

from dataclasses import dataclass
from functools import cache

import numpy as np
from scipy.ndimage import gaussian_filter
from scipy.spatial.transform import Rotation

from outshine.geometry.polygons import mesh_footprint
from outshine.terrain.open_trails import TRAIL_BLEND_TARGETS

from .axis_surface import axis_mesh
from .blade_surface import Blade
from .curve_frame import arc_frame
from .landscape_cover import (
    LANDSCAPE_REACH_M,
    LandscapeCover,
    raster_window,
    smooth_ramp,
)
from .open_cover import planting_surface, rooted_open_sites
from .plant_sites import patch_density, scatter_mesh, tile_sites

LOMAS_COMMUNITY = "PE:central-lomas-herbs"
LOMAS_SURFACES = ("grass", "meadow", "ground", "regional soil", "scrub")
LOMAS_MATERIALS = ("lomas herb leaves", "lomas vine leaves")
GROWTH_BY_MONTH = (0.05, 0.01, 0.01, 0.02, 0.10, 0.44, 0.80, 1.0, 1.0, 0.48, 0.17, 0.08)
REACH_M = 32.0
PATH_OVERHANG_M = 0.16
PETIOLE_RADIUS_M = 0.0027


@cache
def herb_template(form, variant, *, petioles):
    """Make a rooted rosette or a draping runner with petiolate blades."""
    rng = np.random.default_rng(21913 + 977 * form + variant)
    vertices, faces, count = [], [], 0
    for index in range(5 + variant % 2):
        azimuth = 2.39996 * index + rng.uniform(-0.31, 0.31)
        length = rng.uniform(0.12, 0.24) if not form else rng.uniform(0.19, 0.31)
        stem_length = rng.uniform(0.12, 0.39) if not form else rng.uniform(0.22, 0.51)
        stem_pitch = rng.uniform(0.79, 1.40) if not form else rng.uniform(0.43, 1.08)
        stem_angle = Rotation.from_euler("ZX", (azimuth, stem_pitch))
        stem_bend = rng.uniform(-0.27, 0.18)
        tip = stem_angle.apply(arc_frame(stem_length, stem_bend, 0.0, 1.0)[0])
        blade = Blade(
            length=length,
            width=length * (0.74 if not form else 0.92),
            widest=0.48 if not form else 0.37,
            lobes=4 if not form else 3,
            lobe_depth=0.16 if not form else 0.09,
            base_fill=0.10 if not form else 0.48,
            bend=rng.uniform(-0.67, -0.30),
            fold=0.22,
            twist=rng.uniform(-0.36, 0.36),
            petiole=0,
        ).mesh(5, 1)
        tilt = Rotation.from_euler("ZX", (azimuth, rng.uniform(-0.25, 0.48)))
        parts = [(blade, tilt.apply(blade["vertices"]) + tip)]
        if petioles:
            stem = axis_mesh(stem_length, stem_bend, PETIOLE_RADIUS_M, 0.0013, 2, 3)
            parts.append((stem, stem_angle.apply(stem["vertices"])))
        for part, points in parts:
            vertices.append(points)
            faces.append(part["faces"] + count)
            count += len(points)
    return np.concatenate(vertices), np.concatenate(faces)


def root_lomas(cover, surfaces, eye, xy, marks):
    ground = planting_surface(surfaces, eye, LOMAS_SURFACES, reach=REACH_M + 4)
    if ground is None:
        return None
    domain = mesh_footprint(ground)
    path = planting_surface(surfaces, eye, ("unpaved path",), reach=REACH_M + 4)
    verge = None
    if path is not None:
        tread = mesh_footprint(path)
        verge = tread.difference(tread.buffer(-PATH_OVERHANG_M, quad_segs=2))
        domain = domain.union(verge)
    return rooted_open_sites(
        cover,
        surfaces,
        eye,
        REACH_M,
        xy,
        marks,
        materials=LOMAS_SURFACES,
        habitat=domain,
        recovery=verge,
    )


@dataclass(frozen=True, slots=True)
class LomasCover:
    cover: object

    @classmethod
    def from_scene(cls, cover):
        if cover is None or LOMAS_COMMUNITY not in cover.atlas.community_indices:
            return None
        origin = np.array((cover.source.lon, cover.source.lat))
        reach = LANDSCAPE_REACH_M / cover.source.metres
        if any(cover.atlas.community_windows((*(origin - reach), *(origin + reach)))):
            return cls(cover)
        return None

    @property
    def growth(self):
        return GROWTH_BY_MONTH[self.cover.month - 1]

    def contains(self, xy):
        lon, lat = self.cover.coordinates(xy)
        allowed = self.cover.atlas.community_mask(lat, lon, (LOMAS_COMMUNITY,))
        if allowed.any():
            land, _ = self.cover.land_cells(xy[allowed])
            allowed[allowed] = np.isin(land, (20, 30, 60))
        return allowed

    def patches(self, xy, seed):
        source = self.cover.source
        colony = patch_density(source, xy, seed ^ 0x786A, scale=0.81)
        fine = patch_density(source, xy, seed ^ 0x187C, scale=0.23)
        return 0.68 * colony + 0.32 * fine

    def landscape(self, seed):
        window = raster_window(self.cover)
        if window is None:
            return None
        points, _, transform = window
        xy = points.reshape(-1, 2)
        present = self.contains(xy)
        if not present.any():
            return None
        patch = self.patches(xy[present], seed)
        green = np.array((0.060, 0.137, 0.026))
        earth = np.array((0.158, 0.116, 0.070))
        fraction = self.growth * (0.62 + 0.36 * patch)
        tint = (1 - fraction[:, None]) * earth + fraction[:, None] * green
        pixels = np.zeros((len(xy), 4))
        pixels[present, :3] = tint * (0.86 + 0.30 * patch[:, None])
        pixels[present, 3] = 1.0
        pixels = gaussian_filter(pixels.reshape((*points.shape[:2], 4)), (1.2, 1.2, 0))
        materials = frozenset((*LOMAS_SURFACES, *TRAIL_BLEND_TARGETS))
        return LandscapeCover(np.rint(255 * pixels).astype("u1"), transform, materials)

    def batches(self, surfaces, eye, seed, *, focal_pixels):
        if self.growth < 0.025:
            return
        sites = list(
            tile_sites(
                self.cover.source,
                eye[:2],
                REACH_M,
                seed ^ 0x279B,
                density=8.0,
                cell_size=2,
            )
        )
        if not sites:
            return
        xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
        allowed = self.contains(xy)
        if not allowed.any():
            return
        xy, marks = xy[allowed], marks[allowed]
        patch = self.patches(xy, seed)
        distance = np.linalg.norm(xy - eye[:2], axis=1)
        fade = 1 - smooth_ramp(distance, 12, REACH_M)
        probability = (
            self.growth * (0.40 + 0.56 * smooth_ramp(patch, 0.14, 0.78)) * fade
        )
        active = marks[:, 2] < probability
        if not active.any():
            return
        rooted = root_lomas(
            self.cover,
            surfaces,
            eye[:2],
            xy[active],
            np.column_stack((marks, patch))[active],
        )
        if rooted is not None:
            yield from herb_batches(*rooted, self.growth, eye, focal_pixels)


def herb_batches(xy, marks, height, clearance, growth, eye, focal_pixels):
    vines = marks[:, 3] > 0.53
    variants = (marks[:, 0] * 3).astype(int)
    nominal = (0.72 + 0.43 * marks[:, 1] + 0.48 * marks[:, 3]) * (0.55 + 0.45 * growth)
    anchors = np.column_stack((xy, height - 0.005))
    angles = marks[:, 0] * (2 * np.pi)
    distance = np.linalg.norm(anchors - eye, axis=1)
    for form, material in enumerate(LOMAS_MATERIALS):
        for variant in range(3):
            mesh = herb_template(form, variant, petioles=False)
            radius = np.linalg.norm(mesh[0][:, :2], axis=1).max()
            scale = np.minimum(nominal, (clearance - 0.008) / radius)
            keep = (vines == bool(form)) & (variants == variant) & (scale > 0.33)
            # Petioles below half-pixel diameter contribute little to the image.
            resolved = (2 * PETIOLE_RADIUS_M * focal_pixels * scale) > (0.55 * distance)
            for petioles, group in ((False, keep & ~resolved), (True, keep & resolved)):
                if group.any():
                    template = herb_template(form, variant, petioles=petioles)
                    yield (
                        material,
                        *scatter_mesh(
                            template, anchors[group], angles[group], scale[group]
                        ),
                    )
