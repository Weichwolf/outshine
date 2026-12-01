"""Root sparse evergreen oak stands in observed Iberian wood pasture."""

from functools import cache

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import SOIL_MATERIALS, indexed_surface_elevations
from outshine.terrain.land_cover import COVER_LAYERS, cover_material
from outshine.vegetation.atlas import CROP_SURFACES
from outshine.vegetation.landscape_cover import smooth_ramp
from outshine.vegetation.open_cover import planting_surface
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.quercus import rotundifolia, suber
from outshine.vegetation.woodland import foliage_step, geometry, scaffold_parts
from outshine.vegetation.woodland_fork import joined_wood
from outshine.vegetation.woodland_sites import spaced_sites, stem_reservations
from outshine.vegetation.woodland_stem import rooted_stem

DEHESA_UNIT = "MFE25:bosque-adehesado"
OAKS = (rotundifolia, suber)
WOOD_PASTURE_PROFILE = "evergreen oak pasture"
OAK_HEIGHTS = tuple(
    height + 0.8 * spread for oak in OAKS for height, _, spread in oak.DIMENSIONS
)
STEM_SPACING_M = 5.2
ROOT_MARGIN_M = 1.25
ROOT_SINK_M = 0.08
PASTURE_CANDIDATES_PER_M2 = 0.014
# Each rendered blade group represents more leaves than the sampled axes carry.
LEAF_AREA_RATIO = 6.4


def pasture_mask(atlas, source, xy):
    lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
    indices, _ = atlas.observed_cells(lat, lon)
    return atlas.observation_mask(indices, (DEHESA_UNIT,))


def oak_cover(atlas, source, xy):
    lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
    indices, density = atlas.observed_cells(lat, lon)
    cover, _ = atlas.land_cells(lat, lon)
    meadow = atlas.observation_mask(indices, (DEHESA_UNIT,)) & np.isin(
        cover, (10, 20, 30)
    )
    shares = np.zeros((len(xy), len(OAKS)))
    for index in np.unique(indices[meadow]):
        taxa = dict(atlas.observations[index].canopy_taxa)
        shares[indices == index] = [taxa.get(oak.TAXON_ID, 0) for oak in OAKS]
    for column, oak in enumerate(OAKS):
        shares[:, column] *= atlas.native_mask(lat, lon, oak.TAXON_ID)
    return shares * (density * meadow * 0.0001)[:, None]


def pasture_grass_patches(cover, xy, seed, *, verge=None):
    lon, lat = cover.coordinates(xy)
    indices, _ = cover.atlas.observed_cells(lat, lon)
    present = cover.atlas.observation_mask(indices, (DEHESA_UNIT,))
    density = np.zeros(len(xy))
    for index in np.unique(indices[present]):
        density[indices == index] = cover.atlas.observations[index].herb_cover_pct or 0
    broad = patch_density(cover.source, xy[present], seed ^ 0x64D8, scale=2.4)
    fine = patch_density(cover.source, xy[present], seed ^ 0xA226, scale=0.54)
    clumps = smooth_ramp(0.55 * broad + 0.45 * fine, 0.34, 0.71)
    intensity = 0.007 + 0.024 * clumps
    if verge is not None:
        points = shapely.points(xy[present])
        distance = shapely.distance(points, verge)
        sheltered = 1 - smooth_ramp(distance, 0.30, 2.2)
        intensity += 0.028 * sheltered * smooth_ramp(0.39 * fine + 0.61 * broad, 0.27, 0.67)
    density[present] *= intensity
    return np.minimum(density, 1)


def pasture_trail_turf(cover, xy, seed):
    pasture = pasture_grass_patches(cover, xy, seed)
    fragments = patch_density(cover.source, xy, seed ^ 0x8132, scale=0.32)
    mix = 0.74 * pasture + 0.26 * fragments
    return smooth_ramp(mix, 0.29, 0.66) * (pasture > 0)


def pasture_sites(atlas, source, features, receipts, reach, seed):
    halo = reach + STEM_SPACING_M
    candidates = list(
        tile_sites(
            source,
            np.zeros(2),
            np.sqrt(2) * halo,
            seed ^ 0x5CBA,
            density=PASTURE_CANDIDATES_PER_M2,
            cell_size=16,
            receipts=receipts,
        )
    )
    if not candidates:
        return np.empty((0, 2)), np.empty((0, 3))
    xy, marks = (np.concatenate(items) for items in zip(*candidates, strict=True))
    cover = oak_cover(atlas, source, xy)
    total = cover.sum(axis=1)
    patch = patch_density(source, xy, seed ^ 0x481F, scale=12)
    eligible = marks[:, 2] < total * (1.08 + 0.68 * patch)
    xy, marks, cover, total = (
        xy[eligible],
        marks[eligible],
        cover[eligible],
        total[eligible],
    )
    bounds = shapely.box(-halo, -halo, halo, halo)
    reservations = stem_reservations(features, bounds, margin=ROOT_MARGIN_M)
    exposed = shapely.union_all(
        [
            shapely.make_valid(shape)
            for layer, shape, tags in features
            if layer in COVER_LAYERS
            and bounds.intersects(shape)
            and cover_material(layer, tags)
            in (CROP_SURFACES | {"bare rock", "quarry", "scree"})
        ]
    )
    allowed = ~shapely.intersects_xy(reservations.union(exposed), *xy.T)
    xy, marks, cover, total = (
        xy[allowed],
        marks[allowed],
        cover[allowed],
        total[allowed],
    )
    keep = spaced_sites(xy, marks[:, 0], STEM_SPACING_M)
    keep &= np.all(np.abs(xy) < reach, axis=1)
    species = marks[:, 1] * total >= cover[:, 0]
    form = 2 * species + (patch_density(source, xy, seed ^ 0xAF5A, scale=0.21) > 0.5)
    rotation = np.mod(marks[:, 0] * 13, 1)
    scale = 0.82 + 0.32 * np.mod(marks[:, 1] * 29, 1)
    return xy[keep], np.column_stack((form, rotation, scale))[keep]


@cache
def oak_plan(form):
    return OAKS[form // 2].plan(form % 2)


@cache
def oak_geometry(form, group, *, has_stem=True):
    oak = OAKS[form // 2]
    meshes = geometry(
        oak_plan(form),
        group,
        has_stem=has_stem,
        species="oak",
        leaf_area_ratio=LEAF_AREA_RATIO,
    )
    return {
        material: (
            np.asarray(meshes[name][0], dtype=np.float32),
            np.asarray(meshes[name][1], dtype=np.int32),
        )
        for name, material in (("oak bark", oak.BARK), ("foliage", oak.LEAVES))
        if name in meshes
    }


def pasture_batches(
    surfaces, stand, eye, radius, focal, *, exclusion=None, eye_route=None
):
    xy, marks = stand
    owned = np.all(np.abs(xy) < radius, axis=1)
    if exclusion is not None:
        owned &= ~shapely.intersects_xy(exclusion.buffer(ROOT_MARGIN_M), *xy.T)
    xy, marks = xy[owned], marks[owned]
    if not len(xy):
        return
    ground = planting_surface(surfaces, np.zeros(2), SOIL_MATERIALS, reach=radius)
    if ground is None:
        return
    sample = indexed_surface_elevations(ground)
    z = sample(xy)
    distance = (
        shapely.distance(shapely.points(xy), eye_route)
        if eye_route is not None
        else np.linalg.norm(xy - eye, axis=1)
    )
    stems = MeshBuffers()
    placements = {}
    scaffolds = {}
    for point, height, (form, turn, scale), depth in zip(
        xy, z, marks, distance, strict=True
    ):
        if not np.isfinite(height):
            continue
        form = int(form)
        plan = oak_plan(form)
        pixels = plan.blades[0].width * scale * focal / max(1, depth)
        group = max(4, foliage_step(pixels, compound=False))
        position = np.array([*point, height - ROOT_SINK_M])
        angle = 2 * np.pi * turn
        rooted = depth < 24
        if rooted:
            # The collar conforms to the same solved mesh as the anchor.
            domain = shapely.Point(point).buffer(ROOT_MARGIN_M)
            stem = rooted_stem(
                plan,
                domain,
                sample,
                position,
                angle,
                scale,
                oak=True,
                seed=int(turn * 2**32),
            )
            key = form, group
            if key not in scaffolds:
                scaffolds[key] = tuple(scaffold_parts(plan, group, "oak"))
            stems.add(
                OAKS[form // 2].BARK,
                *joined_wood(
                    stem, scaffolds[key], position, angle, scale, plan.radii(())[0]
                ),
            )
        placements.setdefault((form, group, rooted), []).append(
            (*position, angle, scale)
        )
    if stems:
        yield WOOD_PASTURE_PROFILE, None, stems, np.array([[0, 0, 0, 0, 1]])
    for (form, group, rooted), poses in placements.items():
        yield (
            OAKS[form // 2].TAXON_ID,
            group,
            oak_geometry(form, group, has_stem=not rooted),
            np.asarray(poses),
        )
