"""Low saxaul and white broom on mapped sands of the Wadi Rum habitat."""

from functools import cache

import numpy as np
import shapely

from outshine.vegetation import AxisLevel, PlantPlan
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.world.mesh import Meshes

SAXAUL_TAXON = "outshine:taxon:wcvp:2838918"
RETAMA_TAXON = "outshine:taxon:wcvp:2419228"
SAXAUL_PROFILE = "wadi-white-saxaul-1"
RETAMA_PROFILE = "wadi-white-broom-1"


def stem_crown(seed, levels, bark, shoots, detailed):
    plan = PlantPlan(seed, levels, ())
    rows = plan.tables(sum(plan.axis_counts), 0)
    orders = (rows["axis_paths"] >= 0).sum(axis=1)
    wood_samples, shoot_samples = ((5, 6), (3, 4)) if detailed else ((3, 4), (2, 3))
    meshes = Meshes()
    for origin, frame, length, bend, radii, order in zip(
        rows["axis_origins"],
        rows["axis_frames"],
        rows["axis_lengths"],
        rows["axis_bends"],
        rows["axis_radii"],
        orders,
        strict=True,
    ):
        woody = order < 2
        segments, sides = wood_samples if woody else shoot_samples
        part = axis_mesh(length, bend, *radii, segments, sides)
        vertices = part["vertices"] @ frame.T + origin
        meshes.add(bark if woody else shoots, vertices, part["faces"])
    products = {
        name: (np.asarray(vertices, dtype="f4"), np.asarray(faces, dtype="i4"))
        for name, (vertices, faces) in meshes.items()
    }
    radius = max(
        np.linalg.norm(xyz[:, :2], axis=1).max() for xyz, _ in products.values()
    )
    return products, float(radius)


@cache
def white_saxaul(variant, detailed):
    growth = (0.80, 1.0, 1.16, 0.92)[variant]
    root = AxisLevel(1, (0.13, 0.22, 0.31, 0.15)[variant], 0.033, 0.009, bend=0.46)
    limbs = AxisLevel(
        8,
        0.66 * growth,
        0.012,
        0.0024,
        radius_parent_ratio=0.73,
        first=0.16,
        last=0.90,
        angle=(1.46, 1.31, 0.94, 1.53)[variant],
        angle_tip=(1.03, 0.92, 0.61, 1.12)[variant],
        azimuth_variation=0.65,
        bend=0.25,
        upward_bias=0.08,
        length_shape="rounded",
    )
    green = AxisLevel(
        10,
        0.29 * growth,
        0.0034,
        0.00095,
        radius_parent_ratio=0.77,
        first=0.28,
        last=0.97,
        angle=0.81,
        bend=-0.30,
        tip_scale=0.70,
    )
    tips = AxisLevel(
        9 if detailed else 2,
        0.17 * growth,
        0.0011 if detailed else 0.0016,
        0.00042 if detailed else 0.00078,
        radius_parent_ratio=0.78,
        first=0.26,
        last=0.96,
        angle=0.69,
        bend=-0.62,
    )
    return stem_crown(
        24731 + 47 * variant,
        (root, limbs, green, tips),
        "saxaul bark",
        "saxaul shoots",
        detailed,
    )


@cache
def white_broom(variant, detailed):
    growth = (0.88, 1.04, 0.79, 1.15)[variant]
    root = AxisLevel(1, 0.12 * growth, 0.028, 0.009, bend=0.19)
    limbs = AxisLevel(
        12,
        0.75 * growth,
        0.009,
        0.0022,
        radius_parent_ratio=0.74,
        first=0.11,
        last=0.81,
        angle=(1.32, 1.14, 1.44, 0.98)[variant],
        angle_tip=0.79,
        azimuth_variation=0.51,
        upward_bias=0.09,
        bend=0.46,
        length_shape="rounded",
        tip_scale=0.72,
    )
    sprays = AxisLevel(
        9,
        0.40 * growth,
        0.0028,
        0.00063,
        radius_parent_ratio=0.77,
        first=0.28,
        last=0.96,
        angle=0.61,
        bend=-0.46,
        bend_variation=0.23,
        length_shape="rounded",
        tip_scale=0.74,
    )
    tips = AxisLevel(
        7 if detailed else 2,
        0.22 * growth,
        0.00085 if detailed else 0.00125,
        0.00034 if detailed else 0.00068,
        radius_parent_ratio=0.80,
        first=0.31,
        last=0.95,
        angle=0.50,
        bend=-0.59,
    )
    return stem_crown(
        51677 + 59 * variant,
        (root, limbs, sprays, tips),
        "retama bark",
        "retama shoots",
        detailed,
    )


WADI_SHRUBS = (
    ObservedPlant(
        SAXAUL_TAXON,
        SAXAUL_PROFILE,
        frozenset(),
        white_saxaul,
        reach=143,
        spacing=2.0,
        candidates_m2=0.068,
        patch_m=3.45,
        fine_reach=25,
        salt=0xBF8C,
        scale=(0.34, 1.15),
        burial_m=0.029,
    ),
    ObservedPlant(
        RETAMA_TAXON,
        RETAMA_PROFILE,
        frozenset(),
        white_broom,
        reach=124,
        spacing=2.3,
        candidates_m2=0.028,
        patch_m=4.8,
        fine_reach=25,
        salt=0xA869,
        scale=(0.31, 0.95),
        burial_m=0.027,
    ),
)


def sand_candidates(cover, sand, plant, eye, halo, seed):
    for xy, marks in tile_sites(
        cover.source, eye, halo, seed, density=plant.candidates_m2, cell_size=8
    ):
        inside = shapely.contains_xy(sand, *xy.T)
        xy, marks = xy[inside], marks[inside]
        if not len(xy):
            continue
        lon, lat = cover.coordinates(xy)
        land, _ = cover.land_cells(xy, include_sand=True)
        native = cover.atlas.native_mask(lat, lon, plant.taxon)
        patch = patch_density(cover.source, xy, seed ^ 0x380F, scale=plant.patch_m)
        probe = np.array(((2.5, 0), (-2.5, 0), (0, 2.5), (0, -2.5)))
        east, west, north, south = (
            cover.source.height((xy[:, None] + probe).reshape(-1, 2)).reshape(-1, 4).T
        )
        slope = np.hypot(east - west, north - south) / 5
        keep = native & np.isin(land, (20, 30, 60)) & (slope < 0.38)
        keep &= marks[:, 2] < 0.055 + 0.73 * patch**2.5
        if keep.any():
            yield xy[keep], marks[keep]


def wadi_shrubs(cover, surfaces, sand, eye, seed):
    if sand is None or sand.is_empty:
        return
    occupied = shapely.union_all(
        [
            geometry
            for name, geometry in cover.overrides
            if name
            in {"bare rock", "scree", "settlement", "water", "wetland", "wood", "ice"}
        ]
    )
    habitat = sand.difference(occupied)
    for plant in WADI_SHRUBS:
        if plant.taxon not in cover.atlas.species.records:
            continue
        halo = plant.reach + plant.spacing
        if not shapely.dwithin(habitat, shapely.Point(eye), halo):
            continue
        candidates = list(
            sand_candidates(cover, habitat, plant, eye, halo, seed ^ plant.salt)
        )
        if candidates:
            xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
            yield from rooted_woody_batches(
                cover,
                plant,
                surfaces,
                eye,
                halo,
                xy,
                marks,
                habitat=habitat,
                minimum_fit=0.65,
            )
