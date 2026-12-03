"""Compose patchy vegetation and dry litter on open restinga sand."""

import numpy as np
import shapely
from scipy.spatial import cKDTree

from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.vegetation.floor_litter import fitted_leaves
from outshine.vegetation.landscape_cover import smooth_ramp
from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.open_cover import planting_surface, rooted_open_sites
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.ipomoea import imperati
from outshine.vegetation.plants.neoregelia import cruenta
from outshine.vegetation.plants.pilosocereus import arrabidae

SAND_SUPPORTS = ("ground", "sand", "grass", "meadow", "scrub")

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
CACTUS = ObservedPlant(
    arrabidae.TAXON_ID,
    arrabidae.PROFILE,
    frozenset(),
    arrabidae.shrub,
    reach=100,
    spacing=1.4,
    candidates_m2=0.19,
    patch_m=2.2,
    fine_reach=12,
    salt=0x2CA4,
    scale=(0.42, 1.30),
    burial_m=0.020,
)
SAND_RUNNER = ObservedPlant(
    imperati.TAXON_ID,
    imperati.PROFILE,
    frozenset(),
    imperati.creeper,
    reach=38,
    spacing=0.58,
    candidates_m2=0.65,
    patch_m=0.96,
    fine_reach=13,
    salt=0x7129,
    scale=(0.51, 1.14),
    burial_m=0.006,
)


def plant_batches(cover, surfaces, area, eye_xy, seed):
    for plant in (BROMELIAD, CACTUS, SAND_RUNNER):
        yield from on_sand(plant, cover, surfaces, area, eye_xy, seed)


def on_sand(plant, cover, surfaces, area, eye_xy, seed):
    halo = plant.reach + plant.spacing
    if (
        area is None
        or plant.taxon not in cover.atlas.species.records
        or not shapely.dwithin(area, shapely.Point(eye_xy), halo)
    ):
        return
    local_seed = seed ^ plant.salt
    sites = list(
        tile_sites(
            cover.source,
            eye_xy,
            halo,
            local_seed,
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
    clumps = patch_density(cover.source, xy, local_seed, scale=plant.patch_m)
    # All species respond to the same metre-scale openings. Local clusters
    # differ with taxon, so bare corridors persist between mixed stands.
    openings = shelter(cover.source, xy, seed)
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
        materials=SAND_SUPPORTS,
    )


def shelter(source, xy, seed):
    return patch_density(source, xy, seed ^ BROMELIAD.salt ^ 0x625B, scale=3.4)


def litter_batches(cover, surfaces, area, eye_xy, seed, plants):
    reach = 19.0
    leaf_range = (0.030, 0.170)
    if area is None or not shapely.dwithin(area, shapely.Point(eye_xy), reach):
        return
    ground = planting_surface(surfaces, eye_xy, SAND_SUPPORTS, reach=reach)
    if ground is None:
        return
    sites = list(tile_sites(
        cover.source, eye_xy, reach, seed ^ 0x166D, density=100, cell_size=1,
        footprint=area,
    ))
    if not sites:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
    pockets = patch_density(cover.source, xy, seed ^ 0x15E8, scale=0.53)
    protected = smooth_ramp(shelter(cover.source, xy, seed), 0.37, 0.78)
    density = smooth_ramp(pockets, 0.34, 0.74) * (0.055 + 0.66 * protected)
    stems = [positions[:, [0, 1, 4]] for profile, _, _, positions in plants
             if profile != SAND_RUNNER.profile]
    if stems:
        stems = np.concatenate(stems)
        distance, nearest = cKDTree(stems[:, :2]).query(xy)
        skirt = 1 - smooth_ramp(distance / stems[nearest, 2], 0.11, 0.69)
        density = np.maximum(density, skirt * (0.43 + 0.49 * pockets))
    fade = 1 - smooth_ramp(np.linalg.norm(xy - eye_xy, axis=1), 12, reach)
    weight = density * fade
    present = marks[:, 2] < weight
    sizes = np.sqrt(
        (weight[present] - marks[present, 2]) / (density[present] - marks[present, 2])
    )
    rooted = rooted_open_sites(
        cover, surfaces, eye_xy, reach, xy[present],
        np.column_stack((marks[present], sizes)),
        materials=SAND_SUPPORTS, habitat=area,
    )
    if rooted is None:
        return
    xy, marks, _, clearance = rooted
    fits = clearance > leaf_range[1]
    yield from fitted_leaves(
        indexed_surface_elevations(ground), xy[fits], marks[fits, :-1], marks[fits, -1],
        leaf_range=leaf_range,
    )
