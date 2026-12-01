"""Fit low Australian chenopod communities to mapped and solved ground."""

import numpy as np

from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.atriplex import lindleyi, vesicaria
from outshine.vegetation.plants.maireana import pyramidata

LUNETTE = frozenset(("NSW-SVTM:152",))
BLUEBUSH = frozenset(("NSW-SVTM:153",))
BLADDER_SALTBUSH = frozenset(("NSW-SVTM:157",))
ANNUAL_SALTBUSH = frozenset(("NSW-SVTM:166",))

CHENOPODS = (
    ObservedPlant(
        pyramidata.TAXON_ID,
        "black-bluebush-1",
        BLUEBUSH | LUNETTE,
        pyramidata.black_bluebush,
        reach=210,
        spacing=1.14,
        candidates_m2=0.36,
        patch_m=11.5,
        fine_reach=17,
        salt=0x5BC2,
        scale=(0.72, 1.14),
        burial_m=0.031,
    ),
    ObservedPlant(
        vesicaria.TAXON_ID,
        "bladder-saltbush-1",
        BLADDER_SALTBUSH,
        vesicaria.bladder_saltbush,
        reach=172,
        spacing=1.0,
        candidates_m2=0.41,
        patch_m=9.2,
        fine_reach=20,
        salt=0xA678,
        scale=(0.65, 1.16),
        burial_m=0.022,
    ),
    ObservedPlant(
        lindleyi.TAXON_ID,
        "lindley-saltbush-1",
        ANNUAL_SALTBUSH,
        lindleyi.lindley_saltbush,
        reach=138,
        spacing=0.49,
        candidates_m2=0.49,
        patch_m=7.6,
        fine_reach=17,
        salt=0xAFB0,
        scale=(0.58, 1.10),
        burial_m=0.012,
    ),
)


def chenopod_shrubs(cover, surfaces, eye_xy, seed):
    if not any(
        plant.units.intersection(cover.atlas.observation_indices) for plant in CHENOPODS
    ):
        return
    for plant in CHENOPODS:
        halo = plant.reach + plant.spacing
        lon, lat = cover.coordinates(np.array([eye_xy - halo, eye_xy + halo]))
        if not any(
            cover.atlas.evidence_windows(
                (lon[0], lat[0], lon[1], lat[1]), "observed_vegetation"
            )
        ):
            continue
        yield from rooted_chenopods(
            cover, surfaces, eye_xy, seed ^ plant.salt, plant, halo
        )


def rooted_chenopods(cover, surfaces, eye_xy, seed, plant, halo):
    candidates = list(
        tile_sites(
            cover.source, eye_xy, halo, seed, density=plant.candidates_m2, cell_size=8
        )
    )
    if not candidates:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
    lon, lat = cover.coordinates(xy)
    units, _ = cover.atlas.observed_cells(lat, lon)
    land, _ = cover.land_cells(xy)
    keep = (
        cover.atlas.observation_mask(units, plant.units)
        & cover.atlas.native_mask(lat, lon, plant.taxon)
        & np.isin(land, (0, 20, 30, 60))
    )
    xy, marks, units = xy[keep], marks[keep], units[keep]
    if not len(xy):
        return
    wind_exposed = cover.atlas.observation_mask(units, LUNETTE)
    patch = patch_density(cover.source, xy, seed ^ 0xE591, scale=plant.patch_m)
    stand = patch_density(cover.source, xy, seed ^ 0x27DA, scale=4 * plant.patch_m)
    probes = xy[:, None, :] + np.array(((1.8, 0), (-1.8, 0), (0, 1.8), (0, -1.8)))
    east, west, north, south = (
        cover.source.covered_height(probes.reshape(-1, 2)).reshape(-1, 4).T
    )
    slope = np.hypot(east - west, north - south) / 3.6
    probability = (0.035 + 1.65 * patch**1.8 * stand) * np.where(
        wind_exposed, 0.22, 1.0
    )
    chosen = (slope < 0.52) & (marks[:, 2] < probability)
    yield from rooted_woody_batches(
        cover,
        plant,
        surfaces,
        eye_xy,
        halo,
        xy[chosen],
        marks[chosen],
        materials=(*SOIL_MATERIALS, "sand"),
    )
