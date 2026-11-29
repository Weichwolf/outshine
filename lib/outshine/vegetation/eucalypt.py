"""Open crowns and rooted stems for the Top End's lowland eucalypts."""

from functools import cache

import numpy as np
import shapely

from outshine.terrain.ground_surface import (
    SOIL_MATERIALS,
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.open_cover import (
    ARNHEM_LAND_TROPICAL_SAVANNA,
    planting_surface,
)
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites
from outshine.vegetation.woodland_leaves import grouped_blades
from outshine.vegetation.woodland_sites import spaced_sites
from outshine.vegetation.woodland_stem import lean_tree, template_stem
from outshine.world.mesh import Meshes

EUCALYPT_PROFILE = "top end eucalypt"
EUCALYPT_TAXA = ("outshine:taxon:wcvp:73382", "outshine:taxon:wcvp:74033")
EUCALYPT_HEIGHT_M = (9.5, 12.0, 10.6, 13.8)
STEM_RADIUS_M = (0.19, 0.27, 0.17, 0.23)
ROUGH_BARK = "eucalypt fibrous bark"
PALE_BARK = "eucalypt pale bark"
LEAVES = ("woollybutt leaves", "stringybark leaves")
ROOT_SINK_M = 0.08
STEM_SPACING_M = 6.7
STAND_REACH_M = 1250.0


def eucalypt_habitat(atlas, source, xy):
    lon, lat = (np.array((source.lon, source.lat)) + xy / source.metres).T
    cover, region = atlas.land_cells(lat, lon)
    return cover, (region == ARNHEM_LAND_TROPICAL_SAVANNA) & np.isin(
        cover, (10, 20, 30)
    )


def stem_reservations(features, bounds):
    footprints = []
    for layer, shape, tags in features:
        if not bounds.intersects(shape):
            continue
        if layer in ("building", "water"):
            footprints.append(shapely.make_valid(shape))
        elif layer == "transportation" and (width := at_grade_width(tags)) is not None:
            footprints.append(route_area(shape, width))
    return shapely.union_all(footprints).buffer(0.95)


def eucalypt_sites(atlas, source, features, receipts, reach, seed):
    reach = min(reach, STAND_REACH_M)
    halo = reach + STEM_SPACING_M
    empty = np.empty((0, 2)), np.empty((0, 3))
    candidates = list(
        tile_sites(
            source,
            np.zeros(2),
            np.sqrt(2) * halo,
            seed ^ 0x0EAC,
            density=0.0084,
            cell_size=16,
            receipts=receipts,
        )
    )
    if not candidates:
        return empty
    xy, marks = (np.concatenate(items) for items in zip(*candidates, strict=True))
    cover, allowed = eucalypt_habitat(atlas, source, xy)
    patch = patch_density(source, xy, seed ^ 0x1EB3, scale=12.0)
    density = np.select(
        (cover == 10, cover == 20), (0.44 + 0.54 * patch, 0.25 * patch), 0.09 * patch
    )
    allowed &= (marks[:, 2] < density) & np.all(np.abs(xy) < halo, axis=1)
    xy, marks = xy[allowed], marks[allowed]
    if not len(xy):
        return empty
    lon, lat = (np.array((source.lon, source.lat)) + xy / source.metres).T
    species = (
        patch_density(source, xy, seed ^ 0x53BC, scale=25.0) + 0.35 * marks[:, 0]
    ) > 0.65
    native = [atlas.native_mask(lat, lon, taxon) for taxon in EUCALYPT_TAXA]
    species = np.where(np.where(species, native[1], native[0]), species, ~species)
    allowed = np.where(species, native[1], native[0])
    # Rock faces retain their sparse exposed surface. Trees occupy the gentler apron.
    probes = xy[:, None] + np.array(((-3, 0), (3, 0), (0, -3), (0, 3)))
    height = source.covered_height(probes.reshape(-1, 2)).reshape(-1, 4)
    grade = np.hypot(height[:, 1] - height[:, 0], height[:, 3] - height[:, 2]) / 6
    allowed &= np.isfinite(grade) & (grade < 0.52)
    reservations = stem_reservations(features, shapely.box(-halo, -halo, halo, halo))
    if not reservations.is_empty:
        allowed &= ~shapely.intersects_xy(reservations, *xy.T)
    xy, marks, species = xy[allowed], marks[allowed], species[allowed]
    spacing = spaced_sites(xy, marks[:, 0], STEM_SPACING_M)
    spacing &= np.all(np.abs(xy) < reach, axis=1)
    form = 2 * species + (marks[:, 1] > 0.53)
    scale = 0.72 + 0.49 * np.mod(marks[:, 0] * 13, 1)
    poses = np.column_stack((form, np.mod(marks[:, 1] * 11, 1), scale))
    return xy[spacing], poses[spacing]


@cache
def eucalypt_plan(form):
    length = EUCALYPT_HEIGHT_M[form]
    stem = AxisLevel(
        branches=1,
        length=length,
        base_radius=STEM_RADIUS_M[form],
        tip_radius=0.018,
        bend=(0.19, -0.21, 0.13, -0.14)[form],
        bend_variation=0.065,
    )
    limbs = AxisLevel(
        branches=(8, 10, 8, 9)[form],
        length=(3.75, 4.0, 3.15, 3.55)[form],
        base_radius=0.12,
        tip_radius=0.007,
        radius_parent_ratio=0.78,
        first=(0.29, 0.36, 0.41, 0.47)[form],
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
        length=(0.132, 0.145, 0.160, 0.173)[form],
        width=(0.024, 0.028, 0.023, 0.029)[form],
        widest=0.43,
        lobes=0,
        base_fill=0.055,
        bend=-0.23,
        fold=0.23,
        twist=0.21,
        petiole=0.015,
    )
    return PlantPlan(84219 + 113 * form, (stem, limbs, secondary, sprays), (blade,))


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
    if form >= 2:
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
    meshes = Meshes()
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
    limb_bark = PALE_BARK if form < 2 else ROUGH_BARK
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
    meshes.add(LEAVES[form // 2], lean_tree(plan, vertices, oak=False), faces)
    return {name: tuple(map(np.asarray, mesh)) for name, mesh in meshes.items()}


def grounded_eucalypt_stems(mesh, poses, sample):
    vertices, faces = scatter_mesh(mesh, poses[:, :3], poses[:, 3], poses[:, 4])
    active = mesh[0][:, 2] < 1.04
    local = vertices.reshape(len(poses), -1, 3)
    collar = local[:, active].copy()
    height = sample(collar[..., :2].reshape(-1, 2)).reshape(len(poses), -1)
    blend = np.clip(1 - mesh[0][active, 2] / 1.04, 0, 1)
    delta = height - (poses[:, None, 2] + ROOT_SINK_M)
    collar[..., 2] += (
        np.where(np.isfinite(delta), delta, 0) * blend**2 * (3 - 2 * blend)
    )
    local[:, active] = collar
    return vertices, faces


def eucalypt_batches(surfaces, stand, eye, radius, *, eye_route=None, exclusion=None):
    xy, marks = stand
    owned = np.all(np.abs(xy) < radius, axis=1)
    if exclusion is not None:
        owned &= ~shapely.intersects_xy(exclusion.buffer(0.55), *xy.T)
    xy, marks = xy[owned], marks[owned]
    if not len(xy):
        return
    ground = planting_surface(surfaces, np.zeros(2), SOIL_MATERIALS, reach=radius)
    if ground is None:
        return
    sample = indexed_surface_elevations(ground)
    height = sample(xy)
    poses = np.column_stack(
        (xy, height - ROOT_SINK_M, 2 * np.pi * marks[:, 1], marks[:, 2])
    )
    distance = (
        shapely.distance(shapely.points(xy), eye_route)
        if eye_route is not None
        else np.linalg.norm(xy - eye, axis=1)
    )
    anchored = Meshes()
    for form in range(len(EUCALYPT_HEIGHT_M)):
        valid = (marks[:, 0] == form) & np.isfinite(height)
        close = distance < 18 * poses[:, 4]
        middle = distance < 85 * poses[:, 4]
        near = poses[valid & close]
        middle_poses = poses[valid & middle & ~close]
        far = poses[valid & ~middle]
        if len(near):
            geometry = eucalypt_geometry(form, True)
            for bark in (ROUGH_BARK, PALE_BARK):
                if bark in geometry:
                    anchored.add(
                        bark, *grounded_eucalypt_stems(geometry[bark], near, sample)
                    )
            foliage = LEAVES[form // 2]
            yield EUCALYPT_TAXA[form // 2], form, {foliage: geometry[foliage]}, near
        for regional, placements in ((False, middle_poses), (True, far)):
            if len(placements):
                yield (
                    EUCALYPT_TAXA[form // 2],
                    form,
                    eucalypt_geometry(form, False, regional=regional),
                    placements,
                )
    if anchored:
        yield EUCALYPT_PROFILE, None, anchored, np.array([[0, 0, 0, 0, 1]])
