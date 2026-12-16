"""Low ground cover on mapped, exposed Mediterranean marshes."""

from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely

from outshine.materials.palette import SURFACES
from outshine.sources.habitat_grid import CELLS_PER_DEGREE
from outshine.terrain.land_cover import cover_material
from outshine.vegetation.grass_cover import tuft
from outshine.vegetation.landscape_cover import CoverDetail, LandscapeCover, smooth_ramp
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites

MEDITERRANEAN_BIOME = 12
OPEN_MARSH = {None, "wetland", "marsh", "saltmarsh", "wet_meadow"}
MANAGED_OR_CLOSED = {
    "settlement",
    "wood",
    "quarry",
    "sand",
    "bare rock",
    "scree",
    "ice",
}
MARSH_GROUND = ("ground", "regional soil", "grass", "meadow", "scrub", "wetland")
FRESH_BLADES = "marsh grass blades"
DRY_BLADES = "marsh straw blades"
TUFT_REACH_M = 28.0
DETAIL_REACH_M = 300.0
DETAIL_CELLS_PER_DEGREE = 64000
DETAIL_FADE_M = (165.0, 270.0)
REGIONAL_MARSH_REACH_M = 3200.0


def marsh_footprint(features, bodies):
    marsh, reserved = [], []
    for layer, shape, tags in features:
        if layer == "landcover" and tags.get("class") == "wetland":
            target = marsh if tags.get("subclass") in OPEN_MARSH else reserved
            target.append(shapely.make_valid(shape))
        elif (
            layer in {"building", "water"}
            or tags.get("class") == "farmland"
            or cover_material(layer, tags) in MANAGED_OR_CLOSED
        ):
            reserved.append(shape)
    habitat = shapely.union_all(marsh)
    if habitat.is_empty:
        return habitat
    reserved.extend(body.footprint for body in bodies)
    nearby = [
        shapely.make_valid(shape) for shape in reserved if habitat.intersects(shape)
    ]
    return habitat.difference(shapely.union_all(nearby))


@dataclass(frozen=True)
class MediterraneanMarsh:
    source: object
    footprint: shapely.Geometry
    straw: float

    @classmethod
    def from_scene(cls, source, bodies, month, *, features=None):
        footprint = marsh_footprint(
            source.features if features is None else features, bodies
        )
        if footprint.is_empty:
            return None
        shapely.prepare(footprint)
        season = (month - 1 + (6 if source.lat < 0 else 0)) % 12
        straw = (0.39, 0.34, 0.28, 0.21, 0.24, 0.39, 0.57, 0.64, 0.62, 0.51, 0.43, 0.40)
        return cls(source, footprint, straw[season])

    @cached_property
    def edge(self):
        boundary = self.footprint.boundary
        shapely.prepare(boundary)
        return boundary

    def cover_fraction(self, xy, seed):
        fraction = np.zeros(len(xy))
        inside = shapely.intersects_xy(self.footprint, *xy.T)
        if inside.any():
            points = xy[inside]
            broad = patch_density(self.source, points, seed ^ 0x0C95, scale=3.8)
            local = patch_density(self.source, points, seed ^ 0x053A, scale=0.66)
            patch = smooth_ramp(0.60 * broad + 0.40 * local, 0.26, 0.67)
            positions = shapely.points(points)
            margin = shapely.dwithin(self.edge, positions, 2.3)
            distance = shapely.distance(self.edge, positions[margin])
            patch[margin] *= smooth_ramp(distance, 0, 2.3)
            fraction[inside] = patch
        return fraction

    def colour_grid(self, seed, reach, resolution, *, filtered=False, fade_from=None):
        source = self.source
        origin = np.array([source.lon, source.lat])
        pitch = source.metres / resolution
        lower, upper = np.array(self.footprint.bounds).reshape(2, 2)
        lower, upper = np.maximum(-reach, lower), np.minimum(reach, upper)
        if np.any(lower >= upper):
            return None
        first = np.floor((origin + lower / source.metres) * resolution) - 1
        last = np.ceil((origin + upper / source.metres) * resolution) + 1
        shape = (last - first).astype(int)
        corner = (first / resolution - origin) * source.metres
        axes = tuple(
            start + (np.arange(size) + 0.5) * step
            for start, size, step in zip(corner, shape, pitch, strict=True)
        )
        east, north = axes
        offsets = np.array([[-1, -1], [1, -1], [-1, 1], [1, 1]]) * pitch / 4
        weight = np.zeros((len(north), len(east)))
        for first_row in range(0, len(north), 32):
            rows = slice(first_row, first_row + 32)
            x, y = np.meshgrid(east, north[rows])
            xy = np.column_stack((x.ravel(), y.ravel()))
            if filtered:
                cover = (
                    sum(self.cover_fraction(xy + offset, seed) for offset in offsets)
                    / 4
                )
            else:
                cover = self.cover_fraction(xy, seed)
            weight[rows] = cover.reshape(x.shape)
        if fade_from is not None:
            weight *= 1 - smooth_ramp(
                np.hypot(east[None, :], north[:, None]), fade_from, reach
            )
        weight[[0, -1]] = 0
        weight[:, [0, -1]] = 0
        if not np.any(weight > 0):
            return None
        fresh = np.array(SURFACES[FRESH_BLADES][0])
        dry = np.array(SURFACES[DRY_BLADES][0])
        colour = 0.80 * (fresh + self.straw * (dry - fresh))
        rgba = (0.88 * 255) * weight[..., None] * np.r_[colour, 1.0]
        return np.rint(rgba).astype(np.uint8), (*corner, *(1 / (shape * pitch)))

    def batches(self, cover, surfaces, eye, seed, *, snow_depth_m=0.0):
        if self.footprint.distance(shapely.Point(eye[:2])) >= TUFT_REACH_M:
            return
        sites = list(
            tile_sites(
                self.source,
                eye[:2],
                TUFT_REACH_M,
                seed ^ 0x873E,
                density=15,
                cell_size=3,
            )
        )
        if not sites:
            return
        xy, marks = (np.concatenate(values) for values in zip(*sites, strict=True))
        fade = 1 - smooth_ramp(np.linalg.norm(xy - eye[:2], axis=1), 7, TUFT_REACH_M)
        present = marks[:, 2] < self.cover_fraction(xy, seed) * fade
        rooted = rooted_open_sites(
            cover,
            surfaces,
            eye[:2],
            TUFT_REACH_M,
            xy[present],
            marks[present],
            materials=MARSH_GROUND,
            habitat=self.footprint,
        )
        if rooted is None:
            return
        xy, marks, heights, clearance = rooted
        mesh = tuft(width=0.015, height_scale=0.90, segments=2)
        radius = np.linalg.norm(mesh[0][:, :2], axis=1).max()
        sizes = np.minimum(0.68 + 0.89 * marks[:, 0], (clearance - 0.008) / radius)
        visible = sizes * mesh[0][:, 2].max() > snow_depth_m + 0.008
        anchors = np.column_stack((xy, heights - snow_depth_m - 0.008))
        angle = 2 * np.pi * marks[:, 1]
        dry = marks[:, 0] < self.straw
        for material, select in ((FRESH_BLADES, ~dry), (DRY_BLADES, dry)):
            keep = visible & select
            if keep.any():
                yield (
                    material,
                    *scatter_mesh(mesh, anchors[keep], angle[keep], sizes[keep]),
                )


def marsh_landscape(local, regional, seed):
    base = (
        regional.colour_grid(
            seed,
            REGIONAL_MARSH_REACH_M,
            CELLS_PER_DEGREE,
            filtered=True,
            fade_from=REGIONAL_MARSH_REACH_M - 550,
        )
        if regional is not None
        else None
    )
    detail = (
        local.colour_grid(
            seed,
            DETAIL_REACH_M,
            DETAIL_CELLS_PER_DEGREE,
            fade_from=225 if base is None else None,
        )
        if local is not None
        else None
    )
    if base is None:
        return (
            LandscapeCover(*detail, frozenset(MARSH_GROUND))
            if detail is not None
            else None
        )
    return LandscapeCover(
        *base,
        frozenset(MARSH_GROUND),
        CoverDetail(*detail, DETAIL_FADE_M) if detail is not None else None,
    )
