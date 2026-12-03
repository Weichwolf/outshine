"""Size cohorts for moist Guinean forests, calibrated against Kakum plots."""

from dataclasses import replace
from functools import cache
from itertools import pairwise

import numpy as np
import shapely
from scipy.spatial import cKDTree

from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.vegetation.borneo_trees import borneo_plan
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.asplenium import africanum
from outshine.vegetation.woodland_shrubs import shrub_mesh, shrub_plan
from outshine.vegetation.woodland_sites import spaced_sites, woodland_footholds

GUINEAN_FORESTS = (11, 30)
GUINEAN_TREE = "guinean broadleaf"
BARK = f"{GUINEAN_TREE} bark"
HEIGHTS_M = (7.7, 13.4, 20.2, 25.8, 34.4)
CROWN_WIDTHS_M = (5.0, 7.3, 12.8, 15.4, 18.0)
SAPLING_REACH_M = 45.0
SAPLING_DENSITY_M2 = 1.50
SAPLING_SPACING_M = 0.68
SAPLING_LEAF_GROUPS = (0, 8, 32)
EPIPHYTIC_FERN_REACH_M = 24.0


def forest_evidence(cover, xy):
    lon, lat = cover.coordinates(xy)
    observed, region = cover.atlas.land_cells(lat, lon)
    return np.isin(region, GUINEAN_FORESTS) & (observed == 10)


def epiphytic_fern_evidence(cover, xy):
    lon, lat = cover.coordinates(xy)
    return cover.atlas.native_mask(lat, lon, africanum.TAXON_ID)


def saplings_available(cover, view_path):
    xy = np.atleast_2d(view_path)[:, :2]
    bounds = np.array([xy.min(axis=0) - SAPLING_REACH_M, xy.max(axis=0) + SAPLING_REACH_M])
    lon, lat = cover.coordinates(bounds)
    return cover.atlas.contains_ecoregions((lon[0], lat[0], lon[1], lat[1]), GUINEAN_FORESTS)


def guinean_forms(family, canopy):
    return np.where(canopy, 2 + np.searchsorted((0.60, 0.94), family), family >= 0.60)


def guinean_plan(form):
    """Use shade cohorts, tall canopy trees and occasional stout emergents."""
    base = borneo_plan(form)
    stem, limbs, twigs, sprays = base.levels
    stem = replace(
        stem,
        length=HEIGHTS_M[form],
        base_radius=(0.069, 0.132, 0.198, 0.292, 0.46)[form],
        bend=(0.08, 0.19, 0.056, 0.11, 0.062)[form],
    )
    # Overlapping shade and canopy crowns close the stand beneath the emergents.
    limbs = replace(
        limbs,
        branches=(8, 10, 11, 12, 12)[form],
        first=(0.28, 0.30, 0.36, 0.43, 0.62)[form],
        length=(2.55, 4.20, 8.20, 8.80, 8.95)[form],
        angle=(0.90, 1.17, 1.05, 0.96, 1.19)[form],
        angle_variation=0.38,
        azimuth_variation=0.83,
    )
    twigs = replace(
        twigs,
        length=twigs.length * (1.10, 1.12, 1.12, 1.10, 1.0)[form],
        upward_bias=0.24,
        angle_variation=0.41,
    )
    sprays = replace(sprays, branches=10, leaf_internode=0.028, leaf_sky_alignment=0.68)
    leaves = tuple(
        replace(blade, length=1.18 * blade.length, width=1.27 * blade.width)
        for blade in base.blades
    )
    return replace(
        base, seed=74071 + 43 * form, levels=(stem, limbs, twigs, sprays), blades=leaves
    )


@cache
def sapling_prototypes(form):
    plan = shrub_plan(True, form)
    stem, limbs, shoots = plan.levels
    stem = replace(stem, length=(1.45, 2.10, 2.94)[form], base_radius=(0.022, 0.028, 0.035)[form])
    limbs = replace(
        limbs, length=(0.52, 0.70, 0.92)[form], first=(0.29, 0.37, 0.43)[form],
        angle=(1.04, 0.93, 1.12)[form], angle_variation=0.28,
    )
    plan = replace(plan, seed=74183 + 31 * form, levels=(stem, limbs, shoots))
    return tuple(
        shrub_mesh(
            plan, "shrub wood", "sapling leaves", leaf_group=group,
            wood_orders=2 if group else None,
        )
        for group in SAPLING_LEAF_GROUPS
    )


def distance_to_view_path(points, view_path):
    """Measure the closest approach to the sampled camera path in metric 3D."""
    nearest = np.square(points - view_path[0]).sum(axis=1)
    for start, end in pairwise(view_path):
        segment = end - start
        length_squared = segment @ segment
        if length_squared == 0:
            continue
        relative = points - start
        along = np.clip((relative @ segment) / length_squared, 0, 1)
        offset = relative - along[:, None] * segment
        np.minimum(nearest, np.square(offset).sum(axis=1), out=nearest)
    return np.sqrt(nearest)


def sapling_batches(mesh, source, domain, view_path, seed, evidence, *, mature):
    """Place shaded sapling patches on exposed forest floor between adult stems."""
    if domain is None or domain.is_empty:
        return
    view_path = np.atleast_2d(view_path)
    radius = SAPLING_REACH_M + SAPLING_SPACING_M
    centre = view_path[0, :2]
    footprint = domain
    if len(view_path) > 1:
        corridor = shapely.LineString(view_path[:, :2]).buffer(radius)
        footprint = domain.intersection(corridor)
        if footprint.is_empty:
            return
        lower, upper = np.asarray(footprint.bounds).reshape(2, 2)
        centre = (lower + upper) / 2
        radius = np.linalg.norm(upper - centre)
    candidates = list(tile_sites(
        source, centre, radius, seed ^ 0x68D2,
        density=SAPLING_DENSITY_M2, cell_size=4, footprint=footprint,
    ))
    if not candidates:
        return
    xy, marks = (np.concatenate(columns) for columns in zip(*candidates, strict=True))
    suitable = evidence(xy) & woodland_footholds(source, xy, seed)
    if len(mature):
        distance, _ = cKDTree(mature).query(xy, distance_upper_bound=1.15)
        suitable &= distance >= 1.15
    patch = patch_density(source, xy, seed ^ 0x261B, scale=1.35)
    selected = suitable & (marks[:, 2] < 0.33 + 0.65 * patch)
    xy, marks = xy[selected], marks[selected]
    if not len(xy):
        return
    spaced = spaced_sites(xy, marks[:, 0], SAPLING_SPACING_M)
    xy, marks = xy[spaced], marks[spaced]
    ground = indexed_surface_elevations(mesh)(xy)
    rooted = np.isfinite(ground)
    xy, marks, ground = xy[rooted], marks[rooted], ground[rooted]
    if not len(xy):
        return
    anchors = np.column_stack((xy, ground - 0.025))
    distance = distance_to_view_path(anchors, view_path)
    fade = np.clip((SAPLING_REACH_M - distance) / 10.0, 0, 1)
    visible = patch_density(source, xy, seed ^ 0x4541, scale=0.13) < fade
    clearance = shapely.distance(domain.boundary, shapely.points(xy))
    forms = np.searchsorted((0.46, 0.83), marks[:, 0])
    scale = 0.79 + 0.45 * marks[:, 1]
    angle = 2 * np.pi * np.mod(17 * marks[:, 0], 1)
    lods = np.searchsorted((11.0, 24.0), distance)
    for form in np.unique(forms[visible]):
        variants = sapling_prototypes(int(form))
        radius = max(reach for _, reach in variants)
        near = visible & (forms == form) & (clearance > radius * scale)
        for lod, (parts, _) in enumerate(variants):
            keep = near & (lods == lod)
            if keep.any():
                poses = np.column_stack((anchors[keep], angle[keep], scale[keep]))
                yield "guinean sapling", len(variants) * int(form) + lod, parts, poses
