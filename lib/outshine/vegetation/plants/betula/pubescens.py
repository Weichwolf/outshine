"""Polycormic mountain birch of the Betula pubescens complex."""

from functools import cache

import numpy as np
from scipy.spatial.transform import Rotation

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.woodland_leaves import crown_sector_hulls
from outshine.vegetation.woodland_shrubs import shrub_mesh

TAXON_ID = "outshine:taxon:wcvp:21636"
MOUNTAIN_TAXON_ID = "outshine:taxon:wcvp:21659"

BIRCH_PROFILE = "mountain birch"


BIRCH_BARK = "mountain birch bark"


BIRCH_LEAVES = "mountain birch leaves"


BIRCH_HEIGHT = (3.45, 4.35, 5.05, 5.85)


LEADERS = (3, 4, 5, 4)


def _bake_bark(noise, fine, grain, patches):
    lenticels = np.clip((noise((2.2, 18)) - 1.12) * 1.45, 0, 1)
    scars = np.clip((noise((12, 23)) - 0.53) * 1.18, 0, 1)
    blotches = np.clip((noise((47, 63)) - 0.2) * 0.89, 0, 1)
    tint = 0.96 + 0.087 * grain - 0.42 * lenticels - 0.51 * scars - 0.41 * blotches
    roughness = 0.82 + 0.085 * scars + 0.045 * fine
    height = 0.0012 * grain - 0.0018 * lenticels - 0.0046 * scars
    macro = 0.5 + 0.17 * noise(12)
    return tint, roughness, height, macro


MATERIALS = {
    BIRCH_BARK: PlantMaterial(
        (0.435, 0.407, 0.352), 0.93,
        detail=BIRCH_BARK,
        detail_scale=(1.67, 13.3, 0.014),
        bake_detail=_bake_bark,
    ),
    BIRCH_LEAVES: PlantMaterial((0.1, 0.221, 0.047), 0.58, transmission=0.29),
}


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
    meshes = MeshBuffers()
    for plan, origin, rotation in birch_leaders(form, detailed):
        parts, _ = shrub_mesh(plan, BIRCH_BARK, BIRCH_LEAVES, 3 if detailed else 2)
        for name, (vertices, faces) in parts.items():
            meshes.add(name, rotation.apply(vertices + origin), faces)
    return {name: tuple(map(np.asarray, mesh)) for name, mesh in meshes.items()}


@cache
def birch_crown(form):
    meshes = MeshBuffers()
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
