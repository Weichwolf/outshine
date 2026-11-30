"""Open Andean pasture with remnant adults of the Quindío wax palm."""

import numpy as np

from outshine.vegetation.landscape_cover import smooth_ramp
from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.ceroxylon.quindiuense import PROFILE, TAXON_ID, wax_palm

PALM_PASTURE_WAY = 625655033
PALM_PASTURE = f"OSM-WAY:{PALM_PASTURE_WAY}"
WAX_PALM = ObservedPlant(
    TAXON_ID,
    PROFILE,
    frozenset((PALM_PASTURE,)),
    wax_palm,
    reach=232.0,
    spacing=3.7,
    candidates_m2=0.0044,
    patch_m=8.3,
    fine_reach=44.0,
    salt=0x8A8E,
    scale=(0.89, 1.11),
    burial_m=0.09,
)


def wax_palm_pasture_batches(cover, surfaces, eye_xy, seed):
    plant = WAX_PALM
    halo = plant.reach + plant.spacing
    lon, lat = cover.coordinates(np.array([eye_xy - halo, eye_xy + halo]))
    if not any(
        cover.atlas.evidence_windows(
            (lon[0], lat[0], lon[1], lat[1]), "observed_vegetation"
        )
    ):
        return
    sites = list(
        tile_sites(
            cover.source,
            eye_xy,
            halo,
            seed ^ plant.salt,
            density=plant.candidates_m2,
            cell_size=9,
        )
    )
    if not sites:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
    lon, lat = cover.coordinates(xy)
    observations, _ = cover.atlas.observed_cells(lat, lon)
    active = cover.atlas.observation_mask(observations, plant.units)
    active &= cover.atlas.native_mask(lat, lon, plant.taxon)
    land, _ = cover.land_cells(xy)
    active &= np.isin(land, (20, 30))
    elevation = cover.source.height(xy) + cover.source.datum
    active &= (elevation >= 2000) & (elevation <= 3000)
    patch = patch_density(cover.source, xy, seed ^ plant.salt, scale=plant.patch_m)
    active &= marks[:, 2] < 0.09 + 0.80 * smooth_ramp(patch, 0.26, 0.76)
    yield from rooted_woody_batches(
        cover,
        plant,
        surfaces,
        eye_xy,
        halo,
        xy[active],
        marks[active],
        minimum_fit=0.85,
        overhang=True,
        materials=("grass", "meadow", "scrub", "ground"),
    )
