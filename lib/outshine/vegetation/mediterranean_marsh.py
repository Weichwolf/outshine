"""Low ground cover on mapped, exposed Mediterranean marshes."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.materials.palette import SURFACES
from outshine.terrain.land_cover import cover_material
from outshine.vegetation.grass_cover import tuft
from outshine.vegetation.landscape_cover import LandscapeCover, smooth_ramp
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
COLOUR_REACH_M = 300.0
COLOUR_CELLS_PER_DEGREE = 64000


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
    def from_scene(cls, source, bodies, month):
        footprint = marsh_footprint(source.features, bodies)
        if footprint.is_empty:
            return None
        shapely.prepare(footprint)
        season = (month - 1 + (6 if source.lat < 0 else 0)) % 12
        straw = (0.39, 0.34, 0.28, 0.21, 0.24, 0.39, 0.57, 0.64, 0.62, 0.51, 0.43, 0.40)
        return cls(source, footprint, straw[season])

    def cover_fraction(self, xy, seed):
        fraction = np.zeros(len(xy))
        inside = shapely.intersects_xy(self.footprint, *xy.T)
        if inside.any():
            points = xy[inside]
            broad = patch_density(self.source, points, seed ^ 0x0C95, scale=3.8)
            local = patch_density(self.source, points, seed ^ 0x053A, scale=0.66)
            patch = smooth_ramp(0.60 * broad + 0.40 * local, 0.26, 0.67)
            edge = shapely.distance(shapely.points(points), self.footprint.boundary)
            fraction[inside] = patch * smooth_ramp(edge, 0, 2.3)
        return fraction

    def landscape(self, seed):
        source = self.source
        origin = np.array([source.lon, source.lat])
        scale = COLOUR_CELLS_PER_DEGREE
        pitch = source.metres / scale
        reach = COLOUR_REACH_M / source.metres
        first = np.floor((origin - reach) * scale)
        last = np.ceil((origin + reach) * scale)
        shape = (last - first).astype(int)
        corner = (first / scale - origin) * source.metres
        east, north = np.meshgrid(
            *(
                start + (np.arange(size) + 0.5) * step
                for start, size, step in zip(corner, shape, pitch, strict=True)
            )
        )
        xy = np.column_stack((east.ravel(), north.ravel()))
        weight = 0.88 * self.cover_fraction(xy, seed)
        weight *= 1 - smooth_ramp(np.linalg.norm(xy, axis=1), 225, COLOUR_REACH_M)
        if not weight.any():
            return None
        fresh = np.array(SURFACES[FRESH_BLADES][0])
        dry = np.array(SURFACES[DRY_BLADES][0])
        colour = 0.80 * (fresh + self.straw * (dry - fresh))
        rgba = np.column_stack((weight[:, None] * colour, weight))
        return LandscapeCover(
            np.rint(255 * rgba).astype(np.uint8).reshape(*east.shape, 4),
            (*corner, *(1 / (shape * pitch))),
            frozenset(MARSH_GROUND),
        )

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
