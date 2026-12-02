"""Shared coastal tree crowns and anchoring geometry for mangrove species."""

from dataclasses import dataclass
from functools import cache
from itertools import product

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.tube_topology import close_rings
from outshine.vegetation.woodland_leaves import crown_sector_hulls
from outshine.vegetation.woodland_shrubs import shrub_mesh


@dataclass(frozen=True)
class StiltRoots:
    count: int
    base_radius_m: tuple[float, float]
    stem_fraction: tuple[float, float]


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
    leaf_size: tuple[float, float, float] | None = None
    root_reach_m: float | None = None
    peg_height_m: tuple[float, float] = (0.09, 0.185)
    stilt_roots: StiltRoots | None = None
    leaf_first: float = 0.10
    leaf_arrangement: str = "opposite"


BARK = "mangrove stem bark"
FOLIAGE = "mangrove leaves"
GENERIC_FORMS = (
    MangroveForm(2.2, 0.09, 0.24, 1.7, BARK, FOLIAGE, True, 10, root_reach_m=1.25),
    MangroveForm(5.2, 0.16, 0.28, 2.8, BARK, FOLIAGE, True, 11, root_reach_m=2.35),
    MangroveForm(2.0, 0.08, 0.24, 1.6, BARK, FOLIAGE, False, 12, root_reach_m=1.2),
    MangroveForm(4.6, 0.14, 0.26, 2.8, BARK, FOLIAGE, False, 13, root_reach_m=2.0),
)
MATERIALS = {
    BARK: PlantMaterial((0.099, 0.075, 0.057), 0.88, detail="mangrove bark"),
    FOLIAGE: PlantMaterial((0.087, 0.163, 0.054), 0.52, transmission=0.23),
}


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
        leaf_first=form.leaf_first,
        arrangement=form.leaf_arrangement,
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
        leaf_first=form.leaf_first,
        leaf_sky_alignment=0.26,
        arrangement=form.leaf_arrangement,
    )
    length, width, petiole = form.leaf_size or (
        0.135 if red else 0.105, 0.056 if red else 0.043, 0.012
    )
    blade = Blade(
        length=length * (1 if detailed else 1.92),
        width=width * (1 if detailed else 1.82),
        widest=0.46,
        fold=0.26,
        petiole=petiole,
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
    stilts = form.stilt_roots
    count = 9 if stilts is None else stilts.count
    stagger = 0.24 if stilts is None else 2.6 / count
    headings = np.linspace(0, 2 * np.pi, count, endpoint=False) + rng.uniform(
        -stagger, stagger, count
    )
    root_scale = (
        1 + 0.18 * form.seed_index if form.root_reach_m is None else form.root_reach_m / 1.35
    )
    radii = rng.uniform(0.56 if stilts is None else 0.34, 1.35, count) * root_scale
    directions = np.column_stack((np.cos(headings), np.sin(headings)))
    stem_fraction = (0.12, 0.43) if stilts is None else stilts.stem_fraction
    heights = rng.uniform(*stem_fraction, count)
    start = arc_frame(stem.length, stem.bend, 0, heights)[0]
    start = start[:, (0, 2, 1)] * (1, -1, 1)
    thickness = (0.034, 0.064) if stilts is None else stilts.base_radius_m
    return start, directions * radii[:, None], rng.uniform(*thickness, count)


def mangrove_roots(form, placements, sample):
    guide, feet, radii = root_guides(form)
    if not form.prop_roots:
        # Black mangroves produce short aerating pegs from shallow cable roots.
        feet = np.concatenate((feet * 0.67, feet * 0.95, feet * 1.22))
    parents = np.arange(0, len(guide) if form.stilt_roots else 0, 3)
    neighbours = (parents + np.where(parents % 2 == 0, 2, -2)) % len(guide)
    fork_feet = 0.43 * feet[parents] + 0.57 * feet[neighbours]
    # A fork stays inside the primary contacts' extent and joins their reservation.
    primary_count = len(feet)
    feet = np.concatenate((feet, fork_feet))
    meshes = MeshBuffers()
    for x, y, z, yaw, scale in placements:
        rotation = np.array(((np.cos(yaw), np.sin(yaw)), (-np.sin(yaw), np.cos(yaw))))
        tips = feet @ rotation * scale + [x, y]
        height = sample(tips)
        starts = np.column_stack(
            (guide[:, :2] @ rotation * scale + [x, y], z + guide[:, 2] * scale)
        )
        grounded = np.isfinite(height[:primary_count])
        if form.prop_roots:
            grounded &= height[:primary_count] < starts[:, 2] - 0.11
        for index in np.flatnonzero(grounded):
            foot = np.r_[tips[index], height[index] - 0.045]
            if form.prop_roots:
                radius = radii[index] * scale
                mesh = root_mesh(starts[index], foot, (radius, radius * 0.49), 1.70, 6)
            else:
                peg_height = np.interp(index % 5, (0, 4), form.peg_height_m)
                peg = foot + [0.0, 0.0, peg_height]
                mesh = root_mesh(foot, peg, (0.013 * scale, 0.004 * scale), 1, 4)
            meshes.add(form.bark, *mesh)
        for index in np.flatnonzero(grounded[parents] & np.isfinite(height[primary_count:])):
            parent = parents[index]
            start = starts[parent]
            end = np.r_[tips[parent], height[parent] - 0.045]
            # Junction at a parent ring so the taper cuts into the parent tube.
            fraction = (2 + index % 2) / 5
            junction = start + (end - start) * [fraction, fraction, fraction**1.70]
            tip = primary_count + index
            if height[tip] < junction[2] - 0.11:
                foot = np.r_[tips[tip], height[tip] - 0.045]
                radius = radii[parent] * scale
                mesh = root_mesh(junction, foot, (0.58 * radius, 0.23 * radius), 1.35, 6)
                meshes.add(form.bark, *mesh)
    return meshes
