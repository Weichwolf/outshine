"""Root individually inventoried trees on the solved local ground."""

from zlib import crc32

import numpy as np

from outshine.terrain.ground_surface import SOIL_MATERIALS, indexed_surface_elevations
from outshine.vegetation.open_cover import planting_surface, rooted_open_sites
from outshine.vegetation.plants.fitzroya import cupressoides
from outshine.vegetation.plants.howea import forsteriana
from outshine.vegetation.plants.hymenophyllum import umbratile

TREE_RECIPES = {
    forsteriana.TAXON_ID: (
        forsteriana.PROFILE,
        forsteriana.VARIANTS,
        forsteriana.kentia_palm,
    ),
}
RECORDED_TAXA = frozenset(TREE_RECIPES) | {cupressoides.TAXON_ID}
REACH_M = 180.0


def recorded_tree_batches(cover, surfaces, eye_xy):
    if cover is None:
        return
    lon, lat = cover.coordinates(np.array([eye_xy - REACH_M, eye_xy + REACH_M]))
    records = [
        tree
        for tree in cover.atlas.recorded_trees((lon[0], lat[0], lon[1], lat[1]))
        if tree.taxon in RECORDED_TAXA and tree.taxon in cover.atlas.species.records
    ]
    if not records:
        return
    xy = cover.source.metric(
        np.array([tree.longitude for tree in records]),
        np.array([tree.latitude for tree in records]),
    )
    distance = np.linalg.norm(xy - eye_xy, axis=1)
    within = np.flatnonzero(distance < REACH_M)
    supported = rooted_open_sites(
        cover,
        surfaces,
        eye_xy,
        REACH_M,
        xy[within],
        within,
        materials=SOIL_MATERIALS,
        overhang=True,
    )
    if supported is None:
        return
    positions, indices, heights, clearances = supported
    for position, index, ground, clearance in zip(
        positions, indices, heights, clearances, strict=True
    ):
        tree = records[index]
        identity = f"{tree.source}:{tree.asset_id}"
        key = crc32(identity.encode())
        angle = 2 * np.pi * key / 2**32
        if tree.taxon == cupressoides.TAXON_ID:
            profile = cupressoides.PROFILE
            support = planting_surface(
                surfaces, position, SOIL_MATERIALS, reach=tree.dbh_m
            )
            if support is None:
                continue
            sample = indexed_surface_elevations(support)
            cos, sin = np.cos(angle), np.sin(angle)
            frame = np.array([[cos, sin], [-sin, cos]])

            def grade(xy, sample=sample, position=position, frame=frame, ground=ground):
                return sample(position + xy @ frame) - ground

            epiphyte_grade = None
            if umbratile.habitat(cover, position, ground + cover.source.datum):
                canonical_ground = cover.source.covered_height(position[None, :])[0]

                def epiphyte_grade(
                    xy,
                    position=position,
                    frame=frame,
                    canonical_ground=canonical_ground,
                ):
                    return (
                        cover.source.covered_height(position + xy @ frame)
                        - canonical_ground
                    )

            geometry = cupressoides.rooted_geometry(
                tree.height_m,
                tree.dbh_m,
                tree.canopy_ns_m,
                grade,
                clearance,
                distance[index],
                key,
                epiphyte_grade=epiphyte_grade,
            )
            if geometry is None:
                continue
        else:
            profile, count, recipe = TREE_RECIPES[tree.taxon]
            geometry = recipe(
                key % count,
                distance[index] < 46.0,
                tree.height_m,
                tree.canopy_ns_m,
                tree.dbh_m,
                angle,
            )
        yield (
            profile,
            identity,
            geometry,
            np.array([[*position, ground, angle, 1.0]]),
        )
