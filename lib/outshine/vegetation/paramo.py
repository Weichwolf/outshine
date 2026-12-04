"""Ground-layer cover for grass páramo and its Andean woodland patches."""

import numpy as np
import shapely

from outshine.geometry.polygons import polygons
from outshine.terrain.ground_surface import ROUTE_MATERIALS
from outshine.terrain.surface_relief import refine_surface_relief
from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.open_cover import (
    mesh_footprint,
    planting_surface,
    rooted_open_sites,
)
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.blechnum import loxense
from outshine.vegetation.plants.cinnagrostis import intermedia

CORDILLERA_CENTRAL_PARAMO = 590
NORTHERN_ANDEAN_PARAMO = 593
PARAMO_REGIONS = (CORDILLERA_CENTRAL_PARAMO, NORTHERN_ANDEAN_PARAMO)
GEOMETRY_REACH_M = 68.0
LANDSCAPE_REACH_M = 180.0
SOIL_RELIEF_REACH_M = 22.0
SOIL_RELIEF_CLEARANCE_M = 0.22
WOODLAND_FERN = ObservedPlant(
    loxense.TAXON_ID,
    "blechnum-loxense-1",
    frozenset(),
    loxense.crown,
    reach=33.0,
    spacing=0.71,
    candidates_m2=1.24,
    patch_m=0.82,
    fine_reach=8.5,
    salt=0x513D,
    scale=(0.72, 1.13),
    burial_m=0.015,
)


def available(cover, centre, reach, *, taxon=intermedia.TAXON_ID):
    if cover is None:
        return False
    catalog = getattr(cover.atlas, "species", None)
    if taxon is not None and (catalog is None or taxon not in catalog.records):
        return False
    longitude, latitude = cover.coordinates(np.array([centre - reach, centre + reach]))
    return cover.atlas.contains_ecoregions(
        (longitude[0], latitude[0], longitude[1], latitude[1]), PARAMO_REGIONS
    )


def woodland_habitat(cover, xy, *, taxon=None):
    land, region = cover.land_cells(xy, include_wood=True)
    candidates = np.flatnonzero((land == 10) & np.isin(region, PARAMO_REGIONS))
    strength = np.zeros(len(xy))
    if len(candidates):
        if taxon is not None:
            longitude, latitude = cover.coordinates(xy[candidates])
            native = cover.atlas.native_mask(latitude, longitude, taxon)
            candidates = candidates[native]
        height = cover.source.covered_height(xy[candidates]) + cover.source.datum
        envelope = np.minimum((height - 3380) / 200, (4190 - height) / 180)
        strength[candidates] = np.nan_to_num(np.clip(envelope, 0, 1))
    return strength


def woodland_ferns(cover, surfaces, centre, seed):
    plant = WOODLAND_FERN
    halo = plant.reach + plant.spacing
    ground = planting_surface(surfaces, centre, ("forest floor",), reach=halo + 5)
    if ground is None:
        return
    woodland = mesh_footprint(ground)
    sites = list(
        tile_sites(
            cover.source,
            centre,
            halo,
            seed ^ plant.salt,
            density=plant.candidates_m2,
            cell_size=4,
        )
    )
    if not sites:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
    habitat = woodland_habitat(cover, xy, taxon=plant.taxon)
    supported = (habitat > 0) & shapely.contains_xy(woodland, *xy.T)
    xy, marks, habitat = xy[supported], marks[supported], habitat[supported]
    # The mapped edge stays fixed when the solved soil is retessellated.
    mapped_edge = shapely.union_all(
        [
            part.exterior
            for name, geometry in cover.overrides
            if name == "wood"
            for part in polygons(geometry)
        ]
    )
    distance = np.nan_to_num(shapely.distance(shapely.points(xy), mapped_edge), nan=4.0)
    interior = np.clip(distance / 4.0, 0, 1)
    patches = patch_density(cover.source, xy, seed ^ 0x5D5E, scale=plant.patch_m)
    keep = marks[:, 2] < habitat * (1 - 0.65 * interior) * (0.10 + 0.82 * patches**1.7)
    yield from rooted_woody_batches(
        cover,
        plant,
        surfaces,
        centre,
        halo,
        xy[keep],
        marks[keep],
        habitat=woodland,
        materials=("forest floor",),
    )


def suitability(cover, xy):
    land, ecoregion = cover.land_cells(xy)
    allowed = np.isin(land, (20, 30)) & np.isin(ecoregion, PARAMO_REGIONS)
    strength = np.zeros(len(xy))
    if allowed.any():
        indices = np.flatnonzero(allowed)
        longitude, latitude = cover.coordinates(xy[indices])
        native = cover.atlas.native_mask(latitude, longitude, intermedia.TAXON_ID)
        indices = indices[native]
        if len(indices):
            height = cover.source.covered_height(xy[indices]) + cover.source.datum
            montane = np.minimum((height - 3200) / 250, (4490 - height) / 290)
            strength[indices] = np.where(
                np.isfinite(montane), np.clip(montane, 0, 1), 0
            ) * np.where(land[indices] == 30, 1.0, 0.46)
    return strength


def grass_density(source, xy, seed):
    stands = patch_density(source, xy, seed ^ 0xC1A6, scale=1.8)
    openings = patch_density(source, xy, seed ^ 0x35AD, scale=0.48)
    return (0.23 + 0.77 * stands**0.64) * (0.74 + 0.26 * openings)


def organic_soil(cover, xy):
    longitude, latitude = cover.coordinates(xy)
    carbon = cover.atlas.organic_carbon_cells(latitude, longitude)
    strength = np.nan_to_num(np.clip((carbon - 24) / 72, 0, 1))
    return strength * suitability(cover, xy)


def soil_structure(source, xy, seed):
    pockets = patch_density(source, xy, seed ^ 0x8DA3, scale=0.28)
    fines = patch_density(source, xy, seed ^ 0xC35B, scale=0.084)
    return pockets, fines


def ground_relief(cover, surfaces, centre, seed):
    reserve = planting_surface(
        surfaces,
        centre,
        (*ROUTE_MATERIALS, "water", "foundation"),
        reach=SOIL_RELIEF_REACH_M,
    )

    def displacement(points, distance_to_boundary, _):
        xy = points[:, :2]
        carbon = organic_soil(cover, xy)
        pockets, fines = soil_structure(cover.source, xy, seed)
        setback = distance_to_boundary(xy, SOIL_RELIEF_CLEARANCE_M + 0.63)
        edge = np.clip((setback - SOIL_RELIEF_CLEARANCE_M) / 0.63, 0, 1)
        distance = np.linalg.norm(xy - centre, axis=1)
        fade = np.clip((SOIL_RELIEF_REACH_M - distance) / 8.0, 0, 1)
        metres = 0.052 * (0.67 * pockets + 0.33 * fines - 0.5)
        return carbon * metres * edge**2 * (3 - 2 * edge) * fade**2 * (3 - 2 * fade)

    return refine_surface_relief(
        surfaces["ground"],
        centre,
        displacement,
        reach_m=SOIL_RELIEF_REACH_M,
        step_m=0.22,
        clearance_m=SOIL_RELIEF_CLEARANCE_M,
        reserve=reserve,
        exclusion=cover.exclusion,
    )


def tuft_instances(cover, surfaces, eye, seed):
    centre = eye[:2]
    candidates = list(
        tile_sites(
            cover.source,
            centre,
            GEOMETRY_REACH_M,
            seed ^ 0xC13C,
            density=6.7,
            cell_size=2.5,
        )
    )
    if not candidates:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
    distance = np.linalg.norm(xy - centre, axis=1)
    near_weight = np.clip((GEOMETRY_REACH_M - distance) / 32.0, 0, 1)
    density = grass_density(cover.source, xy, seed) * suitability(cover, xy)
    selected = marks[:, 2] < density * near_weight
    rooted = rooted_open_sites(
        cover, surfaces, centre, GEOMETRY_REACH_M, xy[selected], marks[selected]
    )
    if rooted is None:
        return
    xy, marks, height, clearance = rooted
    anchors = np.column_stack((xy, height))
    detailed = np.linalg.norm(xy - centre, axis=1) < 13.0 + 5.0 * marks[:, 1]
    variant = np.floor(4 * np.mod(13 * marks[:, 0], 1)).astype(int)
    angles = 2 * np.pi * marks[:, 0]
    scale = 0.64 + 0.43 * marks[:, 1] + 0.13 * grass_density(cover.source, xy, seed)
    for close in (False, True):
        for form in range(4):
            meshes, radius = intermedia.tuft(form, close)
            fitted = np.minimum(scale, (clearance - 0.025) / radius)
            keep = (detailed == close) & (variant == form) & (fitted >= 0.44)
            if keep.any():
                placements = np.column_stack(
                    (anchors[keep], angles[keep], fitted[keep])
                )
                yield (
                    f"Cinnagrostis intermedia {form + 1}{' near' if close else ''}",
                    dict(meshes),
                    placements,
                )
