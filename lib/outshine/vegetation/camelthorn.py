"""Place the surviving woody axes of a mapped dry-pan camelthorn stand."""

from dataclasses import dataclass
from functools import cache

import numpy as np
import shapely

from outshine.materials.deadwood import BARK, HEARTWOOD
from outshine.terrain.ground_surface import (
    ROUTE_MATERIALS,
    SOIL_MATERIALS,
    at_grade_routes,
    ground_heights,
    indexed_surface_elevations,
)
from outshine.vegetation import AxisLevel, PlantPlan
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.open_cover import mesh_footprint, planting_surface
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.woodland_fork import joined_wood
from outshine.vegetation.woodland_sites import spaced_sites
from outshine.vegetation.woodland_stem import (
    lean_tree,
    rooted_stem,
    scaffold_mesh,
    template_stem,
)
from outshine.world.mesh import Meshes

CAMELTHORN_TAXON = "outshine:taxon:wcvp:2609114"
FORMS = 12
ROOT_CLEARANCE_M = 1.7
STEM_SPACING_M = 5.0
ROOT_BURIAL_M = 0.027
REGIONAL_PAN_GROUND = frozenset(("regional soil", "sand", "wetland", "grass"))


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
    meshes = Meshes()
    meshes.add(BARK, vertices, stem["faces"][:-12])
    meshes.add(HEARTWOOD, vertices, stem["faces"][-12:])
    add_limbs(meshes, dead_limbs(form, False))
    return meshes


def root_geometry(form, domain, sample, pose):
    x, y, z, angle, scale = pose
    plan = dead_plan(form)
    position = np.array((x, y, z))
    stem = rooted_stem(plan, domain, sample, position, angle, scale, oak=True)
    stem["vertices"] = broken_tip(
        stem["vertices"],
        48,
        plan.radii(())[1] * scale,
        np.random.default_rng(plan.seed),
    )
    parts, caps = dead_limbs(form, True)
    count = plan.levels[1].branches
    meshes = Meshes()
    meshes.add(
        BARK,
        *joined_wood(stem, parts[:count], position, angle, scale, plan.radii(())[0]),
    )
    c, s = np.cos(angle), np.sin(angle)
    rotation = np.array(((c, s, 0), (-s, c, 0), (0, 0, 1)))
    add_limbs(
        meshes,
        (
            [
                (vertices @ rotation * scale + position, faces)
                for vertices, faces in group
            ]
            for group in (parts[count:], caps)
        ),
    )
    return meshes


@dataclass(frozen=True)
class CamelthornStand:
    domain: shapely.Geometry
    xy: np.ndarray
    marks: np.ndarray


def dead_sites(source, footprint, observations, seed, receipts):
    low, high = np.asarray(footprint.bounds).reshape(2, 2)
    centre = (low + high) / 2
    halo = np.linalg.norm(high - low) / 2 + STEM_SPACING_M
    sites = list(
        tile_sites(
            source,
            centre,
            halo,
            seed ^ 0xAE689,
            density=0.0031,
            cell_size=16,
            receipts=receipts,
        )
    )
    if not sites:
        return np.empty((0, 2)), np.empty((0, 3))
    xy, marks = (np.concatenate(field) for field in zip(*sites, strict=True))
    inside = shapely.contains_xy(footprint, *xy.T)
    xy, marks = xy[inside], marks[inside]
    observed = np.asarray(observations)
    origin = observed.mean(axis=0)
    metres = np.array([111319.49 * np.cos(np.deg2rad(origin[1])), 111132.0])
    world = (([source.lon, source.lat] - origin) + xy / source.metres) * metres
    reference = (observed - origin) * metres
    distance = np.linalg.norm(world[:, None] - reference, axis=2).min(axis=1)
    cluster = np.exp(-0.5 * (distance / 43.0) ** 2)
    patch = patch_density(source, xy, seed ^ 0x55217, scale=8.0)
    keep = marks[:, 2] < (0.055 + 0.80 * cluster) * (0.40 + 0.60 * patch)
    selected = spaced_sites(world[keep], marks[keep, 0], STEM_SPACING_M)
    return xy[keep][selected], marks[keep][selected]


def camelthorn_stands(source, pan, receipts, features, seed):
    for taxon, observations, footprint in pan.standing_dead:
        if taxon != CAMELTHORN_TAXON or footprint.is_empty:
            continue
        xy, marks = dead_sites(source, footprint, observations, seed, receipts)
        if len(xy):
            extent = footprint.buffer(ROOT_CLEARANCE_M)
            routes = at_grade_routes(
                (
                    (line, tags)
                    for layer, line, tags in features
                    if layer == "transportation" and extent.intersects(line)
                ),
                extent,
            )
            domain = footprint.difference(shapely.union_all(list(routes.values())))
            active = planting_clearance(domain, xy)
            yield CamelthornStand(domain, xy[active], marks[active])


def planting_clearance(domain, xy):
    return shapely.contains_xy(domain, *xy.T) & (
        shapely.distance(domain.boundary, shapely.points(xy)) > ROOT_CLEARANCE_M
    )


def local_ownership(xy, radius):
    return ((xy >= -radius) & (xy < radius)).all(axis=1)


def camelthorn_batches(stands, surfaces, eye, radius, *, eye_route=None):
    for stand in stands:
        owned = local_ownership(stand.xy, radius)
        if owned.any():
            yield from rooted_batches(
                surfaces,
                stand.domain,
                stand.xy[owned],
                stand.marks[owned],
                eye,
                eye_route,
                radius=radius,
            )


def regional_camelthorn(stands, tile, products, radius):
    low, high = np.asarray(tile.bounds).reshape(2, 2)
    for stand in stands:
        owned = ((stand.xy >= low) & (stand.xy < high)).all(axis=1)
        owned &= ~local_ownership(stand.xy, radius)
        if not owned.any():
            continue
        xy, marks = stand.xy[owned], stand.marks[owned]
        routed = [
            mesh_footprint((v, f))
            for name, v, f in products
            if name in ROUTE_MATERIALS and len(f)
        ]
        if routed:
            clear = planting_clearance(
                stand.domain.difference(shapely.union_all(routed)), xy
            )
            xy, marks = xy[clear], marks[clear]
        if not len(xy):
            continue
        ground = [(v, f) for name, v, f in products if name in REGIONAL_PAN_GROUND]
        height = ground_heights(ground, xy)
        keep = np.isfinite(height)
        forms, poses = dead_poses(xy[keep], marks[keep], height[keep])
        for form in np.unique(forms):
            yield (CAMELTHORN_TAXON, int(form)), poses[forms == form]


def dead_poses(xy, marks, height):
    forms = (marks[:, 0] * FORMS).astype(int)
    angles = 2 * np.pi * marks[:, 1]
    scales = 0.72 + 0.55 * np.mod(marks[:, 0] * 87.0, 1.0)
    return forms, np.column_stack((xy, height - ROOT_BURIAL_M, angles, scales))


def rooted_batches(surfaces, footprint, xy, marks, eye, eye_route, *, radius=250):
    centre = np.zeros(2)
    ground = planting_surface(surfaces, centre, SOIL_MATERIALS, reach=radius)
    if ground is None:
        return
    sample = indexed_surface_elevations(ground)
    domain = footprint
    routes = planting_surface(surfaces, centre, ROUTE_MATERIALS, reach=radius)
    if routes is not None:
        domain = domain.difference(mesh_footprint(routes))
    fit = planting_clearance(domain, xy)
    height = sample(xy)
    fit &= np.isfinite(height)
    xy, marks, height = xy[fit], marks[fit], height[fit]
    distance = (
        shapely.distance(shapely.points(xy), eye_route)
        if eye_route is not None
        else np.linalg.norm(xy - eye, axis=1)
    )
    forms, poses = dead_poses(xy, marks, height)
    detailed = (distance < 34) & (abs(xy) < radius - ROOT_CLEARANCE_M).all(axis=1)
    for form in np.unique(forms).tolist():
        nearby = (forms == form) & detailed
        for pose in poses[nearby]:
            yield (
                CAMELTHORN_TAXON,
                None,
                root_geometry(form, domain, sample, pose),
                np.array([[0, 0, 0, 0, 1]]),
            )
        far = (forms == form) & ~nearby
        if far.any():
            yield CAMELTHORN_TAXON, form, dead_geometry(form), poses[far]
