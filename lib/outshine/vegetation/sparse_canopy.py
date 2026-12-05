"""Fit scattered trees to connected positive returns in a canopy height survey."""

from collections import defaultdict
from functools import cache

import numpy as np
import shapely
from scipy.ndimage import distance_transform_edt, find_objects, label, maximum_filter
from scipy.spatial import cKDTree

from outshine.terrain.ground_surface import SOIL_MATERIALS, ground_heights
from outshine.vegetation import NeedledPlant
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.plants.pinus import jeffreyi
from outshine.vegetation.plants.sideroxylon import spinosum
from outshine.vegetation.woodland import CONIFERS, geometry
from outshine.vegetation.woodland_stem import lean_tree

SPARSE_TREE_RECIPES = {recipe.TAXON_ID: recipe for recipe in (spinosum, jeffreyi)}
CONNECTIVITY = np.ones((3, 3), dtype=bool)
MIN_PATCH_M2 = 8.0
SPLIT_PATCH_M2 = 130.0
CROWN_SEPARATION_M = 5.6
WIDTH_STEPS = np.arange(0.55, 2.51, 0.15)
LOD_STEPS = (2, 8, 32, 128)
REGIONAL_STEPS = (4096, 2048, 1024, 512, 128)
STEPS = (*LOD_STEPS, *REGIONAL_STEPS[:-1])
REGIONAL_SOIL = ("regional soil", "regional wood", "grass", "meadow", "scrub")
MIN_REGIONAL_CROWN_PIXELS = 1.25
OBSERVED_CROWN_CONFIDENCE = 0.43


def survey_replaces_tree(survey, source, domain, xy):
    inside = shapely.contains_xy(domain, *xy.T)
    if inside.any():
        sites = xy[inside]
        confidence, _ = survey.sample(source, sites)
        inside[inside] = (confidence >= OBSERVED_CROWN_CONFIDENCE) | survey.openings(source, sites)
    return inside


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
    peak_labels = plateaus[peaks]
    for index in range(1, count + 1):
        plateau = peak_pixels[peak_labels == index]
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
    assignment = cKDTree(np.asarray(separated) * pitch).query(pixels * pitch)[1]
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
    plant = recipe.plan(form)
    conifer = isinstance(plant, NeedledPlant)
    wood = plant.wood if conifer else plant
    simple_stem = step >= 512
    products = geometry(
        plant, step, has_stem=not simple_stem,
        species=recipe.SPECIES, leaf_area_ratio=recipe.LEAF_AREA_RATIO,
    )
    if simple_stem:
        axis = wood.axis(())
        bark = axis_mesh(axis.length, axis.bend, *wood.radii(()), 3, 6)
        rooted = lean_tree(wood, bark["vertices"] @ axis.frame.T + axis.origin, oak=False)
        products.add(recipe.BARK, rooted, bark["faces"])
    meshes = {
        recipe.BARK: tuple(map(np.asarray, products[recipe.BARK])),
        recipe.LEAVES: tuple(map(np.asarray, products[recipe.LEAVES if conifer else "foliage"])),
    }
    vertices = np.concatenate([part[0] for part in meshes.values()])
    radius = np.linalg.norm(vertices[:, :2], axis=1).max()
    crown_radius = radius
    if conifer:
        # The survey diameter describes crown area. Keep the outer radius for clearances.
        outline = shapely.MultiPoint(meshes[recipe.LEAVES][0][:, :2]).convex_hull
        crown_radius = np.sqrt(outline.area / np.pi)
    return meshes, radius, vertices[:, 2].max(), crown_radius


@cache
def _width_variant(taxon, form, step, width_index):
    meshes, radius, height, _ = _prototype(taxon, form, step)
    width = WIDTH_STEPS[width_index]
    scale = (width, width, 1)
    if step >= 512 or SPARSE_TREE_RECIPES[taxon].SPECIES in CONIFERS:
        _, reference_radius, reference_height, _ = _prototype(taxon, form, 32)
        scale = (width * reference_radius / radius,) * 2 + (reference_height / height,)
    return {
        material: (vertices * scale, faces)
        for material, (vertices, faces) in meshes.items()
    }


def sparse_tree_variant(taxon, group):
    model, width_index = divmod(group, len(WIDTH_STEPS))
    form, step_index = divmod(model, len(STEPS))
    return _width_variant(taxon, form, STEPS[step_index], width_index)


def _placements(taxon, xy, marks, ground, clearance, steps):
    batches = defaultdict(list)
    recipe = SPARSE_TREE_RECIPES[taxon]
    for point, (row, column, height, diameter), z, free, step in zip(
        xy, marks, ground, clearance, steps, strict=True,
    ):
        mark = int(row) * 73856093 ^ int(column) * 19349663
        form = mark % recipe.FORM_COUNT
        _, radius, model_height, crown_radius = _prototype(taxon, form, 32)
        scale = height / model_height
        width = min(diameter * 0.5 / crown_radius, (free - 0.075) / radius) / scale
        width_index = np.searchsorted(WIDTH_STEPS, width, side="right") - 1
        if width_index < 0:
            continue
        group = (form * len(STEPS) + STEPS.index(step)) * len(WIDTH_STEPS) + int(width_index)
        angle = 2 * np.pi * ((mark >> 4) % 1021) / 1021
        batches[group].append((*point, z - 0.026, angle, scale))
    for group, plants in sorted(batches.items()):
        yield group, np.asarray(plants)


def sparse_coordinates(survey, source):
    if survey is None or survey.sparse_tree is None or not len(survey.crowns):
        return np.empty((0, 2))
    return (survey.crown_lonlat - (source.lon, source.lat)) * source.metres


def sparse_trees(survey, source, domain, cover, surfaces, eye, reach, eye_route):
    xy = sparse_coordinates(survey, source)
    if not len(xy):
        return
    inside = np.max(abs(xy), axis=1) < reach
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
    taxon = survey.sparse_tree
    for group, plants in _placements(taxon, xy, marks, ground, clearance, np.take(LOD_STEPS, lods)):
        yield "surveyed sparse trees", group, sparse_tree_variant(taxon, group), plants


def regional_sparse_crowns(taxon, xy, marks, products, domain, reservations, focal):
    """Root observed sparse crowns on the same regional triangles used for shading."""
    if not len(xy) or domain.is_empty:
        return
    covered = shapely.contains_xy(domain, *xy.T)
    distance = np.maximum(1.0, np.linalg.norm(xy, axis=1))
    pixels = focal * np.maximum(marks[:, 2], marks[:, 3]) / distance
    keep = covered & (pixels >= MIN_REGIONAL_CROWN_PIXELS)
    if not keep.any():
        return
    xy, marks, pixels = xy[keep], marks[keep], pixels[keep]
    ground = ground_heights([(v, f) for name, v, f in products if name in REGIONAL_SOIL], xy)
    keep = np.isfinite(ground)
    if not keep.any():
        return
    xy, marks, pixels, ground = xy[keep], marks[keep], pixels[keep], ground[keep]
    points = shapely.points(xy)
    clearance = shapely.distance(points, domain.boundary)
    if not reservations.is_empty:
        clearance = np.minimum(clearance, shapely.distance(points, reservations))
    steps = np.take(REGIONAL_STEPS, np.searchsorted((3.5, 6.0, 11.0, 22.0), pixels))
    for group, plants in _placements(taxon, xy, marks, ground, clearance, steps):
        yield (taxon, group), plants
