"""Place low woody growth between the forest floor and mature crowns."""

from dataclasses import replace
from functools import cache, partial

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import combine_meshes
from outshine.terrain.ground_surface import surface_elevations
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.axis_surface import axis_mesh_batch
from outshine.vegetation.plant_sites import tile_sites
from outshine.vegetation.template_cache import template_meshes
from outshine.vegetation.woodland_leaves import grouped_blades
from outshine.vegetation.woodland_sites import woodland_footholds

SHRUB_REACH_M = 42.0


def shrub_plan(sapling, form):
    stem = AxisLevel(
        branches=1,
        length=(1.77 + 0.34 * form) if sapling else 0.31,
        base_radius=0.031,
        tip_radius=0.007,
        bend=0.12 + 0.07 * form,
    )
    limbs = AxisLevel(
        branches=7 if sapling else 9,
        length=0.65 if sapling else 1.03 + 0.16 * form,
        base_radius=0.011,
        tip_radius=0.0024,
        radius_parent_ratio=0.58,
        first=0.30 if sapling else 0.10,
        last=0.96 if sapling else 0.73,
        tip_scale=0.39 if sapling else 0.56,
        length_shape="taper" if sapling else "rounded",
        angle=0.91 if sapling else 1.05,
        angle_tip=0.49,
        angle_variation=0.17,
        azimuth_variation=0.45,
        bend=0.28,
        upward_bias=0.24,
        leaf_internode=0.091,
        arrangement="distichous",
    )
    shoots = AxisLevel(
        branches=7,
        length=0.33 if sapling else 0.43,
        base_radius=0.0023,
        tip_radius=0.00048,
        radius_parent_ratio=0.62,
        first=0.22,
        last=0.95,
        length_shape="rounded",
        angle=1.09,
        bend=0.30,
        leaf_internode=0.031 if sapling else 0.033,
        leaf_sky_alignment=0.55,
        arrangement="distichous",
    )
    leaf = Blade(
        length=0.095 if sapling else 0.109,
        width=0.054 if sapling else 0.072,
        lobes=0,
        widest=0.42,
        fold=0.24,
        petiole=0.006,
    )
    return PlantPlan(9633 + 11 * sapling + form, (stem, limbs, shoots), (leaf,))


@cache
def prototype(sapling, form, detailed=False):
    plan = shrub_plan(sapling, form)
    blade, = plan.blades
    # Leaves on a shoot share the petiole length, but differ in expansion and curl.
    plan = replace(plan, blades=(
        replace(blade, fold=0.14, bend=-0.35, twist=0.18),
        replace(blade, length=0.84 * blade.length, width=0.81 * blade.width,
                widest=0.49, bend=0.28, twist=-0.26),
        replace(blade, length=1.09 * blade.length, width=1.08 * blade.width,
                widest=0.38, fold=0.10, bend=-0.64, twist=-0.12),
    ))
    leaves = "sapling leaves" if sapling else "shrub leaves"
    meshes = template_meshes(
        "woodland-shrub-v1", (plan.identity, leaves, detailed),
        partial(_prototype_meshes, plan, leaves, detailed),
    )
    return meshes, _reach(meshes)


def _reach(meshes):
    return max(np.linalg.norm(v[:, :2], axis=1).max() for v, _ in meshes.values())


def _prototype_meshes(plan, leaves, detailed):
    rows = plan.tables(sum(plan.axis_counts), sum(plan.leaf_counts))
    parts = [b.mesh(10, across=2) if detailed else b.mesh(5) for b in plan.blades]
    leaf = {
        "vertices": np.stack([part["vertices"] for part in parts])[rows["leaf_variants"]],
        "faces": parts[0]["faces"],
    }
    return shrub_mesh(plan, "shrub wood", leaves, leaf_mesh=leaf)[0]


def _wood_parts(rows, first, stop, segments, sides):
    """Sweep matching tubes together, keeping canonical branch order."""
    for start in range(first, stop, 128):
        ids = slice(start, min(start + 128, stop))
        dimensions = np.column_stack((
            rows["axis_lengths"][ids], rows["axis_bends"][ids], rows["axis_radii"][ids],
        ))
        part = axis_mesh_batch(dimensions, segments, sides)
        vertices = part["vertices"] @ rows["axis_frames"][ids].transpose(0, 2, 1)
        vertices += rows["axis_origins"][ids, None, :]
        offsets = np.arange(len(vertices)) * vertices.shape[1]
        faces = part["faces"] + offsets[:, None, None]
        yield vertices.reshape(-1, 3), faces.reshape(-1, 3)


def shrub_mesh(
    plan, bark, foliage, blade_segments=3, *,
    leaf_mesh=None, leaf_group=0, leaf_area_ratio=1.0, wood_orders=None,
    leaf_parent_levels=1, split_leaf_normals=False,
):
    rows = plan.tables(sum(plan.axis_counts), sum(plan.leaf_counts))
    # Canonical tables list the trunk, limbs and higher orders consecutively.
    if wood_orders is None:
        stop = split = sum(plan.axis_counts[:2] if leaf_group else plan.axis_counts)
    else:
        stop = sum(plan.axis_counts[:max(0, wood_orders)])
        split = min(stop, sum(plan.axis_counts[:2]))
    wood = [
        *_wood_parts(rows, 0, min(1, stop), 6, 5),
        *_wood_parts(rows, 1, split, 3, 5),
        *_wood_parts(rows, split, stop, 2, 3),
    ]
    if leaf_group:
        areas = leaf_area_ratio * np.array([blade.area() for blade in plan.blades])
        vertices, faces = grouped_blades(
            rows, plan.blades, rows["leaf_frames"], areas, leaf_group,
            parent_levels=leaf_parent_levels, split_normals=split_leaf_normals,
        )
    else:
        leaf = plan.blades[0].mesh(blade_segments) if leaf_mesh is None else leaf_mesh
        leaves = (
            np.einsum("...mj,...ij->...mi", leaf["vertices"], rows["leaf_frames"])
            + rows["leaf_origins"][:, None, :]
        )
        offsets = np.arange(len(leaves)) * leaves.shape[1]
        vertices = leaves.reshape(-1, 3)
        faces = (leaf["faces"] + offsets[:, None, None]).reshape(-1, 3)
    leaves = vertices, faces.astype(np.intp, copy=False)
    if bark == foliage:
        products = {bark: combine_meshes([*wood, leaves])}
    else:
        products = {bark: combine_meshes(wood)} if wood else {}
        products[foliage] = leaves
    return products, _reach(products)


def woodland_shrubs(mesh, source, domain, eye, seed, *, exclude=None, sapling_exclude=None):
    yield from shrub_batches(
        partial(surface_elevations, mesh), source, domain, eye, seed,
        exclude=exclude, sapling_exclude=sapling_exclude,
    )


def shrub_batches(
    heights_at, source, domain, eye, seed, *, include_saplings=True, exclude=None,
    sapling_exclude=None,
):
    if domain is None or domain.is_empty:
        return
    centre = eye[:2]
    window = shapely.Point(centre).buffer(SHRUB_REACH_M + 3)
    habitat = domain.intersection(window)
    if habitat.is_empty:
        return
    sites = list(
        tile_sites(
            source, centre, SHRUB_REACH_M, seed ^ 8453, density=0.37, cell_size=8
        )
    )
    if not sites:
        return
    xy = np.concatenate([b[0] for b in sites])
    marks = np.concatenate([b[1] for b in sites])
    lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
    patches = np.sin(12300 * lon + 7800 * lat) * np.cos(6300 * lon - 19400 * lat)
    distance = np.linalg.norm(xy - centre, axis=1)
    fade = np.clip((SHRUB_REACH_M - distance) / 10, 0, 1)
    active = (marks[:, 2] < fade * (0.24 + 0.61 * np.maximum(0, patches))) & (
        shapely.contains_xy(habitat, *xy.T)
    )
    if exclude is not None:
        active &= ~exclude(xy)
    xy, marks = xy[active], marks[active]
    saplings = (marks[:, 0] >= 0.71) & include_saplings
    keep = np.ones(len(xy), dtype=bool)
    keep[saplings] = woodland_footholds(source, xy[saplings], seed)
    if sapling_exclude is not None and saplings.any():
        keep[saplings] &= ~sapling_exclude(xy[saplings])
    xy, marks, saplings = xy[keep], marks[keep], saplings[keep]
    elevations = heights_at(xy)
    anchors = np.column_stack((xy, elevations - 0.025))
    clearance = shapely.distance(habitat.boundary, shapely.points(xy))
    forms = marks[:, 1] >= 0.5
    scales = 0.66 + 0.75 * np.mod(2 * marks[:, 1], 1)
    headings = 2 * np.pi * np.mod(17 * marks[:, 0], 1)
    distance = np.linalg.norm(anchors - eye, axis=1)
    detailed = distance < scales * (6 + 3 * np.mod(13 * marks[:, 0], 1))
    for sapling, form in ((False, False), (False, True), (True, False), (True, True)):
        candidates = (saplings == sapling) & (forms == form) & np.isfinite(elevations)
        if not candidates.any():
            continue
        # Reserve the full crown even when only the nested coarse mesh is drawn.
        fine, reach = prototype(sapling, form, True)
        fitted = candidates & (clearance > reach * scales)
        if not fitted.any():
            continue
        for near in (True, False):
            group = fitted & (detailed == near)
            if group.any():
                species = "sapling" if sapling else "shrub"
                poses = np.column_stack((anchors[group], headings[group], scales[group]))
                products = fine if near else prototype(sapling, form)[0]
                yield species, int(form) + 2 * near, products, poses
