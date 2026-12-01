"""Shared coastal tree crowns and anchoring geometry for mangrove species."""

from dataclasses import dataclass
from functools import cache
from itertools import product

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.tube_topology import close_rings
from outshine.vegetation.woodland_leaves import crown_sector_hulls
from outshine.vegetation.woodland_shrubs import shrub_mesh


@dataclass(frozen=True)
class MangroveForm:
    height: float
    radius: float
    bend: float
    branch_length: float
    bark: str
    foliage: str
    prop_roots: bool
    seed_index: int


def mangrove_plan(form, detailed):
    red = form.prop_roots
    stem = AxisLevel(
        branches=1,
        length=form.height,
        base_radius=form.radius,
        tip_radius=0.014,
        bend=form.bend,
    )
    limbs = AxisLevel(
        branches=11,
        length=form.branch_length,
        base_radius=0.051,
        tip_radius=0.005,
        radius_parent_ratio=0.67,
        first=0.32 if red else 0.24,
        last=0.92,
        tip_scale=0.45,
        angle=1.38,
        angle_tip=0.77,
        angle_variation=0.32,
        azimuth_variation=0.48,
        bend=0.44,
        upward_bias=0.20,
        leaf_internode=0.091 if detailed else 0.124,
        arrangement="opposite",
        length_shape="rounded",
    )
    shoots = AxisLevel(
        branches=14 if detailed else 8,
        length=0.78,
        base_radius=0.0052,
        tip_radius=0.0010,
        radius_parent_ratio=0.48,
        first=0.10,
        last=0.97,
        angle=1.08,
        angle_variation=0.51,
        azimuth_variation=0.52,
        bend=0.18,
        length_shape="rounded",
        leaf_internode=0.037 if detailed else 0.063,
        leaf_sky_alignment=0.26,
        arrangement="opposite",
    )
    blade = Blade(
        length=(0.135 if red else 0.105) * (1 if detailed else 1.92),
        width=(0.056 if red else 0.043) * (1 if detailed else 1.82),
        widest=0.46,
        fold=0.26,
        petiole=0.012,
        lobes=0,
    )
    return PlantPlan(9939 + 101 * form.seed_index, (stem, limbs, shoots), (blade,))


@cache
def mangrove_geometry(form, detailed):
    plan = mangrove_plan(form, detailed)
    return shrub_mesh(plan, form.bark, form.foliage, 3 if detailed else 2)


@cache
def mangrove_crown(form):
    geometry, _ = mangrove_geometry(form, False)
    leaves = geometry[form.foliage][0]
    centre = np.mean(leaves, axis=0)
    angular = np.mod(np.arctan2(*((leaves - centre)[:, :2].T)), 2 * np.pi)
    sectors = (angular * (7 / (2 * np.pi))).astype(int)
    directions = np.asarray(tuple(product((-1, 0, 1), repeat=3)))
    meshes = MeshBuffers()
    for part in crown_sector_hulls(leaves, sectors, directions):
        meshes.add(form.foliage, *part)
    stem = mangrove_plan(form, False).levels[0]
    mesh = axis_mesh(stem.length, stem.bend, stem.base_radius, stem.tip_radius, 4, 5)
    upright = mesh["vertices"][:, (0, 2, 1)] * (1, -1, 1)
    meshes.add(form.bark, upright, mesh["faces"])
    return meshes


def root_mesh(start, end, radii, exponent, sides):
    t = np.linspace(0, 1, 6)
    difference = end - start
    centre = start + np.column_stack(
        (t * difference[0], t * difference[1], t**exponent * difference[2])
    )
    along = np.gradient(centre, axis=0)
    tangent = along / np.linalg.norm(along, axis=1, keepdims=True)
    lateral = np.array([difference[1], -difference[0], 0.0])
    if not lateral.any():
        lateral[0] = 1
    lateral /= np.linalg.norm(lateral)
    normal = np.cross(lateral, tangent)
    angle = np.linspace(0, 2 * np.pi, sides, endpoint=False)
    radial = (
        np.cos(angle)[None, :, None] * lateral
        + np.sin(angle)[None, :, None] * normal[:, None]
    )
    surface = centre[:, None] + np.interp(t, (0, 1), radii)[:, None, None] * radial
    mesh = close_rings(surface, radial, centre, tangent)
    return mesh["vertices"], mesh["faces"]


@cache
def root_guides(form):
    rng = np.random.default_rng(96431 + 371 * form.seed_index)
    stem = mangrove_plan(form, True).levels[0]
    headings = np.linspace(0, 2 * np.pi, 9, endpoint=False) + rng.uniform(
        -0.24, 0.24, 9
    )
    radii = rng.uniform(0.56, 1.35, 9) * (1 + 0.18 * form.seed_index)
    directions = np.column_stack((np.cos(headings), np.sin(headings)))
    start = arc_frame(stem.length, stem.bend, 0, rng.uniform(0.12, 0.43, 9))[0]
    start = start[:, (0, 2, 1)] * (1, -1, 1)
    return start, directions * radii[:, None], rng.uniform(0.034, 0.064, 9)


def mangrove_roots(form, placements, sample):
    guide, feet, radii = root_guides(form)
    if not form.prop_roots:
        # Black mangroves produce short aerating pegs from shallow cable roots.
        feet = np.concatenate((feet * 0.67, feet * 0.95, feet * 1.22))
    meshes = MeshBuffers()
    for x, y, z, yaw, scale in placements:
        rotation = np.array(((np.cos(yaw), np.sin(yaw)), (-np.sin(yaw), np.cos(yaw))))
        tips = feet @ rotation * scale + [x, y]
        height = sample(tips)
        starts = np.column_stack(
            (guide[:, :2] @ rotation * scale + [x, y], z + guide[:, 2] * scale)
        )
        for index in np.flatnonzero(np.isfinite(height)):
            foot = np.r_[tips[index], height[index] - 0.045]
            if not form.prop_roots:
                peg = foot + [0.0, 0.0, 0.09 + 0.095 * (index % 5) / 4]
                mesh = root_mesh(foot, peg, (0.013 * scale, 0.004 * scale), 1, 4)
            elif height[index] < starts[index, 2] - 0.11:
                radius = radii[index] * scale
                mesh = root_mesh(starts[index], foot, (radius, radius * 0.49), 1.70, 6)
            else:
                continue
            meshes.add(form.bark, *mesh)
    return meshes
