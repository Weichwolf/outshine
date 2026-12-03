"""Scatter free-floating plants in mapped wetland inside fitted still water."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.polygons import polygons
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.pontederia import crassipes
from outshine.water.shore_grade import smoothstep

REACH_M = 38.0
VARIANTS = 5
RECIPES = {crassipes.TAXON_ID: crassipes.rosette}
OPEN_WETLAND = frozenset((None, "wetland", "marsh", "reedbed"))


@dataclass(frozen=True)
class FloatingMat:
    taxon_id: str
    plants_per_m2: float

    def __post_init__(self):
        if self.taxon_id not in RECIPES:
            raise ValueError(f"unknown floating plant taxon {self.taxon_id}")
        if not 0 < self.plants_per_m2 < np.inf:
            raise ValueError("floating mats require finite positive density")


def floating_batches(source, body, exclusion, eye, seed, mats):
    centre = eye[:2]
    window = shapely.box(*np.r_[centre - REACH_M, centre + REACH_M])
    wetland = shapely.union_all(
        [
            shapely.make_valid(shape)
            for layer, shape, tags in source.features
            if layer == "landcover"
            and tags.get("class") == "wetland"
            and tags.get("subclass") in OPEN_WETLAND
            and shape.intersects(window)
        ]
    )
    habitat = body.footprint.intersection(wetland).difference(exclusion)
    if habitat.geom_type == "GeometryCollection":
        habitat = shapely.union_all(tuple(polygons(habitat)))
    if habitat.area == 0 or not habitat.intersects(window):
        return
    boundary = habitat.boundary

    for index, mat in enumerate(mats):
        salt = seed ^ (0x741D + index)
        for xy, marks in tile_sites(
            source,
            centre,
            REACH_M,
            salt,
            density=mat.plants_per_m2,
            cell_size=2,
            footprint=habitat,
        ):
            clearance = shapely.distance(shapely.points(xy), boundary)
            patch = patch_density(source, xy, salt, scale=0.75)
            density = smoothstep(np.clip((patch - 0.44) / 0.32, 0.0, 1.0))
            density *= smoothstep(np.clip((clearance - 0.24) / 1.5, 0.0, 1.0))
            keep = marks[:, 2] < density
            if not keep.any():
                continue
            xy, marks = xy[keep], marks[keep]
            poses = np.column_stack(
                (
                    xy,
                    body.heights(source, xy),
                    2 * np.pi * marks[:, 0],
                    0.68 + 0.46 * marks[:, 1],
                )
            )
            variants = (VARIANTS * marks[:, 1]).astype(int)
            nearby = np.linalg.norm(xy - centre, axis=1) < 5.0
            neighbours_per_m2 = mat.plants_per_m2 * density[keep]
            crowded_probability = smoothstep(
                np.clip((neighbours_per_m2 - 8) / 14, 0, 1)
            )
            crowded = (37 * marks[:, 0]) % 1 < crowded_probability
            groups = np.column_stack((variants, nearby, crowded))
            for key in np.unique(groups, axis=0):
                variant, detailed, dense = key
                above, below = RECIPES[mat.taxon_id](
                    variant, bool(detailed), bool(dense)
                )
                yield mat.taxon_id, above, below, poses[np.all(groups == key, axis=1)]
