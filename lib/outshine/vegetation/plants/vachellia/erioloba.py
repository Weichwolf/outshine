"""Weathered standing stems of Vachellia erioloba."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, PlantPlan
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.woodland_stem import (
    lean_tree,
    scaffold_mesh,
    template_stem,
)

from ._bark import bake_bark

CAMELTHORN_TAXON = "outshine:taxon:wcvp:2609114"

FORMS = 12
BARK = "dead camelthorn bark"
HEARTWOOD = "weathered camelthorn wood"

MATERIALS = {
    BARK: PlantMaterial(
        (0.053, 0.045, 0.038), 0.94,
        detail=BARK, detail_scale=(1.64, 9.7, 0.021), bake_detail=bake_bark,
    ),
    HEARTWOOD: PlantMaterial((0.203, 0.172, 0.140), 0.93, detail=BARK),
}


@cache
def dead_plan(form):
    rng = np.random.default_rng(61897 + 781 * form)
    stump = form < 2
    height = rng.uniform(1.65, 2.65) if stump else rng.uniform(2.8, 5.9)
    base = rng.uniform(0.17, 0.36)
    stem = AxisLevel(
        1,
        height,
        base,
        base * rng.uniform(0.13, 0.43),
        bend=rng.uniform(0.14, 0.47),
        bend_variation=0.12,
    )
    scaffolds = AxisLevel(
        int(rng.integers(2, 4 if stump else 7)),
        height * rng.uniform(0.36, 0.50) if stump else height * rng.uniform(0.50, 0.97),
        base * 0.67,
        base * (0.19 if stump else 0.09),
        tip_scale=rng.uniform(0.49, 0.86),
        first=rng.uniform(0.29, 0.59),
        last=rng.uniform(0.78, 0.91),
        attachment_jitter=0.45,
        azimuth_variation=0.73,
        angle=rng.uniform(1.14, 1.48),
        angle_tip=rng.uniform(0.73, 1.03),
        angle_variation=0.39,
        bend=rng.uniform(-0.12, 0.23),
        bend_variation=0.36,
        radius_parent_ratio=rng.uniform(0.69, 0.91),
    )
    forks = AxisLevel(
        3,
        height * rng.uniform(0.17, 0.34),
        base * 0.21,
        base * 0.018,
        tip_scale=0.41,
        first=0.30,
        last=0.92,
        attachment_jitter=0.43,
        azimuth_variation=0.87,
        angle=0.76,
        angle_variation=0.43,
        bend=0.23,
        bend_variation=0.36,
        upward_bias=0.18,
        radius_parent_ratio=0.57,
    )
    return PlantPlan(0xCA617 + 463 * form, (stem, scaffolds, forks), ())


def broken_tip(vertices, sides, radius, rng):
    vertices = vertices.copy()
    rings = vertices[:-2].reshape(-1, sides, 3)
    tangent = vertices[-1] - rings[-2].mean(axis=0)
    tangent /= np.linalg.norm(tangent)
    angle = np.arange(sides) * 2 * np.pi / sides
    split = np.maximum(np.cos(angle + rng.uniform(0, 2 * np.pi)), 0) ** 3
    fracture = radius * (2.5 * split + rng.uniform(0.0, 0.88, sides))
    rings[-1] += fracture[:, None] * tangent
    vertices[-1] += 0.55 * fracture.mean() * tangent
    return vertices


def limb_deflection(axis, fraction):
    phase = axis.phase
    lateral = 0.052 * (np.sin(phase + 7.2 * fraction) - np.sin(phase))
    rise = 0.027 * (np.sin(phase - 5.1 * fraction) - np.sin(phase))
    offset = np.stack((lateral, np.zeros_like(fraction), rise), axis=-1)
    return offset * np.asarray(fraction)[..., None] * axis.length


@cache
def dead_limbs(form, detailed):
    plan = dead_plan(form)
    bark, caps = [], []
    rng = np.random.default_rng(plan.seed ^ 0xC255)
    for path in plan.paths():
        if not path:
            continue
        primary = len(path) == 1
        if not primary and rng.uniform() < (0.76 if form < 2 else 0.46):
            continue
        axis = plan.axis(path)
        base, tip = plan.radii(path)
        rings, sides = ((9, 10) if detailed else (6, 7)) if primary else (4, 5)
        make = scaffold_mesh if primary else axis_mesh
        mesh = make(axis.length, axis.bend, base, tip, rings, sides)
        vertices = mesh["vertices"]
        exposed = not primary and rng.uniform() < 0.42
        if primary or exposed:
            vertices = broken_tip(
                vertices,
                sides,
                tip,
                np.random.default_rng(plan.seed ^ (7949 * axis.id)),
            )
        origin = axis.origin
        if not primary:
            parent = plan.axis(path[:-1])
            origin = origin + parent.frame @ limb_deflection(
                parent, axis.parent_parameter
            )
        stations = np.r_[np.repeat(np.linspace(0, 1, rings + 1), sides), 0, 1]
        vertices = vertices + limb_deflection(axis, stations)
        vertices = lean_tree(plan, vertices @ axis.frame.T + origin, oak=True)
        faces = mesh["faces"]
        bark.append((vertices, faces[:-sides] if exposed else faces))
        if exposed:
            caps.append((vertices, faces[-sides:]))
    return tuple(bark), tuple(caps)


def add_limbs(meshes, parts):
    for material, surfaces in zip((BARK, HEARTWOOD), parts, strict=True):
        for vertices, faces in surfaces:
            meshes.add(material, vertices, faces)


@cache
def dead_geometry(form):
    plan = dead_plan(form)
    stem = template_stem(plan, oak=True)
    tips = np.random.default_rng(plan.seed)
    vertices = broken_tip(stem["vertices"], 12, plan.radii(())[1], tips)
    meshes = MeshBuffers()
    meshes.add(BARK, vertices, stem["faces"][:-12])
    meshes.add(HEARTWOOD, vertices, stem["faces"][-12:])
    add_limbs(meshes, dead_limbs(form, False))
    return meshes
