"""Shared crown geometry for the Top End eucalypts."""

from dataclasses import dataclass
from functools import cache

import numpy as np
from scipy.ndimage import map_coordinates

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.woodland_leaves import grouped_blades
from outshine.vegetation.woodland_stem import lean_tree, template_stem

ROUGH_BARK = "eucalypt fibrous bark"
PALE_BARK = "eucalypt pale bark"


def _bake_fibrous_bark(noise, fine, grain, patches):
    y, x = np.indices(fine.shape, dtype=np.float32)
    fibres = noise((34, 2.8))
    warp = 4.2 * noise((26, 11))
    strips = map_coordinates(fibres, [y, x + warp], order=1, mode="grid-wrap")
    fissures = np.clip(-0.62 * strips - 0.31 * noise((13, 6)), 0, 1)
    plates = np.tanh(0.58 * strips + 0.37 * noise((12, 10)))
    tint = 0.97 + 0.18 * plates - 0.38 * fissures + 0.10 * fine
    roughness = 0.93 - 0.068 * plates + 0.034 * fissures
    height = 0.0098 * plates - 0.0086 * fissures + 0.0013 * fine
    macro = 0.5 + 0.18 * noise((23, 7))
    return tint, roughness, height, macro


def _bake_pale_bark(noise, fine, grain, patches):
    pigment = np.tanh(0.58 * noise((18, 22)) + 0.48 * noise(42))
    sheets = np.clip(noise((23, 9)) * 0.65 - 0.70, 0, 1)
    tint = 0.98 + 0.13 * pigment - 0.19 * sheets + 0.037 * fine
    roughness = 0.83 + 0.04 * pigment + 0.043 * sheets
    height = 0.0025 * sheets + 0.00043 * fine
    macro = 0.48 + 0.23 * pigment
    return tint, roughness, height, macro


MATERIALS = {
    ROUGH_BARK: PlantMaterial(
        (0.169, 0.112, 0.077), 0.93,
        detail=ROUGH_BARK,
        detail_scale=(0.97, 7.1, 0.042),
        bake_detail=_bake_fibrous_bark,
    ),
    PALE_BARK: PlantMaterial(
        (0.435, 0.419, 0.377), 0.83,
        detail=PALE_BARK,
        detail_scale=(1.81, 11.6, 0.014),
        bake_detail=_bake_pale_bark,
    ),
}


@dataclass(frozen=True)
class CrownForm:
    height: float
    stem_radius: float
    stem_bend: float
    branches: int
    branch_length: float
    crown_start: float
    leaf_length: float
    leaf_width: float
    bark_split: bool
    foliage: str
    seed: int


@cache
def eucalypt_plan(form):
    length = form.height
    stem = AxisLevel(
        branches=1,
        length=length,
        base_radius=form.stem_radius,
        tip_radius=0.018,
        bend=form.stem_bend,
        bend_variation=0.065,
    )
    limbs = AxisLevel(
        branches=form.branches,
        length=form.branch_length,
        base_radius=0.12,
        tip_radius=0.007,
        radius_parent_ratio=0.78,
        first=form.crown_start,
        last=0.97,
        attachment_jitter=0.48,
        angle=1.02,
        angle_tip=0.79,
        angle_variation=0.44,
        azimuth_variation=0.9,
        bend=0.31,
        bend_variation=0.28,
        tip_scale=0.50,
        length_shape="rounded",
    )
    secondary = AxisLevel(
        branches=13,
        length=1.36,
        base_radius=0.022,
        tip_radius=0.0016,
        radius_parent_ratio=0.52,
        first=0.21,
        last=0.97,
        tip_scale=0.55,
        attachment_jitter=0.47,
        angle=1.13,
        angle_variation=0.40,
        azimuth_variation=0.9,
        bend=0.32,
        bend_variation=0.24,
        upward_bias=0.20,
        length_shape="rounded",
    )
    sprays = AxisLevel(
        branches=8,
        length=0.68,
        base_radius=0.0037,
        tip_radius=0.0005,
        radius_parent_ratio=0.46,
        first=0.23,
        last=0.98,
        tip_scale=0.58,
        attachment_jitter=0.42,
        angle=0.99,
        angle_variation=0.38,
        azimuth_variation=1.21,
        bend=-0.31,
        bend_variation=0.31,
        leaf_internode=0.025,
        leaf_sky_alignment=0.13,
        arrangement="spiral",
    )
    blade = Blade(
        length=form.leaf_length,
        width=form.leaf_width,
        widest=0.43,
        lobes=0,
        base_fill=0.055,
        bend=-0.23,
        fold=0.23,
        twist=0.21,
        petiole=0.015,
    )
    return PlantPlan(form.seed, (stem, limbs, secondary, sprays), (blade,))


def pendulous_frames(rows, seed):
    forward = rows["leaf_frames"][:, :, 1].copy()
    forward[:, 2] -= 0.78
    forward /= np.linalg.norm(forward, axis=1, keepdims=True)
    side = np.cross(forward, (0, 0, 1))
    side /= np.maximum(np.linalg.norm(side, axis=1, keepdims=True), 1e-12)
    normal = np.cross(side, forward)
    roll = np.random.default_rng(seed).uniform(-1.0, 1.0, len(forward))
    c, s = np.cos(roll)[:, None], np.sin(roll)[:, None]
    return np.stack((side * c + normal * s, forward, normal * c - side * s), axis=2)


def eucalypt_foliage(plan, rows, detail, regional):
    blade = plan.blades[0]
    frames = pendulous_frames(rows, plan.seed)
    if detail:
        leaf = blade.mesh(3)
        points = leaf["vertices"].copy()
        station = np.clip(points[:, 1] / blade.length, 0, 1)
        points[:, 0] += 0.22 * blade.length * station**1.65
        vertices = (
            np.einsum("mj,nij->nmi", points, frames) + rows["leaf_origins"][:, None]
        )
        offsets = np.arange(len(frames), dtype=np.int32) * len(points)
        return vertices.reshape(-1, 3), (
            leaf["faces"] + offsets[:, None, None]
        ).reshape(-1, 3)
    return grouped_blades(
        rows,
        (blade,),
        frames,
        np.array([blade.area()]),
        158 if regional else 30,
        parent_levels=2 if regional else 1,
    )


def split_bole(meshes, stem, plan, form):
    vertices, faces = stem["vertices"], stem["faces"]
    if not form.bark_split:
        meshes.add(ROUGH_BARK, vertices, faces)
        return
    x, y, z = vertices[faces].mean(axis=1).T
    boundary = plan.levels[0].length * (0.35 + 0.041 * np.sin(3 * np.arctan2(y, x)))
    rough = z <= boundary
    meshes.add(ROUGH_BARK, vertices, faces[rough])
    meshes.add(PALE_BARK, vertices, faces[~rough])


@cache
def eucalypt_rows(form):
    plan = eucalypt_plan(form)
    return plan.tables(sum(plan.axis_counts), sum(plan.leaf_counts))


@cache
def eucalypt_geometry(form, detail, *, regional=False):
    plan = eucalypt_plan(form)
    rows = eucalypt_rows(form)
    meshes = MeshBuffers()
    if regional:
        axis = plan.axis(())
        part = axis_mesh(axis.length, axis.bend, *plan.radii(()), 5, 5)
        vertices = part["vertices"] @ axis.frame.T + axis.origin
        stem = {
            "vertices": lean_tree(plan, vertices, oak=False),
            "faces": part["faces"],
        }
    else:
        stem = template_stem(plan, oak=False)
    split_bole(meshes, stem, plan, form)
    limb_bark = PALE_BARK if form.bark_split else ROUGH_BARK
    depths = (rows["axis_paths"] >= 0).sum(axis=1)
    for index in np.flatnonzero((depths > 0) & (depths <= (3 if detail else 1))):
        level = depths[index]
        part = axis_mesh(
            rows["axis_lengths"][index],
            rows["axis_bends"][index],
            *rows["axis_radii"][index],
            2 if regional else 7 if level == 1 else 3,
            4 if regional else 8 if level == 1 else 5,
        )
        vertices = (
            part["vertices"] @ rows["axis_frames"][index].T
            + rows["axis_origins"][index]
        )
        meshes.add(limb_bark, lean_tree(plan, vertices, oak=False), part["faces"])
    vertices, faces = eucalypt_foliage(plan, rows, detail, regional)
    meshes.add(form.foliage, lean_tree(plan, vertices, oak=False), faces)
    return {name: tuple(map(np.asarray, mesh)) for name, mesh in meshes.items()}
