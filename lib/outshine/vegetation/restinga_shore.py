"""Native creeping vegetation on the exposed sandy shelf of a restinga lagoon."""

from functools import cache

import numpy as np
import shapely

from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.vegetation.landscape_cover import smooth_ramp
from outshine.vegetation.observed_woody import OBSERVED_VARIANTS, ObservedPlant
from outshine.vegetation.open_cover import planting_surface, rooted_open_sites
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites
from outshine.vegetation.plants.cyperus import pedunculatus
from outshine.vegetation.plants.ipomoea import pes_caprae
from outshine.vegetation.restinga import SAND_SUPPORTS
from outshine.vegetation.woodland_sites import spaced_sites
from outshine.water.swash import FILM_DEPTH_M

SHORE_REACH_M = 75.0
DRY_BAND_M = 11.0
CREEPER = ObservedPlant(
    pes_caprae.TAXON_ID,
    pes_caprae.PROFILE,
    frozenset(),
    pes_caprae.creeper,
    reach=SHORE_REACH_M,
    spacing=0.25,
    candidates_m2=5.1,
    patch_m=1.2,
    fine_reach=10,
    salt=0xAF32,
    scale=(0.61, 1.37),
    burial_m=0.002,
)
SEDGE = ObservedPlant(
    pedunculatus.TAXON_ID,
    pedunculatus.PROFILE,
    frozenset(),
    pedunculatus.shoots,
    reach=SHORE_REACH_M,
    spacing=0.13,
    candidates_m2=18,
    patch_m=0.48,
    fine_reach=9,
    salt=0xEA9C,
    scale=(0.55, 1.43),
    burial_m=0.004,
)


@cache
def plant_radius(plant, variant):
    return max(
        np.linalg.norm(np.asarray(points)[:, :2], axis=1).max()
        for detailed in (True, False)
        for points, _ in plant.geometry(variant, detailed).values()
    )


def dry_clearance(swash, source, xy, height, distance):
    # The highest possible connected wave has pulse and group factors of one.
    max_head = swash.profile.runup_m * np.clip(
        1 - distance / swash.profile.reach_m, 0, 1
    )
    return height - swash.body.heights(source, xy) - max_head - FILM_DEPTH_M


def sites(cover, swash, surfaces, ground, area, eye, seed, plant):
    halo = plant.reach + 2
    samples = list(
        tile_sites(
            cover.source,
            eye,
            halo,
            seed ^ plant.salt,
            density=plant.candidates_m2,
            cell_size=2,
            footprint=area,
        )
    )
    if not samples:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*samples, strict=True))
    lon, lat = cover.coordinates(xy)
    native = cover.atlas.native_mask(lat, lon, plant.taxon)
    groups = patch_density(cover.source, xy, seed ^ plant.salt, scale=plant.patch_m)
    openings = patch_density(cover.source, xy, seed ^ 0x647B, scale=3.2)
    cover_fraction = smooth_ramp(0.65 * groups + 0.35 * openings, 0.36, 0.68)
    bank_distance = shapely.distance(swash.contact, shapely.points(xy))
    inland_fade = 1 - smooth_ramp(bank_distance, 4.0, DRY_BAND_M)
    selected = native & (marks[:, 2] < cover_fraction * inland_fade)
    rooted = rooted_open_sites(
        cover,
        surfaces,
        eye,
        halo,
        xy[selected],
        marks[selected],
        materials=SAND_SUPPORTS,
        habitat=area,
    )
    if rooted is None:
        return
    xy, marks, height, clearance = rooted
    variant = np.floor(OBSERVED_VARIANTS * np.mod(17 * marks[:, 0], 1)).astype(int)
    lower, upper = plant.scale
    scale = lower + (upper - lower) * np.mod(11 * marks[:, 0], 1)
    radius = scale * np.array([plant_radius(plant, int(v)) for v in variant])
    distance = shapely.distance(swash.contact, shapely.points(xy))
    dry = dry_clearance(swash, cover.source, xy, height, distance)
    eligible = np.flatnonzero((clearance > radius) & (dry > 0))
    bearing = np.arange(8) * (np.pi / 4)
    ring = np.column_stack((np.cos(bearing), np.sin(bearing)))
    limits = xy[eligible, None, :] + radius[eligible, None, None] * ring
    points = limits.reshape(-1, 2)
    edge = shapely.distance(swash.contact, shapely.points(points))
    clear_ring = dry_clearance(swash, cover.source, points, ground(points), edge) > 0
    eligible = eligible[clear_ring.reshape(-1, len(ring)).all(axis=1)]
    chosen = eligible[spaced_sites(xy[eligible], marks[eligible, 0], plant.spacing)]
    angles = 2 * np.pi * marks[:, 1]
    distance = np.linalg.norm(xy - eye, axis=1)
    # Use the same footprint and root positions for both levels of detail.
    fine = distance <= plant.fine_reach * scale
    for v in np.unique(variant[chosen]):
        rows = chosen[variant[chosen] == v]
        for detail in (False, True):
            visible = rows[(fine[rows] == detail) & (distance[rows] < plant.reach)]
            if len(visible):
                yield (
                    plant.geometry(int(v), detail),
                    xy[visible],
                    angles[visible],
                    scale[visible],
                )


def fitted_meshes(geometry, xy, angles, scale, height, swash, source, burial):
    anchors = np.column_stack((xy, np.zeros(len(xy))))
    parts = {}
    fits = np.ones(len(xy), dtype=bool)
    for material, (vertices, faces) in geometry.items():
        vertices = np.asarray(vertices)
        points, _ = scatter_mesh(
            (vertices, np.empty((0, 3), dtype=np.int32)), anchors, angles, scale
        )
        coords = points[:, :2]
        z = height(coords)
        shore = shapely.distance(swash.contact, shapely.points(coords))
        dry = dry_clearance(swash, source, coords, z, shore)
        fits &= (np.isfinite(z) & (dry > 0)).reshape(len(xy), -1).all(axis=1)
        points[:, 2] += z - burial
        parts[material] = points.reshape(len(xy), len(vertices), 3), np.asarray(faces)
    if fits.any():
        for material, (points, faces) in parts.items():
            size = points.shape[1]
            offsets = np.arange(fits.sum(), dtype=np.int32)[:, None, None] * size
            yield (
                material,
                (
                    points[fits].reshape(-1, 3).astype("f4"),
                    (offsets + faces).reshape(-1, 3).astype("i4"),
                ),
            )


def plant_batches(cover, swashes, surfaces, eye, seed):
    ground = None
    for swash in swashes:
        area = swash.sand.intersection(swash.contact.buffer(DRY_BAND_M))
        if area.is_empty or area.distance(shapely.Point(eye)) > SHORE_REACH_M:
            continue
        if ground is None:
            floor = planting_surface(
                surfaces, eye, SAND_SUPPORTS, reach=SHORE_REACH_M + 3
            )
            if floor is None:
                return
            ground = indexed_surface_elevations(floor)
        for plant in (CREEPER, SEDGE):
            if plant.taxon not in cover.atlas.species.records:
                continue
            for geometry, xy, angles, scale in sites(
                cover, swash, surfaces, ground, area, eye, seed, plant
            ):
                meshes = dict(
                    fitted_meshes(
                        geometry,
                        xy,
                        angles,
                        scale,
                        ground,
                        swash,
                        cover.source,
                        plant.burial_m,
                    )
                )
                if meshes:
                    yield plant.profile, None, meshes, ((0, 0, 0, 0, 1),)
