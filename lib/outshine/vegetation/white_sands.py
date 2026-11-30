"""Root the White Sands survey's dune and basin shrub communities."""

import numpy as np

from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.atriplex.canescens import TAXON_ID as SALT_BUSH_TAXON
from outshine.vegetation.plants.atriplex.canescens import fourwing_saltbush
from outshine.vegetation.plants.poliomintha.incana import TAXON_ID as FROSTED_MINT_TAXON
from outshine.vegetation.plants.poliomintha.incana import frosted_mint
from outshine.vegetation.plants.rhus.aromatica import TAXON_ID as SKUNKBUSH_TAXON
from outshine.vegetation.plants.rhus.aromatica import skunkbush
from outshine.vegetation.plants.yucca.elata import TAXON_ID as SOAPTREE_TAXON
from outshine.vegetation.plants.yucca.elata import soaptree_yucca

DUNE_SCRUB = frozenset(("WHSA-VMI:1A",))
INTERDUNE_SCRUB = frozenset(("WHSA-VMI:1B", "WHSA-VMI:1C"))
BASIN_SCRUB = frozenset(("WHSA-VMI:5A", "WHSA-VMI:5B"))

GYPSUM_WOODY = (
    ObservedPlant(
        SOAPTREE_TAXON,
        "soaptree-yucca-1",
        DUNE_SCRUB | INTERDUNE_SCRUB,
        soaptree_yucca,
        reach=180,
        spacing=3.3,
        candidates_m2=0.010,
        patch_m=12,
        fine_reach=38,
        salt=0x2477,
        scale=(0.71, 1.26),
        burial_m=0.011,
    ),
    ObservedPlant(
        SKUNKBUSH_TAXON,
        "skunkbush-sumac-1",
        DUNE_SCRUB,
        skunkbush,
        reach=142,
        spacing=2.15,
        candidates_m2=0.081,
        patch_m=8.7,
        fine_reach=25,
        salt=0x3D91,
        scale=(0.73, 1.34),
        burial_m=0.056,
    ),
    ObservedPlant(
        FROSTED_MINT_TAXON,
        "frosted-mint-1",
        DUNE_SCRUB,
        frosted_mint,
        reach=95,
        spacing=0.85,
        candidates_m2=0.14,
        patch_m=5.1,
        fine_reach=17,
        salt=0x68C2,
        scale=(0.66, 1.16),
        burial_m=0.024,
    ),
    ObservedPlant(
        SALT_BUSH_TAXON,
        "fourwing-saltbush-1",
        INTERDUNE_SCRUB | BASIN_SCRUB,
        fourwing_saltbush,
        reach=157,
        spacing=1.8,
        candidates_m2=0.085,
        patch_m=8.4,
        fine_reach=25,
        salt=0xA5C6,
        scale=(0.64, 1.32),
        burial_m=0.049,
    ),
)


def survey_candidates(cover, plant, eye_xy, halo, seed):
    candidates = list(
        tile_sites(
            cover.source, eye_xy, halo, seed, density=plant.candidates_m2, cell_size=8
        )
    )
    if not candidates:
        return np.empty((0, 2)), np.empty((0, 3))
    xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
    lon, lat = cover.coordinates(xy)
    indices, _ = cover.atlas.observed_cells(lat, lon)
    land, _ = cover.land_cells(xy)
    suitable = (
        np.isin(land, (20, 30, 60))
        & cover.atlas.observation_mask(indices, plant.units)
        & cover.atlas.native_mask(lat, lon, plant.taxon)
    )
    xy, marks = xy[suitable], marks[suitable]
    if not len(xy):
        return xy, marks
    patch = patch_density(cover.source, xy, seed ^ 0x5133, scale=plant.patch_m)
    probe = np.array(((2.4, 0), (-2.4, 0), (0, 2.4), (0, -2.4)))
    east, west, north, south = (
        cover.source.height((xy[:, None] + probe).reshape(-1, 2)).reshape(-1, 4).T
    )
    slope = np.hypot(east - west, north - south) / 4.8
    keep = (slope < 0.67) & (marks[:, 2] < 0.09 + 0.84 * patch**1.85)
    return xy[keep], marks[keep]


def white_sands_woody(cover, surfaces, eye_xy, seed):
    for plant in GYPSUM_WOODY:
        if not plant.units.intersection(cover.atlas.observation_indices):
            continue
        halo = plant.reach + plant.spacing
        lon, lat = cover.coordinates(np.array([eye_xy - halo, eye_xy + halo]))
        if not any(
            cover.atlas.evidence_windows(
                (lon[0], lat[0], lon[1], lat[1]), "observed_vegetation"
            )
        ):
            continue
        xy, marks = survey_candidates(cover, plant, eye_xy, halo, seed ^ plant.salt)
        yield from rooted_woody_batches(cover, plant, surfaces, eye_xy, halo, xy, marks)
