"""Place terrestrial bromeliads on evidenced restinga sand openings."""

import numpy as np
import shapely

from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.neoregelia import cruenta

BROMELIAD = ObservedPlant(
    cruenta.TAXON_ID,
    cruenta.PROFILE,
    frozenset(),
    cruenta.rosette,
    reach=64,
    spacing=0.72,
    candidates_m2=1.26,
    patch_m=1.2,
    fine_reach=17,
    salt=0x8C7A,
    scale=(0.56, 1.20),
    burial_m=0.014,
)


def bromeliad_batches(cover, surfaces, area, eye_xy, seed):
    plant = BROMELIAD
    halo = plant.reach + plant.spacing
    if (
        area is None
        or plant.taxon not in cover.atlas.species.records
        or not shapely.dwithin(area, shapely.Point(eye_xy), halo)
    ):
        return
    seed ^= plant.salt
    sites = list(
        tile_sites(
            cover.source,
            eye_xy,
            halo,
            seed,
            density=plant.candidates_m2,
            cell_size=4,
            footprint=area,
        )
    )
    if not sites:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
    lon, lat = cover.coordinates(xy)
    native = cover.atlas.native_mask(lat, lon, plant.taxon)
    clumps = patch_density(cover.source, xy, seed, scale=plant.patch_m)
    openings = patch_density(cover.source, xy, seed ^ 0x625B, scale=3.4)
    density = np.clip((0.60 * clumps + 0.40 * openings - 0.38) * 1.7, 0, 0.74)
    keep = native & (marks[:, 2] < density)
    yield from rooted_woody_batches(
        cover,
        plant,
        surfaces,
        eye_xy,
        halo,
        xy[keep],
        marks[keep],
        habitat=area,
        materials=("ground", "sand", "grass", "meadow", "scrub"),
    )
