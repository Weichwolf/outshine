"""Low broadleaf stands in warm floodplain mosaics."""

from dataclasses import dataclass, replace
from functools import cache, partial

import numpy as np
import shapely

from outshine.vegetation.borneo_trees import borneo_plan
from outshine.vegetation.woodland_prior import (
    atlas_cover_regions,
    coherent_tree_cover,
    woodland_clearance,
)
from outshine.vegetation.woodland_sites import CANOPY_SCALE

SPECIES = "floodplain broadleaf"
BARK = f"{SPECIES} bark"
PANTANAL = 584
HUMID_CHACO = 571
ECOREGIONS = (PANTANAL, HUMID_CHACO)
HEIGHTS_M = (2.65, 4.2, 5.0, 6.7, 8.9)
CROWN_WIDTHS_M = (3.2, 4.3, 5.8, 7.2, 9.0)
MIN_PIXELS = 2.1
FULL_PIXELS = 4.5
MAX_REACH_M = 2400


def tree_cells(atlas, latitude, longitude):
    cover, regions = atlas.land_cells(latitude, longitude)
    return coherent_tree_cover(cover) & np.isin(regions, ECOREGIONS)


@dataclass(frozen=True, slots=True)
class FloodplainForest:
    footprint: shapely.Geometry
    reach_m: float

    @classmethod
    def from_atlas(cls, atlas, source, sample, focal):
        if atlas is None or sample is None or sample.ecoregion_id not in ECOREGIONS:
            return None
        reach = min(MAX_REACH_M, focal * CROWN_WIDTHS_M[-1] * 1.24 / MIN_PIXELS)
        footprint = atlas_cover_regions(
            atlas,
            source,
            reach,
            "worldcover",
            partial(tree_cells, atlas),
        )
        if footprint.is_empty:
            return None
        # Round the small gridded corners inside the observed footprint.
        rounded = footprint.buffer(-1.3, quad_segs=3).buffer(1.3, quad_segs=3)
        footprint = footprint.intersection(rounded)
        shapely.prepare(footprint)
        return cls(footprint, reach)

    def contains(self, xy):
        return shapely.intersects_xy(self.footprint, *xy.T)

    def clear_routes(self, features):
        return woodland_clearance(
            self.footprint, features, margin=0.62 * CROWN_WIDTHS_M[-1]
        )


def forms(rank, canopy):
    return np.where(canopy, 2 + np.searchsorted((0.56, 0.92), rank), rank >= 0.52)


def site_scale(scale, canopy):
    low, high = CANOPY_SCALE
    return np.where(canopy, np.interp(scale, (low, high), (0.76, 1.24)), scale)


def unresolved_crown_cover(vertices, eye, focal_pixels):
    """Retain aggregate reflectance once the groups of leaves become subpixel."""
    distance = np.linalg.norm(np.asarray(vertices) - eye, axis=1)
    width = focal_pixels * CROWN_WIDTHS_M[2] / np.maximum(distance, 1.0)
    # Coarse crown cards carry the silhouette across several pixels. Their
    # gaps still expose litter where groups of leaves no longer resolve.
    resolved = np.clip((width - 4.5) / (13.5 - 4.5), 0, 1)
    return (1 - resolved**2 * (3 - 2 * resolved)).astype(np.float32)


@cache
def plan(form):
    """Short boles and unequal, spreading crown limbs with compact leaf clumps."""
    base = borneo_plan(form)
    stem, limbs, branches, shoots = base.levels
    stem = replace(
        stem,
        length=HEIGHTS_M[form],
        base_radius=(0.044, 0.068, 0.082, 0.122, 0.174)[form],
        tip_radius=(0.004, 0.005, 0.006, 0.008, 0.012)[form],
        bend=(0.23, 0.21, 0.14, 0.088, 0.115)[form],
        bend_variation=0.09,
    )
    limbs = replace(
        limbs,
        branches=(6, 7, 8, 9, 11)[form],
        length=(1.23, 1.89, 2.50, 3.11, 3.92)[form],
        base_radius=(0.029, 0.046, 0.063, 0.077, 0.106)[form],
        tip_radius=0.0035,
        first=(0.23, 0.22, 0.31, 0.36, 0.41)[form],
        angle=(0.94, 0.85, 1.07, 0.90, 1.11)[form],
        angle_tip=0.78,
        angle_variation=0.39,
        azimuth_variation=0.86,
        bend=0.23,
        bend_variation=0.30,
        tip_scale=0.42,
    )
    branches = replace(
        branches,
        branches=(8, 8, 9, 11, 12)[form],
        length=(0.64, 0.85, 0.98, 1.19, 1.39)[form],
        first=0.21,
        bend=0.19,
    )
    shoots = replace(
        shoots,
        length=0.45 + 0.06 * form,
        branches=10,
        leaf_internode=0.030,
        arrangement="spiral",
    )
    leaves = tuple(
        replace(leaf, length=leaf.length * 0.87, width=leaf.width * 0.79)
        for leaf in base.blades
    )
    return replace(
        base,
        seed=81791 + 41 * form,
        levels=(stem, limbs, branches, shoots),
        blades=leaves,
    )
