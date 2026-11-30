"""Root individually inventoried trees on the solved local ground."""

from zlib import crc32

import numpy as np

from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.plants.howea import forsteriana

TREE_RECIPES = {
    forsteriana.TAXON_ID: (
        forsteriana.PROFILE,
        forsteriana.VARIANTS,
        forsteriana.kentia_palm,
    ),
}
REACH_M = 180.0


def recorded_tree_batches(cover, surfaces, eye_xy):
    if cover is None:
        return
    lon, lat = cover.coordinates(np.array([eye_xy - REACH_M, eye_xy + REACH_M]))
    records = [
        tree
        for tree in cover.atlas.recorded_trees((lon[0], lat[0], lon[1], lat[1]))
        if tree.taxon in TREE_RECIPES and tree.taxon in cover.atlas.species.records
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
    positions, indices, heights, _ = supported
    for position, index, ground in zip(positions, indices, heights, strict=True):
        tree = records[index]
        profile, count, recipe = TREE_RECIPES[tree.taxon]
        identity = f"{tree.source}:{tree.asset_id}"
        key = crc32(identity.encode())
        angle = 2 * np.pi * key / 2**32
        near = distance[index] < 46.0
        geometry = recipe(
            key % count,
            near,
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
