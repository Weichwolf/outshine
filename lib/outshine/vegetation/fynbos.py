"""Growth forms and placement for mapped Cape Peninsula fynbos."""

from functools import cache

import numpy as np
import shapely

from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.terrain.rock_support import rock_support
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.woodland_shrubs import shrub_mesh
from outshine.vegetation.woodland_sites import spaced_sites
from outshine.water.shore_grade import smoothstep

COMMUNITY_PREFIX = "SANBI-VEGMAP-2018:"
COMMUNITIES = frozenset(COMMUNITY_PREFIX + code for code in ("FFs9", "FFg3", "FFh11"))
REACH_M = 190.0
SPACING_M = 0.49
EXCLUDED = {
    None, "water", "settlement", "field soil", "green crop", "dry crop",
    "vineyard", "orchard", "wetland", "quarry", "sand", "ice", "bare rock",
    "scree", "wood",
}

def available(cover, centre, reach):
    if cover is None or not COMMUNITIES.intersection(
        getattr(cover.atlas, "community_indices", ())
    ):
        return False
    lon, lat = cover.coordinates(np.stack((centre - reach, centre + reach)))
    return cover.atlas.contains_communities((lon[0], lat[0], lon[1], lat[1]), COMMUNITIES)


def habitat(cover, xy):
    lon, lat = cover.coordinates(xy)
    mapped = cover.atlas.community_mask(lat, lon, COMMUNITIES)
    strength = np.zeros(len(xy))
    if not mapped.any():
        return strength
    land, _ = cover.atlas.land_cells(lat[mapped], lon[mapped])
    strength[mapped] = np.select(
        (land == 20, land == 10, land == 30, land == 60),
        (0.96, 0.80, 0.68, 0.16),
    )
    for name, footprint in cover.overrides:
        if name in EXCLUDED or name == "scrub":
            inside = mapped & shapely.intersects_xy(footprint, *xy.T)
            strength[inside] = 0.96 if name == "scrub" else 0
    return strength


def patch_cover(source, xy, strength, grade, seed):
    broad = patch_density(source, xy, seed ^ 0x6144, scale=3.4)
    fine = patch_density(source, xy, seed ^ 0x238B, scale=0.42)
    openings = smoothstep(np.clip((0.64 * broad + 0.36 * fine - 0.12) / 0.67, 0, 1))
    foothold = 1 - smoothstep(np.clip((grade - 0.83) / 0.91, 0, 1))
    return strength * (0.17 + 0.83 * openings**0.60) * foothold


@cache
def shrub(broadleaf, detailed, variant):
    stem = AxisLevel(1, 0.23 + 0.10 * broadleaf, 0.027, 0.008, bend=0.16)
    scaffold = AxisLevel(
        branches=8 + variant,
        length=0.96 if broadleaf else 0.70,
        base_radius=0.016, tip_radius=0.0029, radius_parent_ratio=0.71,
        first=0.02, last=0.78, angle=1.04 if broadleaf else 1.24,
        angle_tip=0.58, bend=0.38, upward_bias=0.23,
        length_shape="rounded", azimuth_variation=0.55,
        leaf_first=0.46, leaf_internode=0.070 if broadleaf else 0.035,
        leaf_sky_alignment=0.47,
    )
    shoots = AxisLevel(
        branches=10 if broadleaf else 12,
        length=0.37 if broadleaf else 0.30,
        base_radius=0.0034, tip_radius=0.00053, radius_parent_ratio=0.65,
        first=0.24, last=0.96, angle=0.92, bend=0.38,
        angle_variation=0.26, azimuth_variation=0.49,
        leaf_first=0.21, leaf_internode=0.031 if broadleaf else 0.0085,
        leaf_sky_alignment=0.58, arrangement="distichous",
    )
    length, width = (0.104, 0.032) if broadleaf else (0.039, 0.0105)
    leaf = Blade(length=length, width=width, widest=0.53, fold=0.34, petiole=0.002)
    plan = PlantPlan(0x5737 + 714 * broadleaf + 71 * variant, (stem, scaffold, shoots), (leaf,))
    colour = (
        ("fynbos broad leaves", "fynbos olive leaves")
        if broadleaf else ("fynbos heath leaves", "fynbos heath tips")
    )[variant]
    return shrub_mesh(
        plan, "fynbos wood", colour, 2, leaf_group=0 if detailed else 14,
        leaf_area_ratio=1.16 if broadleaf else 1.39, wood_orders=3 if detailed else 2,
    )


@cache
def restio(detailed, variant):
    rng = np.random.default_rng(0xC458 + 75 * variant)
    full_count = 29
    count = full_count if detailed else 11
    angles = rng.uniform(0, 2 * np.pi, full_count)[:count]
    growth = rng.uniform(0.35, 1.0, full_count)[:count] ** 0.65
    height = growth * (0.70 + 0.23 * variant)
    spread = 0.31 * rng.uniform(0.19, 1.0, full_count)[:count] / growth
    unit = np.column_stack((np.cos(angles), np.sin(angles)))
    at = np.array((0.0, 0.42, 0.83, 0.91, 0.98, 1.02))
    radii = np.array((0.006, 0.004, 0.0027, 0.0038, 0.0056, 0.0006))
    if not detailed:
        radii *= 1.62
    centres = at[None, :, None] ** 1.5 * spread[:, None, None] * unit[:, None]
    centres += 0.08 * rng.random((full_count, 1, 1))[:count] * unit[:, None]
    phases = angles[:, None] + np.arange(3) * (2 * np.pi / 3)
    rings = np.stack((np.cos(phases), np.sin(phases)), axis=-1)
    xy = centres[:, :, None] + rings[:, None] * radii[None, :, None, None]
    z = np.broadcast_to(height[:, None, None] * at[None, :, None], (count, len(at), 3))
    points = np.concatenate((xy, z[..., None]), axis=-1).reshape(-1, 3)
    stations = np.arange(count * len(at) * 3).reshape(count, len(at), 3)
    bottom, top = stations[:, :-1], stations[:, 1:]
    side = np.roll(bottom, -1, axis=2)
    crown = np.roll(top, -1, axis=2)
    faces = np.stack(
        (np.stack((bottom, side, top), axis=-1), np.stack((side, crown, top), axis=-1)),
        axis=-2,
    )
    return {
        "restio culms": (points, faces[:, :3].reshape(-1, 3)),
        "restio spikelets": (points, faces[:, 3:].reshape(-1, 3)),
    }, np.linalg.norm(points[:, :2], axis=1).max()


def fynbos_sites(cover, surfaces, eye, seed, blocked):
    halo = REACH_M + SPACING_M
    support = rock_support(surfaces, eye, halo, blocked, materials=SOIL_MATERIALS)
    if support is None:
        return None
    height_at, domain = support
    candidates = list(tile_sites(
        cover.source, eye, halo, seed ^ 0x94E83, density=1.12, cell_size=5.0,
        footprint=domain,
    ))
    if not candidates:
        return None
    xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
    strength = habitat(cover, xy)
    active = marks[:, 2] < strength
    xy, marks, strength = (rows[active] for rows in (xy, marks, strength))
    if not len(xy):
        return None
    height = height_at(xy)
    east = height_at(xy + [0.45, 0])
    north = height_at(xy + [0, 0.45])
    grade = np.hypot(east - height, north - height) / 0.45
    patch = patch_cover(cover.source, xy, strength, grade, seed)
    permitted = np.isfinite(height) & (marks[:, 2] < patch)
    return xy[permitted], marks[permitted], height[permitted], domain


def fynbos_batches(cover, surfaces, eye, seed, blocked):
    sites = fynbos_sites(cover, surfaces, eye, seed, blocked)
    if sites is None:
        return
    xy, marks, height, domain = sites
    distance = np.linalg.norm(xy - eye, axis=1)
    patch = patch_density(cover.source, xy, seed ^ 0x41E, scale=0.72)
    selector = np.mod(marks[:, 1] * 23, 1)
    species = np.where(selector < 0.27 + 0.30 * patch, 2, np.where(selector > 0.77, 1, 0))
    variant = marks[:, 1] > 0.50
    scale = (0.66 + 0.91 * marks[:, 0] ** 0.72) * np.where(species == 2, 0.98, 1.22)
    detailed = distance < 24 * scale
    fade = 1 - smoothstep(np.clip((distance - 151) / (REACH_M - 151), 0, 1))
    keep = spaced_sites(xy, marks[:, 0], SPACING_M) & (np.mod(marks[:, 0] * 13, 1) < fade)
    clearance = shapely.distance(domain.boundary, shapely.points(xy))
    angles = 2 * np.pi * np.mod(marks[:, 0] * 17, 1)
    for form, name in enumerate(("fynbos heath shrub", "fynbos sclerophyll shrub", "fynbos restio")):
        for group in range(4):
            detail, varied = bool(group & 1), group >> 1
            active = keep & (species == form) & (detailed == detail) & (variant == varied)
            if not active.any():
                continue
            if form == 2:
                products, radius = restio(detail, varied)
                _, other_radius = restio(not detail, varied)
            else:
                products, radius = shrub(form == 1, detail, varied)
                _, other_radius = shrub(form == 1, not detail, varied)
            active &= clearance > scale * max(radius, other_radius) + 0.06
            if active.any():
                yield name, group, products, np.column_stack((
                    xy[active], height[active] - 0.015, angles[active], scale[active],
                ))
