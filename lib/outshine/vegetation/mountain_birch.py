"""Polycormic mountain birches and ericaceous ground cover of Scandinavian woodland."""

from functools import cache

import numpy as np
import shapely
from scipy.spatial.transform import Rotation

from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
    surface_elevations,
)
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.open_cover import planting_surface
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites
from outshine.vegetation.woodland_leaves import crown_sector_hulls
from outshine.vegetation.woodland_shrubs import shrub_mesh
from outshine.vegetation.woodland_sites import spaced_sites
from outshine.world.mesh import Meshes

BIRCH_ECOREGION = 780
BIRCH_PROFILE = "mountain birch"
BIRCH_BARK = "mountain birch bark"
BIRCH_LEAVES = "mountain birch leaves"
BIRCH_FLOOR = "birch forest floor"
BIRCH_PATH = "birch forest footpath"
BIRCH_HEIGHT = (3.45, 4.35, 5.05, 5.85)
LEADERS = (3, 4, 5, 4)
ROOT_RESERVATION_M = 0.64
ROOT_SINK_M = 0.085
SPACING_M = 2.7
STAND_REACH_M = 660
FIELD_REACH_M = 74
FIELD_MATERIALS = ("bilberry leaves", "lingonberry leaves", "crowberry leaves")


def birch_mask(atlas, source, xy, *, field=False):
    lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
    cover, region = atlas.land_cells(lat, lon)
    woodland = np.isin(cover, (10, 20, 30)) if field else cover == 10
    return (region == BIRCH_ECOREGION) & woodland


def birch_sites(source, domain, reach, seed, evidence, receipts):
    reach = min(reach, STAND_REACH_M)
    halo = reach + SPACING_M
    empty = np.empty((0, 2)), np.empty((0, 3))
    if domain is None or domain.is_empty:
        return empty
    candidates = list(
        tile_sites(
            source,
            np.zeros(2),
            np.sqrt(2) * halo,
            seed ^ 0x3CE9,
            density=0.028,
            cell_size=12,
            receipts=receipts,
        )
    )
    if not candidates:
        return empty
    xy, marks = (np.concatenate(items) for items in zip(*candidates, strict=True))
    inside = np.all(np.abs(xy) < halo, axis=1) & shapely.contains_xy(domain, *xy.T)
    xy, marks = xy[inside], marks[inside]
    patch = patch_density(source, xy, seed ^ 0x1F53, scale=8.1)
    scale = 0.76 + 0.44 * marks[:, 1]
    allowed = evidence(xy) & (marks[:, 2] < 0.47 + 0.52 * patch)
    allowed &= shapely.distance(shapely.points(xy), domain.boundary) > (
        ROOT_RESERVATION_M * scale + 0.06
    )
    xy, marks, scale = xy[allowed], marks[allowed], scale[allowed]
    keep = spaced_sites(
        xy, patch_density(source, xy, seed ^ 0x9B42, scale=0.125), SPACING_M
    )
    keep &= np.all(np.abs(xy) < reach, axis=1)
    forms = np.minimum(3, np.floor(4 * marks[:, 0])).astype(int)
    marks = np.column_stack((forms, np.mod(marks[:, 1] * 19, 1), scale))
    return xy[keep], marks[keep]


def birch_leader(form, index, length, radius, bend, detailed):
    stem = AxisLevel(
        branches=1,
        length=length,
        base_radius=radius,
        tip_radius=0.006,
        bend=bend,
        bend_variation=0.085,
    )
    limbs = AxisLevel(
        branches=8 if detailed else 6,
        length=(0.87 + 0.205 * length) * (1 - 0.07 * (index % 3)),
        base_radius=0.035,
        tip_radius=0.0023,
        radius_parent_ratio=0.53,
        first=0.30,
        last=0.96,
        tip_scale=0.37,
        angle=1.19,
        angle_tip=0.88,
        angle_variation=0.40,
        azimuth_variation=0.69,
        bend=0.12,
        bend_variation=0.22,
        upward_bias=0.19,
        length_shape="rounded",
    )
    twigs = AxisLevel(
        branches=9 if detailed else 6,
        length=0.66,
        base_radius=0.0026,
        tip_radius=0.00050,
        radius_parent_ratio=0.44,
        first=0.26,
        last=0.97,
        angle=1.13,
        angle_variation=0.35,
        azimuth_variation=0.60,
        bend=-0.30,
        bend_variation=0.23,
        length_shape="rounded",
        leaf_internode=0.021 if detailed else 0.053,
        leaf_sky_alignment=0.49,
        arrangement="distichous",
    )
    blade = Blade(
        length=0.053 if detailed else 0.098,
        width=0.035 if detailed else 0.065,
        widest=0.44,
        lobes=8 if detailed else 0,
        lobe_depth=0.08,
        bend=0.13,
        fold=0.26,
        petiole=0.012,
    )
    return PlantPlan(37419 + 113 * form + 19 * index, (stem, limbs, twigs), (blade,))


def birch_leaders(form, detailed):
    rng = np.random.default_rng(4603 + 121 * form)
    for leader in range(LEADERS[form]):
        bearing = leader * 2.399963 + rng.uniform(-0.43, 0.43)
        initial_lean = rng.uniform(0.055, 0.25) + 0.02 * leader
        bend = rng.uniform(0.18, 0.40)
        length = BIRCH_HEIGHT[form] * rng.uniform(0.64, 0.96)
        radius = (0.054 + 0.012 * form) * rng.uniform(0.72, 1.44)
        origin = np.array([0.0, -rng.uniform(0.03, 0.24), 0.0])
        rotation = Rotation.from_euler("ZX", (bearing, initial_lean))
        yield (
            birch_leader(form, leader, length, radius, bend, detailed),
            origin,
            rotation,
        )


@cache
def birch_geometry(form, detailed):
    meshes = Meshes()
    for plan, origin, rotation in birch_leaders(form, detailed):
        parts, _ = shrub_mesh(plan, BIRCH_BARK, BIRCH_LEAVES, 3 if detailed else 2)
        for name, (vertices, faces) in parts.items():
            meshes.add(name, rotation.apply(vertices + origin), faces)
    return {name: tuple(map(np.asarray, mesh)) for name, mesh in meshes.items()}


@cache
def birch_crown(form):
    meshes = Meshes()
    template = birch_geometry(form, False)
    leaves = template[BIRCH_LEAVES][0]
    east, north = (leaves[:, :2] - leaves[:, :2].mean(axis=0)).T
    sectors = np.floor(np.mod(np.arctan2(east, north), 2 * np.pi) * (9 / (2 * np.pi)))
    headings = np.arange(9) * 2.399963
    directions = np.array(
        [
            [np.cos(a) * np.cos(e), np.sin(a) * np.cos(e), np.sin(e)]
            for e in (-1.48, -0.4, 0.4, 1.48)
            for a in headings
        ]
    )
    for part in crown_sector_hulls(leaves, sectors, directions):
        meshes.add(BIRCH_LEAVES, *part)
    for plan, origin, rotation in birch_leaders(form, False):
        stem = plan.levels[0]
        mesh = axis_mesh(
            stem.length, stem.bend, stem.base_radius, stem.tip_radius, 4, 5
        )
        upright = mesh["vertices"][:, (0, 2, 1)] * (1, -1, 1)
        meshes.add(BIRCH_BARK, rotation.apply(upright + origin), mesh["faces"])
    return meshes


def rooted_birch_stems(wood, poses, sample):
    z = wood[0][:, 2]
    active = z < 0.84
    weight = np.clip(1 - z[active] / 0.84, 0, 1)
    weight *= weight * (3 - 2 * weight)
    vertices, faces = scatter_mesh(wood, poses[:, :3], poses[:, 3], poses[:, 4])
    points = vertices.reshape(len(poses), -1, 3)
    lower = points[:, active].copy()
    support = sample(lower[..., :2].reshape(-1, 2)).reshape(len(poses), -1)
    delta = support - poses[:, None, 2] - ROOT_SINK_M
    lower[..., 2] += np.where(np.isfinite(delta), delta, 0) * weight
    points[:, active] = lower
    return vertices, faces


def birch_batches(surfaces, stand, eye, radius, *, eye_route=None):
    xy, marks = stand
    owned = np.all(np.abs(xy) < radius, axis=1)
    xy, marks = xy[owned], marks[owned]
    if not len(xy):
        return
    mesh = planting_surface(
        surfaces, np.zeros(2), ("forest floor", "ground"), reach=radius
    )
    if mesh is None:
        return
    sample = indexed_surface_elevations(mesh)
    height = sample(xy)
    poses = np.column_stack(
        (xy, height - ROOT_SINK_M, 2 * np.pi * marks[:, 1], marks[:, 2])
    )
    distance = (
        shapely.distance(shapely.points(xy), eye_route)
        if eye_route is not None
        else np.linalg.norm(xy - eye, axis=1)
    )
    stems = Meshes()
    for form in range(4):
        active = (marks[:, 0] == form) & np.isfinite(height)
        near = active & (distance < 25)
        middle = active & (distance >= 25) & (distance < 94)
        far = active & (distance >= 94)
        if near.any():
            detail = birch_geometry(form, True)
            stems.add(
                BIRCH_BARK, *rooted_birch_stems(detail[BIRCH_BARK], poses[near], sample)
            )
            yield BIRCH_PROFILE, form, {BIRCH_LEAVES: detail[BIRCH_LEAVES]}, poses[near]
        if middle.any():
            yield BIRCH_PROFILE, form, birch_geometry(form, False), poses[middle]
        if far.any():
            yield BIRCH_PROFILE, form, birch_crown(form), poses[far]
    if stems:
        yield "rooted mountain birch", None, stems, np.array([[0, 0, 0, 0, 1]])


@cache
def field_geometry(species, form, detailed):
    rng = np.random.default_rng(24493 + 379 * species + 73 * form)
    count = 48 if detailed else 14
    length = (0.063, 0.045, 0.031)[species] * (1 if detailed else 1.85)
    width = (0.037, 0.027, 0.014)[species] * (1 if detailed else 1.85)
    blade = Blade(length=length, width=width, widest=0.53, fold=0.21).mesh(2)
    patch = rng.uniform(0.033, 0.31, count)
    angle = rng.uniform(0, 2 * np.pi, count)
    heights = (0.26, 0.17, 0.106)[species] * rng.uniform(0.44, 1.17, count)
    heights *= 1.12 - 1.22 * patch
    xy = np.column_stack((np.cos(angle), np.sin(angle))) * patch[:, None]
    rotation = Rotation.from_euler("ZX", np.c_[angle, rng.uniform(-0.27, 0.82, count)])
    mats = rotation.as_matrix()
    tips = np.c_[xy, heights]
    positions = np.einsum("kij,nj->kni", mats, blade["vertices"]) + tips[:, None]
    side = np.c_[-np.sin(angle), np.cos(angle), np.zeros(count)] * 0.0019
    twigs = np.stack((side, -side, tips - side * 0.25, tips + side * 0.25), axis=1)
    twig_faces = np.array(((0, 1, 2), (0, 2, 3))) + positions.shape[1]
    positions = np.concatenate((positions, twigs), axis=1)
    topology = np.vstack((blade["faces"], twig_faces))
    faces = topology[None] + np.arange(count)[:, None, None] * positions.shape[1]
    return positions.reshape(-1, 3), faces.reshape(-1, 3)


def birch_field(mesh, source, domain, eye, seed, evidence):
    if domain is None or domain.is_empty:
        return
    clips = list(
        tile_sites(
            source, eye[:2], FIELD_REACH_M, seed ^ 0x34E2, density=7.0, cell_size=4
        )
    )
    if not clips:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*clips, strict=True))
    inside = shapely.contains_xy(domain, *xy.T)
    xy, marks = xy[inside], marks[inside]
    distance = np.linalg.norm(xy - eye[:2], axis=1)
    cover = patch_density(source, xy, seed ^ 0x4E57, scale=1.2)
    fade = np.clip((FIELD_REACH_M - distance) / 17, 0, 1)
    density = np.clip(0.62 + 0.46 * cover - distance / 80, 0, 1) * fade
    visible = (marks[:, 2] < density) & evidence(xy)
    xy, marks, distance = xy[visible], marks[visible], distance[visible]
    scale = 0.71 + 0.71 * marks[:, 1]
    clearance = shapely.distance(domain.boundary, shapely.points(xy))
    inside = clearance > 0.43 * scale
    xy, marks, scale, distance = (
        xy[inside],
        marks[inside],
        scale[inside],
        distance[inside],
    )
    height = surface_elevations(mesh, xy)
    patch = patch_density(source, xy, seed ^ 0xE35B, scale=2.3)
    species = np.searchsorted((0.41, 0.72), 0.60 * patch + 0.40 * marks[:, 0])
    form = marks[:, 0] > 0.5
    angles = 2 * np.pi * np.mod(marks[:, 1] * 23, 1)
    anchors = np.c_[xy, height - 0.025]
    for kind, name in enumerate(FIELD_MATERIALS):
        supported = (species == kind) & np.isfinite(height)
        for variant in (False, True):
            for detail in (False, True):
                keep = supported & (form == variant) & ((distance < 18) == detail)
                if keep.any():
                    yield (
                        name,
                        *scatter_mesh(
                            field_geometry(kind, variant, detail),
                            anchors[keep],
                            angles[keep],
                            scale[keep],
                        ),
                    )
