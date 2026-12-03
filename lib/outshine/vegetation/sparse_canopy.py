"""Fit scattered trees to connected positive returns in a canopy height survey."""

from collections import defaultdict
from functools import cache

import numpy as np
import shapely
from scipy.ndimage import distance_transform_edt, find_objects, label, maximum_filter
from scipy.spatial.distance import cdist

from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.plants.sideroxylon import spinosum
from outshine.vegetation.woodland import geometry

SPARSE_TREE_RECIPES = {spinosum.TAXON_ID: spinosum}
CONNECTIVITY = np.ones((3, 3), dtype=bool)
MIN_PATCH_M2 = 8.0
SPLIT_PATCH_M2 = 130.0
CROWN_SEPARATION_M = 5.6
WIDTH_STEPS = np.arange(0.55, 2.51, 0.15)
LOD_STEPS = (2, 8, 32, 128)


def _crown_groups(component, pitch, area):
    pixels = np.argwhere(component)
    if len(pixels) * area < SPLIT_PATCH_M2:
        yield pixels
        return
    interior = distance_transform_edt(np.pad(component, 1), sampling=pitch)[1:-1, 1:-1]
    size = 2 * np.ceil(CROWN_SEPARATION_M / (2 * pitch)).astype(int) + 1
    peaks = (interior >= 2.5) & (interior == maximum_filter(interior, size=size))
    plateaus, count = label(peaks, structure=CONNECTIVITY)
    peak_pixels = np.argwhere(peaks)
    seeds = []
    for index in range(1, count + 1):
        plateau = peak_pixels[plateaus[peaks] == index]
        nearest = np.argmin(np.linalg.norm((plateau - plateau.mean(axis=0)) * pitch, axis=1))
        seeds.append(plateau[nearest])
    seeds.sort(key=lambda pixel: (-interior[tuple(pixel)], *pixel))
    separated = []
    for pixel in seeds:
        if all(np.linalg.norm((pixel - prior) * pitch) >= CROWN_SEPARATION_M for prior in separated):
            separated.append(pixel)
    if len(separated) <= 1:
        yield pixels
        return
    assignment = np.argmin(cdist(pixels * pitch, np.asarray(separated) * pitch), axis=1)
    for index in range(len(separated)):
        yield pixels[assignment == index]


def crown_sites(heights, pitch, minimum_return, height_band):
    """Return raster rows, columns, upper heights and equivalent crown diameters."""
    pitch = np.asarray(pitch)
    cell_area = pitch.prod()
    low, high = height_band
    supported = (heights >= minimum_return) & (heights <= high)
    groups, _ = label(supported, structure=CONNECTIVITY)
    sites = []
    for index, region in enumerate(find_objects(groups), 1):
        if any(part.start == 0 or part.stop == extent for part, extent in zip(region, heights.shape)):
            continue
        local_heights = heights[region]
        for pixels in _crown_groups(groups[region] == index, pitch, cell_area):
            area = len(pixels) * cell_area
            if area < MIN_PATCH_M2:
                continue
            returns = local_heights[tuple(pixels.T)]
            height = np.percentile(returns, 90)
            if height < low:
                continue
            centre = np.average(pixels, axis=0, weights=returns)
            row, column = pixels[np.argmin(np.linalg.norm((pixels - centre) * pitch, axis=1))]
            sites.append(
                (row + region[0].start, column + region[1].start, height, 2 * np.sqrt(area / np.pi))
            )
    return np.asarray(sorted(sites)).reshape(-1, 4)


@cache
def _prototype(taxon, form, step):
    recipe = SPARSE_TREE_RECIPES[taxon]
    products = geometry(
        recipe.plan(form), step, has_stem=True,
        species=recipe.SPECIES, leaf_area_ratio=recipe.LEAF_AREA_RATIO,
    )
    meshes = {
        recipe.BARK: tuple(map(np.asarray, products[recipe.BARK])),
        recipe.LEAVES: tuple(map(np.asarray, products["foliage"])),
    }
    vertices = np.concatenate([part[0] for part in meshes.values()])
    return meshes, np.linalg.norm(vertices[:, :2], axis=1).max(), vertices[:, 2].max()


@cache
def _width_variant(taxon, form, step, width_index):
    meshes, _, _ = _prototype(taxon, form, step)
    width = WIDTH_STEPS[width_index]
    return {
        material: (vertices * (width, width, 1), faces)
        for material, (vertices, faces) in meshes.items()
    }


def sparse_trees(survey, source, domain, cover, surfaces, eye, reach, eye_route):
    if not len(survey.crowns):
        return
    origin = np.array((source.lon, source.lat))
    xy = (survey.crown_lonlat - origin) * source.metres
    inside = np.linalg.norm(xy, axis=1) < reach
    rooted = rooted_open_sites(
        cover, surfaces, np.zeros(2), reach, xy[inside], survey.crowns[inside],
        materials=SOIL_MATERIALS, habitat=domain,
    )
    if rooted is None:
        return
    xy, marks, ground, clearance = rooted
    distance = (
        np.linalg.norm(xy - eye, axis=1)
        if eye_route is None
        else shapely.distance(shapely.points(xy), eye_route)
    )
    lods = np.searchsorted((16.0, 28.0, 86.0), distance, side="right")
    batches = defaultdict(list)
    for point, (row, column, height, diameter), z, free, lod in zip(
        xy, marks, ground, clearance, lods, strict=True,
    ):
        mark = int(row) * 73856093 ^ int(column) * 19349663
        form = mark % SPARSE_TREE_RECIPES[survey.sparse_tree].FORM_COUNT
        _, radius, model_height = _prototype(survey.sparse_tree, form, 32)
        scale = height / model_height
        width = min(diameter * 0.5, free - 0.075) / (radius * scale)
        width_index = np.searchsorted(WIDTH_STEPS, width, side="right") - 1
        if width_index < 0:
            continue
        step = LOD_STEPS[lod]
        angle = 2 * np.pi * ((mark >> 4) % 1021) / 1021
        batches[form, step, width_index].append((*point, z - 0.026, angle, scale))
    for (form, step, width_index), plants in sorted(batches.items()):
        variant = (form * len(LOD_STEPS) + LOD_STEPS.index(step)) * len(WIDTH_STEPS) + width_index
        meshes = _width_variant(survey.sparse_tree, form, step, width_index)
        yield "surveyed sparse trees", variant, meshes, np.asarray(plants)
