"""Place authored broadleaf recipes in source woodland on a camera-independent tile grid."""

import json
import math
from collections import Counter
from dataclasses import replace
from functools import lru_cache, partial
from importlib.resources import files

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import (
    MeshBuffers,
    combine_meshes,
    index_triangles,
    ordered_rows,
)
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.terrain.lattice import terrain_grid, terrain_height
from outshine.vegetation import PlantPlan
from outshine.vegetation import floodplain_forest as floodplain
from outshine.vegetation.axis_surface import axis_mesh_batch
from outshine.vegetation.bole_epiphytes import bole_rosettes
from outshine.vegetation.borneo_trees import (
    BORNEO_HEIGHTS,
    BORNEO_TREE,
    borneo_forms,
    borneo_plan,
)
from outshine.vegetation.bryophytes import BARK_MOSS, bole_moss
from outshine.vegetation.deciduous_season import DECIDUOUS_WOODLAND_FORMS
from outshine.vegetation.forest_inventory import (
    CONIFER_RECIPES,
    FUJI_CONIFERS,
    SCANFI_RECIPES,
    inventoried_forms,
)
from outshine.vegetation.guinean_forest import (
    EPIPHYTIC_FERN_REACH_M,
    GUINEAN_TREE,
    distance_to_view_path,
    guinean_forms,
    guinean_plan,
)
from outshine.vegetation.guinean_forest import (
    HEIGHTS_M as GUINEAN_HEIGHTS_M,
)
from outshine.vegetation.montane_trees import conifer_sites
from outshine.vegetation.needle_sprays import tiered_conifer_crown
from outshine.vegetation.park_avenue import avenue_sites
from outshine.vegetation.plan_arrays import detail_budget
from outshine.vegetation.plant_plan import blade_areas
from outshine.vegetation.plants.asplenium import africanum
from outshine.vegetation.plants.juniperus.virginiana import (
    REDCEDAR,
    REDCEDAR_SPRAY_WIDTH_M,
    redcedar_plan,
    redcedar_sprays,
)
from outshine.vegetation.plants.nothofagus import nitida
from outshine.vegetation.plants.picea import abies, mariana, rubens
from outshine.vegetation.plants.pinus import sylvestris
from outshine.vegetation.plants.polylepis import reticulata
from outshine.vegetation.plants.populus import tremuloides
from outshine.vegetation.template_cache import cached_template
from outshine.vegetation.trunk_climbers import climbing_bole
from outshine.vegetation.woodland_fork import joined_wood
from outshine.vegetation.woodland_leaves import (
    chestnut_blades,
    chestnut_leaf,
    grouped_blades,
    leaf_area_centre,
    leaf_group_ranges,
)
from outshine.vegetation.woodland_placement import habitat
from outshine.vegetation.woodland_roots import (
    MIN_STEM_RADIUS_M,
    ROOTED_STEM_REACH_M,
    lateral_roots,
)
from outshine.vegetation.woodland_sites import woodland_sites
from outshine.vegetation.woodland_stem import (
    lean_tree,
    rooted_stem,
    scaffold_mesh,
    template_stem,
)

COARSE_LEAF_STEP = 16
DISTANT_LEAF_STEP = 32
REGIONAL_LEAF_STEP = 1024
REGIONAL_CLUSTER_FOLD = 1.3
WOODLAND_BROADLEAF_FORMS = frozenset(("oak", "beech"))
CLIMBER_FADE_M = 8.0
COMPOUND_LEAVES = {"chestnut": chestnut_leaf, reticulata.SPECIES: reticulata.pinnate_leaf}
NEEDLE_SPRAYS = {
    abies.SPECIES: abies.foliage_mesh,
    REDCEDAR: redcedar_sprays,
    mariana.SPECIES: mariana.foliage_mesh,
    rubens.SPECIES: rubens.foliage_mesh,
    sylvestris.SPECIES: sylvestris.foliage_mesh,
    **{name: recipe.foliage_mesh for name, recipe in CONIFER_RECIPES.items()},
}
CONIFERS = tuple(NEEDLE_SPRAYS)
PROBE_SPRAYS = {abies.FOLIAGE: abies.probe_spray_faces}


def foliage_step(width_px, *, compound):
    # The smallest horse-chestnut leaflets are about half the central leaflet width.
    detail_width_px = width_px * (0.5 if compound else 1.0)
    if detail_width_px >= 1:
        return 1
    if width_px >= 0.5:
        return 4
    if width_px >= 0.30:
        return COARSE_LEAF_STEP
    return DISTANT_LEAF_STEP


def broadleaf_foliage_step(plan, scale, distance, eye_above_root, focal, rotation):
    """Select a leaf grouping from slant range and a stable per-tree rank."""
    crown_centre = 0.69 * plan.levels[0].length * scale
    slant_range = np.hypot(distance, crown_centre - eye_above_root)
    pixels = plan.blades[0].width * scale * focal / np.maximum(slant_range, 1.0)
    rank = np.remainder(64 * rotation, 1.0)
    return np.select(
        (pixels >= 1, pixels >= 0.5, pixels >= 0.30,
         pixels >= 0.10 + 0.055 * rank, pixels >= 0.055 + 0.035 * rank),
        (1, 4, COARSE_LEAF_STEP, DISTANT_LEAF_STEP, 128),
        default=REGIONAL_LEAF_STEP,
    )


@lru_cache(maxsize=4)
def stand_plan(species, form):
    """Share the four ordinary woodland forms across near and regional detail."""
    if species == BORNEO_TREE:
        return borneo_plan(form)
    if species == GUINEAN_TREE:
        return guinean_plan(form)
    if species == floodplain.SPECIES:
        return floodplain.plan(form)
    if species == nitida.SPECIES:
        return nitida.plan(form)
    if species == reticulata.SPECIES:
        return reticulata.plan(form)
    if species == tremuloides.SPECIES:
        return tremuloides.plan(form)
    data = files("outshine.vegetation").joinpath("data", f"stand-{species}.json")
    base = PlantPlan.from_recipe(json.loads(data.read_text()))
    stem, limbs, twigs = base.levels
    if species == "oak":
        heights, radii, bends = (8.9, 10.8), (0.255, 0.15), (0.32, 0.26)
        first, inclination, reach = (0.15, 0.35), (0.48, 0.85), (3.25, 2.85)
        branching, twig_counts, radius_ratio = (7, 9), (14, 11), (0.85, 0.66)
    else:
        heights, radii, bends = (10.3, 12.4), (0.15, 0.19), (0.25, 0.15)
        first, inclination, reach = (0.22, 0.42), (0.40, 0.69), (3.0, 2.65)
        branching, twig_counts, radius_ratio = (8, 9), (12, 11), (0.86, 0.68)
    stem = replace(
        stem,
        length=heights[form],
        base_radius=radii[form],
        bend=bends[form],
        bend_variation=0.07,
    )
    limbs = replace(
        limbs,
        branches=branching[form],
        length=1.19 * reach[form],
        base_radius=0.22 if species == "oak" else 0.16,
        radius_parent_ratio=radius_ratio[form],
        first=first[form],
        attachment_jitter=0.49,
        angle=inclination[form],
        angle_tip=0.96 if species == "oak" else 0.84,
        angle_variation=0.29,
        azimuth_variation=0.92,
        bend=0.29,
        bend_variation=0.35,
        tip_scale=0.58,
        length_shape="taper" if form == 0 else "rounded",
    )
    twigs = replace(
        twigs,
        branches=twig_counts[form],
        length=twigs.length * (1.23 if species == "oak" else 1.14),
        radius_parent_ratio=0.36,
        attachment_jitter=0.40,
        angle_variation=0.38,
        azimuth_variation=1.15,
        bend_variation=0.23,
        upward_bias=0.16,
        leaf_internode=0.018,
    )
    shoots = replace(
        twigs,
        branches=11 if species == "oak" else 13,
        length=0.53 if species == "oak" else 0.50,
        first=0.26,
        last=0.98,
        base_radius=0.0022,
        tip_radius=0.00045,
        radius_parent_ratio=0.63,
        tip_scale=0.62,
        angle=1.28,
        angle_tip=0.95,
        attachment_jitter=0.42,
        angle_variation=0.36,
        upward_bias=0.20,
        azimuth_variation=1.38,
        leaf_internode=0.023 if species == "oak" else 0.018,
        leaf_sky_alignment=0.49,
    )
    if form == 0:
        limbs = replace(
            limbs,
            first=0.23 if species == "oak" else 0.20,
            last=0.99,
            angle=0.64 if species == "oak" else 0.55,
            angle_tip=0.94 if species == "oak" else 0.87,
            angle_variation=0.22,
        )
        twigs = replace(
            twigs,
            branches=twigs.branches - 3,
            first=0.16,
            last=0.96,
            tip_scale=0.55,
            angle=1.08,
            leaf_internode=0.016,
            upward_bias=0.14,
        )
        shoots = replace(
            shoots,
            branches=shoots.branches + 3,
            first=0.13,
            angle=1.34,
            angle_variation=0.47,
            length=shoots.length * 1.18,
            leaf_internode=shoots.leaf_internode * 1.07,
            length_shape="rounded",
            upward_bias=0.06,
        )
    return PlantPlan(base.seed + 19 * form, (stem, limbs, twigs, shoots), base.blades)


def avenue_plan(form):
    broadleaf = stand_plan("oak", form)
    stem, limbs, twigs, shoots = broadleaf.levels
    stem = replace(
        stem,
        length=(8.6, 10.1)[form],
        base_radius=(0.35, 0.25)[form],
        bend=(0.23, 0.14)[form],
    )
    limbs = replace(
        limbs,
        length=(5.6, 4.5)[form],
        base_radius=(0.32, 0.23)[form],
        radius_parent_ratio=(0.94, 0.77)[form],
        first=(0.205, 0.35)[form],
        last=0.87,
        angle=(0.78, 0.98)[form],
        angle_tip=(0.99, 0.57)[form],
        upward_bias=0.18,
    )
    twigs = replace(twigs, leaf_internode=0.22, arrangement="opposite")
    shoots = replace(shoots, leaf_internode=0.17, arrangement="decussate")
    return PlantPlan(
        broadleaf.seed + 821, (stem, limbs, twigs, shoots), chestnut_blades()
    )


def represented_leaves(rows, areas, step):
    order = np.arange(len(rows["leaf_axis_ids"]))
    if step == 1 or not len(order):
        return order, np.ones(len(order)), rows["leaf_origins"]
    order, first, stop = leaf_group_ranges(rows, step)
    # A fixed midpoint at even strides repeatedly selects the same side of a shoot.
    selected = order[first + np.random.default_rng(0).integers(stop - first)]
    variants = rows["leaf_variants"]
    prefix = np.r_[0, np.cumsum(areas[variants[order]])]
    size = np.sqrt((prefix[stop] - prefix[first]) / areas[variants[selected]])
    return selected, size, rows["leaf_origins"][selected]


def crown_leaf_frames(rows, seed, *, oak):
    """Roll blades about their midribs, with flatter shade leaves lower in the crown."""
    frames = rows["leaf_frames"].copy()
    height = rows["leaf_origins"][:, 2]
    if not len(height):
        return frames
    crown_height = (height - height.min()) / max(np.ptp(height), 1e-6)
    roll_std = np.deg2rad(33 if oak else 19) * (0.65 + 0.70 * crown_height)
    roll = np.random.default_rng(seed).standard_normal(len(frames)) * roll_std
    roll = np.clip(roll, -1.25, 1.25)
    cosine, sine = np.cos(roll)[:, None], np.sin(roll)[:, None]
    side, normal = frames[:, :, 0].copy(), frames[:, :, 2].copy()
    frames[:, :, 0] = cosine * side - sine * normal
    frames[:, :, 2] = sine * side + cosine * normal
    return frames


@lru_cache(maxsize=4)
def _stand_frames(plan, oak):
    """Reuse the seeded leaf roll across detail levels of the four stand forms."""
    rows = plan.tables(sum(plan.axis_counts), sum(plan.leaf_counts))
    frames = crown_leaf_frames(rows, plan.seed, oak=oak)
    frames.flags.writeable = False
    return frames


def curved_branch_segments(length, bend, tip_radius, minimum, step, *, tip_bend=None):
    # Keep the chord close to the growth axis where smaller branches attach.
    tolerance = max(0.4 * tip_radius, 0.0005 if step <= 4 else 0.002)
    curvature = max(abs(bend), abs(bend if tip_bend is None else tip_bend)) / length
    return max(minimum, math.ceil(length * math.sqrt(curvature / (8 * tolerance))))


def scaffold_radius(plan, species):
    """Horizontal space for the trunk and primary branches before instance scaling."""
    radius = 0.0
    samples = np.linspace(0, 1, 10)
    for path in ((), *plan.children(())):
        axis = plan.axis(path)
        points, *_ = axis.sample(samples)
        centres = lean_tree(
            plan, points @ axis.frame.T + axis.origin, oak=species == "oak"
        )
        radius = max(
            radius, np.linalg.norm(centres[:, :2], axis=1).max() + plan.radii(path)[0]
        )
    return radius


def scaffold_parts(plan, step, species):
    segments, sides = (9, 10) if step <= 4 else (5, 8)
    if step >= 128 or (species in CONIFERS and step >= COARSE_LEAF_STEP):
        segments, sides = 3, 5
    if len(plan.levels) < 2:
        return
    axes = plan._order_axes(1)
    groups = {}
    for i, axis in enumerate(axes):
        radii = plan.radii(axis.path)
        samples = 6 if step == COARSE_LEAF_STEP and axis.tip_bend is not None else segments
        if species in CONIFER_RECIPES and step <= COARSE_LEAF_STEP:
            samples = curved_branch_segments(
                axis.length, axis.bend, radii[1], samples, step, tip_bend=axis.tip_bend,
            )
        groups.setdefault(samples, []).append((i, axis.length, axis.bend, *radii))

    # Reuse each ring topology but return limbs in their original path order.
    parts = [None] * len(axes)
    for samples, group in groups.items():
        rows = [row[0] for row in group]
        length, bend, base, tip = np.array(group).T[1:, :, None]
        terminal = None
        if axes[0].tip_bend is not None:
            terminal = np.array([axes[i].tip_bend for i in rows])[:, None]
        part = scaffold_mesh(length, bend, base, tip, samples, sides, tip_bend=terminal)
        frames = np.stack([axes[i].frame.T for i in rows])
        origins = np.stack([axes[i].origin for i in rows])
        vertices = part["vertices"] @ frames + origins[:, None, :]
        vertices = lean_tree(plan, vertices, oak=species == "oak")
        for i, points in zip(rows, vertices, strict=True):
            parts[i] = points, part["faces"]
    yield from parts


def _twig_batch(plan, axes, dimensions, rings, sides, oak):
    part = axis_mesh_batch(dimensions, rings, sides)
    frames = np.stack([axis.frame.T for axis in axes])
    origins = np.stack([axis.origin for axis in axes])
    vertices = part["vertices"] @ frames + origins[:, None, :]
    offsets = np.arange(len(axes)) * vertices.shape[1]
    faces = part["faces"] + offsets[:, None, None]
    return lean_tree(plan, vertices.reshape(-1, 3), oak=oak), faces.reshape(-1, 3)


def twig_parts(plan, step, species):
    """Expand only the branch orders represented at this scale."""
    keep_forks = step == COARSE_LEAF_STEP and species in CONIFER_RECIPES
    if step >= COARSE_LEAF_STEP and not keep_forks:
        return
    stop = len(plan.levels) if step <= 1 else min(3, len(plan.levels))
    for depth in range(2, stop):
        axes, dimensions = [], []
        topology = None
        # Fork filtering can omit whole branches. Otherwise all paths are needed.
        paths = plan.paths(order=depth) if keep_forks else (axis.path for axis in plan._order_axes(depth))
        for path in paths:
            radii = plan.radii(path)
            if keep_forks and radii[0] < 0.004:
                continue
            axis = plan.axis(path)
            if keep_forks and axis.length < 0.33:
                continue
            if depth > 2:
                rings, sides = 3, 4
            elif step > 1:
                rings, sides = 3, 3
            else:
                rings, sides = 4, 6
            if species in CONIFER_RECIPES and depth == 2:
                rings = curved_branch_segments(axis.length, axis.bend, radii[1], rings, step)
            if axes and (topology != (rings, sides) or len(axes) == 128):
                yield _twig_batch(plan, axes, dimensions, *topology, species == "oak")
                axes, dimensions = [], []
            topology = rings, sides
            axes.append(axis)
            dimensions.append((axis.length, axis.bend, *radii))
        if axes:
            yield _twig_batch(plan, axes, dimensions, *topology, species == "oak")


def _trunk(plan, step, species):
    part = template_stem(
        plan,
        oak=species == "oak",
        buttresses=(
            species == BORNEO_TREE and plan.levels[0].length >= BORNEO_HEIGHTS[2]
            or species == GUINEAN_TREE and plan.levels[0].length >= GUINEAN_HEIGHTS_M[2]
        ),
    )
    return [(part["vertices"], part["faces"]), *scaffold_parts(plan, step, species)]


@cached_template
def geometry(plant, step, *, has_stem, species, leaf_area_ratio=1.0, season=0):
    conifer = species in CONIFERS
    plan = plant.wood if conifer else plant
    detail_budget(sum(plan.axis_counts))
    meshes = MeshBuffers()
    bark = f"{species} bark"
    oak = species == "oak"
    wood = _trunk(plan, step, species) if has_stem else []
    if conifer and not has_stem:
        wood.extend(scaffold_parts(plan, step, species))
    wood.extend(twig_parts(plan, step, species))
    if wood:
        meshes[bark] = combine_meshes(wood)
        del wood
    if conifer:
        if species == sylvestris.SPECIES:
            meshes.surface_blends[bark] = sylvestris.bark_transition(
                meshes[bark][0], plan.levels[0].length,
            )
        if step >= DISTANT_LEAF_STEP and (recipe := SCANFI_RECIPES.get(species)) is not None:
            meshes[recipe.CROWN] = tiered_conifer_crown(recipe, plant)
        else:
            vertices, faces = NEEDLE_SPRAYS[species](plant, step)
            meshes[f"{species} foliage"] = lean_tree(plan, vertices, oak=False), np.asarray(faces, dtype=int)
        return meshes
    compound = COMPOUND_LEAVES.get(species)
    is_polylepis = species == reticulata.SPECIES
    foliage = {
        reticulata.SPECIES: reticulata.FOLIAGE,
        nitida.SPECIES: nitida.FOLIAGE,
        tremuloides.SPECIES: tremuloides.SEASON_FOLIAGE[season],
    }.get(species, "foliage")
    if species == tremuloides.SPECIES:
        if foliage is None:
            return meshes
        leaf_area_ratio *= tremuloides.LEAF_AREA[season]
    if leaf_area_ratio == 0:
        return meshes
    rows = plan.tables(sum(plan.axis_counts), sum(plan.leaf_counts))
    variants = rows["leaf_variants"]
    centres = None
    if compound is not None:
        full_leaves = [
            compound(blade, variant, 2 if is_polylepis else 3)
            for variant, blade in enumerate(plan.blades)
        ]
        properties = [leaf_area_centre(**part) for part in full_leaves]
        areas, centres = map(np.asarray, zip(*properties))
    else:
        areas = np.asarray(blade_areas(plan.blades))
    ordinary = species in WOODLAND_BROADLEAF_FORMS
    frames = _stand_frames(plan, oak) if ordinary else crown_leaf_frames(rows, plan.seed, oak=oak)
    if step >= COARSE_LEAF_STEP:
        regional = ordinary and step == REGIONAL_LEAF_STEP
        blades = (
            tuple(replace(blade, fold=REGIONAL_CLUSTER_FOLD) for blade in plan.blades)
            if regional else plan.blades
        )
        vertices, faces = grouped_blades(
            rows,
            blades,
            frames,
            areas * leaf_area_ratio,
            step,
            parent_levels=(
                int(step >= DISTANT_LEAF_STEP) + int(step >= 128) + int(step >= 512 and not regional)
            ),
            centres=centres,
            split_normals=ordinary and step == 128,
        )
        meshes[foliage] = lean_tree(plan, vertices, oak=oak), faces.astype(int, copy=False)
        return meshes

    selected, size, origins = represented_leaves(rows, areas, step)
    frames = frames[selected]
    leaves = []
    for variant, blade in enumerate(plan.blades):
        where = variants[selected] == variant
        if not where.any():
            continue
        if is_polylepis and step > 1:
            part = replace(blade, petiole=0).mesh(2)
        elif compound is not None:
            part = (
                full_leaves[variant]
                if step == 1
                else compound(replace(blade, petiole=0), variant, 2)
            )
        else:
            part = blade.mesh(4 if step == 1 else 2)
        local = part["vertices"]
        placement = origins[where]
        leaf_scale = size[where] * np.sqrt(leaf_area_ratio)
        if step > 1:
            coarse_area, coarse_centre = leaf_area_centre(local, part["faces"])
            leaf_scale = leaf_scale * np.sqrt(areas[variant] / coarse_area)
            if compound is not None:
                local = local - coarse_centre
                placement = placement + frames[where] @ centres[variant]
        verts = (
            np.einsum("mj,nij->nmi", local, frames[where]) * leaf_scale[:, None, None]
            + placement[:, None, :]
        )
        faces = (
            part["faces"]
            + (len(part["vertices"]) * np.arange(len(verts)))[:, None, None]
        )
        leaves.append((lean_tree(plan, verts.reshape(-1, 3), oak=oak), faces.reshape(-1, 3)))
    if leaves:
        meshes[foliage] = combine_meshes(leaves)
    return meshes


def woodland_surface(surfaces):
    parts = [
        (np.asarray(vertices), np.asarray(faces, dtype=int))
        for name, (vertices, faces) in surfaces.items()
        if name in SOIL_MATERIALS and len(faces)
    ]
    if not parts:
        return None
    vertices, faces = combine_meshes(parts)
    xy = vertices[faces, :2]
    area = np.linalg.det(xy[:, 1:] - xy[:, :1])
    faces = faces[abs(area) > 1e-12]
    if not len(faces):
        return None
    # Weld referenced soil vertices once, preserving the first face at seams.
    vertices, faces = index_triangles(vertices, faces)
    first, _ = ordered_rows(np.sort(faces, axis=1))
    faces = faces[np.sort(first)]
    return SurfaceSampler(
        Mesh(vertices, faces),
        xy_tolerance_m=2e-6,
        height_tolerance_m=3e-6,
        max_faces=len(faces),
    )


class _StemParts:
    """Collect fitted stems and their attachments in material and emission order."""

    def __init__(self):
        self.parts = {}
        self.surface_blends = {}

    def add(self, name, vertices, faces):
        # Manifold returns unsigned indices. Use signed offsets throughout the join.
        self.parts.setdefault(name, []).append((np.asarray(vertices, float), np.asarray(faces, int)))

    def meshes(self):
        result = MeshBuffers((name, combine_meshes(parts)) for name, parts in self.parts.items())
        result.surface_blends = self.surface_blends
        return result


def tree_batches(
    source,
    radius,
    seed,
    focal_pixels,
    root_domain,
    *,
    eye_xy=(0, 0),
    eye_z=None,
    soil=None,
    eye_route=None,
    mature=None,
    crown_obstacles=(),
    riverside=None,
    exclude=None,
    redcedar=None,
    borneo=None,
    guinean=None,
    guinean_epiphytes=None,
    epiphyte_path=None,
    floodplain_forest=None,
    coihue=None,
    polylepis=None,
    skylight=False,
    woodland_prior=None,
    woodland_openings=None,
    boreal=None,
    inventory=None,
    deciduous_leaf_area=1.0,
):
    domain = habitat(
        source, woodland_prior=woodland_prior, woodland_openings=woodland_openings, stem_radius=radius,
    )
    lawn, avenue, avenue_marks = avenue_sites(source, radius, seed)
    if domain is None or domain.is_empty:
        positions, marks = np.empty((0, 2)), np.empty((0, 3))
        canopy = np.empty(0, dtype=bool)
    else:
        positions, marks, canopy = woodland_sites(
            source, domain, np.zeros(2), radius, seed, mature=mature, polylepis=polylepis,
            dense_canopy=inventory.dense_canopy if inventory is not None else None,
        )
    if riverside is not None:
        sites, values = riverside
        inside = np.all(abs(sites) < radius, axis=1)
        positions = np.concatenate((positions, sites[inside]))
        marks = np.concatenate((marks, values[inside]))
        canopy = np.r_[canopy, np.ones(inside.sum(), dtype=bool)]
    if exclude is not None:
        if len(avenue):
            permitted = ~exclude(avenue)
            avenue, avenue_marks = avenue[permitted], avenue_marks[permitted]
        eligible = ~exclude(positions)
        positions, marks, canopy = (
            positions[eligible],
            marks[eligible],
            canopy[eligible],
        )
    stand_count = len(positions)
    surveyed = None
    adult_forms = None
    seasons = np.zeros(stand_count, dtype=np.int8)
    if inventory is not None:
        surveyed, marks[:, 2] = inventory.classify(positions, marks, canopy)
        adult_forms = inventoried_forms(surveyed, marks)
        aspen = surveyed == tremuloides.SPECIES
        if aspen.any():
            seasons[aspen] = inventory.aspen_season(positions[aspen])
    positions = np.concatenate((positions, avenue))
    marks = np.concatenate((marks, avenue_marks))
    if not len(positions):
        return
    clearance = None
    if len(crown_obstacles):
        pairs, distances = shapely.STRtree(crown_obstacles).query_nearest(
            shapely.points(positions), all_matches=False, return_distance=True
        )
        clearance = np.full(len(positions), np.inf)
        clearance[pairs[0]] = distances
    radii = {}
    templates = {}
    plans = {}
    scaffolds = {}
    stems = _StemParts()
    terrain, _ = terrain_grid(source, radius)
    sampler = woodland_surface(soil) if soil is not None else None

    def surface_height(xy):
        return sampler.sample(xy).points_enu_m[:, 2]

    def height(xy, fallback):
        if sampler is None:
            return fallback(xy)
        z = surface_height(xy).copy()
        missing = ~np.isfinite(z)
        if missing.any():
            z[missing] = fallback(xy[missing])
        return z

    root_height = partial(height, fallback=partial(terrain_height, terrain))

    heights = height(positions, source.height)
    conifers = conifer_sites(
        source, positions[:stand_count], heights[:stand_count], marks[:stand_count, 0]
    )
    pines = np.zeros(stand_count, dtype=bool)
    if boreal is not None:
        pines, spruces = boreal(positions[:stand_count], marks[:stand_count, 0])
        conifers |= spruces
    cedars = (
        redcedar(positions[:stand_count], marks[:stand_count, 0])
        if redcedar is not None
        else np.zeros(stand_count, dtype=bool)
    )
    tropical = (
        borneo(positions[:stand_count])
        if borneo is not None
        else np.zeros(stand_count, dtype=bool)
    )
    tropical_forms = borneo_forms(marks[:stand_count, 0], canopy)
    guineans = (
        guinean(positions[:stand_count])
        if guinean is not None
        else np.zeros(stand_count, dtype=bool)
    )
    guinean_cohorts = guinean_forms(marks[:stand_count, 0], canopy)
    fern_hosts = np.zeros(stand_count, dtype=bool)
    if guinean_epiphytes is not None:
        candidates = np.flatnonzero(guineans & canopy)
        candidates = candidates[guinean_epiphytes(positions[candidates])]
        anchors = np.column_stack((positions[candidates], heights[candidates]))
        fern_hosts[candidates] = distance_to_view_path(anchors, epiphyte_path) < EPIPHYTIC_FERN_REACH_M
    floodplain_stand = (
        floodplain_forest.contains(positions[:stand_count])
        if floodplain_forest is not None
        else np.zeros(stand_count, dtype=bool)
    )
    floodplain_cohorts = floodplain.forms(marks[:stand_count, 0], canopy)
    coihues = (
        coihue(positions[:stand_count], marks[:stand_count, 1])
        if coihue is not None
        else np.zeros(stand_count, dtype=bool)
    )
    coihue_cohorts = nitida.cohort(marks[:stand_count, 0], canopy)
    andean = (
        polylepis(positions[:stand_count])
        if polylepis is not None
        else np.zeros(stand_count, dtype=bool)
    )
    distances = (
        shapely.distance(shapely.points(positions), eye_route)
        if eye_route is not None
        else np.linalg.norm(positions - eye_xy, axis=1)
    )
    for index, (xy, z, (family, rotation, scale), distance) in enumerate(
        zip(positions, heights, marks, distances, strict=True)
    ):
        managed = index >= stand_count
        if managed:
            species = "chestnut"
        elif surveyed is not None and surveyed[index]:
            species = surveyed[index]
        elif andean[index]:
            species = reticulata.SPECIES
        elif tropical[index]:
            species = BORNEO_TREE
        elif guineans[index]:
            species = GUINEAN_TREE
        elif floodplain_stand[index]:
            species = floodplain.SPECIES
        elif coihues[index]:
            species = nitida.SPECIES
        elif cedars[index]:
            species = REDCEDAR
        elif pines[index]:
            species = sylvestris.SPECIES
        elif conifers[index]:
            species = abies.SPECIES
        else:
            species = "oak" if family < 0.5 else "beech"
        conifer = species in CONIFERS
        conifer_recipe = CONIFER_RECIPES.get(species)
        if species == BORNEO_TREE:
            form = int(tropical_forms[index])
        elif species == GUINEAN_TREE:
            form = int(guinean_cohorts[index])
        elif species == floodplain.SPECIES:
            form = int(floodplain_cohorts[index])
            scale = floodplain.site_scale(scale, canopy[index])
        elif species == nitida.SPECIES:
            form = int(coihue_cohorts[index])
            scale = nitida.site_scale(scale)
        elif conifer:
            form = int(canopy[index])
            if form and adult_forms is not None:
                form = int(adult_forms[index])
        else:
            form = int(family * 4) % 2
        key = species, form
        if key not in plans:
            if managed:
                plans[key] = avenue_plan(form)
            elif conifer_recipe is not None:
                plans[key] = conifer_recipe.plan(form)
            elif species == abies.SPECIES:
                plans[key] = abies.spruce_plan(form)
            elif species == REDCEDAR:
                plans[key] = redcedar_plan(form)
            elif species == sylvestris.SPECIES:
                plans[key] = sylvestris.pine_plan(form)
            else:
                plans[key] = stand_plan(species, form)
        plant = plans[key]
        plan = plant.wood if conifer else plant
        if clearance is not None:
            if key not in radii:
                radii[key] = scaffold_radius(plan, species)
            if clearance[index] <= scale * radii[key]:
                continue
        if conifer_recipe is not None:
            eye_above_root = 1.7 if eye_z is None else eye_z - z
            group = conifer_recipe.foliage_step(
                plant, scale, distance, eye_above_root, focal_pixels
            )
        elif species in (abies.SPECIES, sylvestris.SPECIES):
            recipe = abies if species == abies.SPECIES else sylvestris
            eye_above_root = 1.7 if eye_z is None else eye_z - z
            group = recipe.foliage_step(form, scale, distance, eye_above_root, focal_pixels)
        elif species in WOODLAND_BROADLEAF_FORMS:
            eye_above_root = 1.7 if eye_z is None else eye_z - z
            group = int(broadleaf_foliage_step(
                plan, scale, distance, eye_above_root, focal_pixels, rotation,
            ))
        else:
            width = 0.30 * REDCEDAR_SPRAY_WIDTH_M if conifer else plan.blades[0].width
            if species == reticulata.SPECIES:
                width = reticulata.LEAFLET_WIDTH_M
            leaf_distance = (
                np.hypot(
                    distance,
                    z + 0.69 * plan.levels[0].length * scale
                    - (z + 1.7 if eye_z is None else eye_z),
                )
                if species in (GUINEAN_TREE, nitida.SPECIES, floodplain.SPECIES)
                else distance
            )
            width_px = width * scale * focal_pixels / max(1, leaf_distance)
            group = foliage_step(width_px, compound=species == "chestnut")
        angle = rotation * 2 * np.pi
        stem_seed = int(rotation * 2**32)
        has_epiphytes = species == GUINEAN_TREE and fern_hosts[index] and stem_seed % 10 < 5
        near_stem = distance < ROOTED_STEM_REACH_M or has_epiphytes
        if near_stem:
            z = root_height(xy[None])[0]
            position = np.array([*xy, z - 0.08])
            stem = rooted_stem(
                plan,
                lawn if managed else root_domain,
                root_height,
                position,
                angle,
                scale,
                oak=species == "oak",
                seed=stem_seed,
                buttresses=species in (BORNEO_TREE, GUINEAN_TREE) and form >= 2,
            )
            if conifer:
                wood = stem["vertices"], stem["faces"]
            else:
                scaffold = species, form, group
                if scaffold not in scaffolds:
                    scaffolds[scaffold] = tuple(scaffold_parts(plan, group, species))
                wood = joined_wood(
                    stem, scaffolds[scaffold], position, angle, scale, plan.radii(())[0]
                )
            stems.add(f"{species} bark", *wood)
            if species == sylvestris.SPECIES:
                stems.surface_blends.setdefault(sylvestris.BARK, []).extend(
                    sylvestris.bark_transition(
                        wood[0], plan.levels[0].length, base_z=position[2], scale=scale,
                    )
                )
            mossy = species == nitida.SPECIES or conifer_recipe is not None and stem_seed % 10 < 7
            if mossy and sampler is not None and canopy[index]:
                for colony in bole_moss(
                    stem["rings"], root_domain, surface_height, distance, stem_seed
                ):
                    stems.add(BARK_MOSS, *colony)
            if distance < ROOTED_STEM_REACH_M and species == GUINEAN_TREE and stem_seed % 10 < 3:
                fraction = min(1.0, (ROOTED_STEM_REACH_M - distance) / CLIMBER_FADE_M)
                detail = fraction**2 * (3 - 2 * fraction)
                if detail > 0.02:
                    climbing_bole(
                        stems, stem["rings"], root_domain, stem_seed, detail=detail
                    )
            if has_epiphytes:
                fern_templates = tuple(africanum.rosette(form) for form in range(africanum.VARIANTS))
                for fern in bole_rosettes(stem, root_domain, root_height, fern_templates, stem_seed):
                    for name, mesh in fern.parts.items():
                        stems.add(name, *mesh)
            if (
                sampler is not None
                and not managed
                and canopy[index]
                and (
                    conifer_recipe is not None
                    or species in (
                        "oak", "beech", reticulata.SPECIES, nitida.SPECIES, floodplain.SPECIES,
                        tremuloides.SPECIES,
                    )
                )
            ):
                for root in lateral_roots(
                    stem,
                    xy,
                    plan.radii(())[0] * scale,
                    root_domain,
                    surface_height,
                    distance,
                    stem_seed,
                    # Even the slender adult lava conifers can expose lateral roots.
                    minimum_radius_m=0.085 if conifer_recipe in FUJI_CONIFERS else MIN_STEM_RADIUS_M,
                ):
                    stems.add(f"{species} bark", *root)
        season = 0 if managed else seasons[index]
        key = species, form, group, near_stem, season
        templates.setdefault(key, []).append((*xy, z - 0.08, angle, scale))
    yield from _tree_templates(plans, templates, deciduous_leaf_area, skylight)
    if stems.parts:
        yield "rooted stems", None, stems.meshes(), np.array([[0, 0, 0, 0, 1]])


def _tree_templates(plans, templates, deciduous_leaf_area, skylight):
    """Share identical crowns across grounded stems, full trees and sky draws."""
    def crown_key(species, form, group, season, has_stem):
        # Conifers include scaffolds even without a stem and can have
        # continuous bark blends. Keep their stem variants independent.
        return species, form, group, season, has_stem and species in CONIFERS

    demand = Counter()
    for species, form, group, near_stem, season in templates:
        demand[crown_key(species, form, group, season, not near_stem)] += 1
        if skylight and group < COARSE_LEAF_STEP:
            demand[crown_key(species, form, COARSE_LEAF_STEP, season, False)] += 1
    probe_families = {}
    pending = {}

    def template(species, form, group, season, has_stem):
        plan = plans[species, form]
        key = crown_key(species, form, group, season, has_stem)
        shared = demand[key] > 1 or key in pending
        demand[key] -= 1
        meshes = pending.pop(key, None)
        if meshes is None:
            meshes = geometry(
                plan, group, has_stem=has_stem and not shared, species=species, season=season,
                leaf_area_ratio=deciduous_leaf_area if species in DECIDUOUS_WOODLAND_FORMS else 1.0,
            )
        if demand[key]:
            pending[key] = meshes
        if not shared or not has_stem:
            return meshes
        # Keep the original material and triangle order, including dormant twigs.
        bark = f"{species} bark"
        parts = _trunk(plan, group, species)
        if bark in meshes:
            parts.append(meshes[bark])
        full = MeshBuffers({bark: combine_meshes(parts)})
        full.update((name, mesh) for name, mesh in meshes.items() if name != bark)
        return full

    for (species, form, group, near_stem, season), placements in templates.items():
        meshes = template(species, form, group, season, not near_stem)
        if not meshes:
            continue
        if skylight and group < COARSE_LEAF_STEP:
            name = (
                f"{species} foliage"
                if species in (*CONIFERS, reticulata.SPECIES, nitida.SPECIES)
                else "foliage"
            )
            if species == tremuloides.SPECIES:
                name = tremuloides.SEASON_FOLIAGE[season]
            grouped = template(species, form, COARSE_LEAF_STEP, season, False)
            if (foliage := grouped.get(name)) is not None:
                meshes.skylight_foliage = name, foliage
        if skylight and species in WOODLAND_BROADLEAF_FORMS and group >= COARSE_LEAF_STEP:
            # From the first clustered level, broadleaves have no separate
            # twigs. Bark here always includes a template trunk and scaffold.
            # Ground-fitted stems are emitted separately and never shared.
            meshes.probe_family = probe_families.setdefault((species, form, season), object())
        elif skylight and species in CONIFERS and not near_stem and group >= COARSE_LEAF_STEP:
            # Thin only this template stem. Grounded conifers have a
            # separate trunk and retain their original scaffold.
            meshes.probe_family = object()
        yield (
            "avenue chestnut" if species == "chestnut" else species,
            group,
            meshes,
            np.asarray(placements),
        )
