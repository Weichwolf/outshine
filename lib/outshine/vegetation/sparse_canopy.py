"""Scatter sparse woodland on eligible ground and compare observed crown footprints."""

from collections import defaultdict
from functools import cache
from typing import NamedTuple

import numpy as np
import shapely
from scipy.ndimage import distance_transform_edt, find_objects, label, maximum_filter
from scipy.spatial import cKDTree

from outshine.geometry.geodesy import ecef
from outshine.materials.palette import SURFACES
from outshine.sources.tiles import covering_tiles
from outshine.terrain.ground_surface import SOIL_MATERIALS, ground_heights
from outshine.vegetation import NeedledPlant
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.open_cover import rooted_open_sites
from outshine.vegetation.plant_sites import tile_sites
from outshine.vegetation.plants.pinus import jeffreyi
from outshine.vegetation.plants.sideroxylon import spinosum
from outshine.vegetation.woodland import geometry
from outshine.vegetation.woodland_habitat import earth_pattern
from outshine.vegetation.woodland_sites import spaced_sites
from outshine.vegetation.woodland_stem import lean_tree
from outshine.water.shore_grade import smoothstep

SPARSE_TREE_RECIPES = {recipe.TAXON_ID: recipe for recipe in (spinosum, jeffreyi)}
CONNECTIVITY = np.ones((3, 3), dtype=bool)
MIN_PATCH_M2 = 8.0
SPLIT_PATCH_M2 = 130.0
CROWN_SEPARATION_M = 5.6
WIDTH_STEPS = np.arange(0.55, 2.51, 0.15)
LOD_STEPS = (2, 8, 32, 128)
REGIONAL_STEPS = (4096, 2048, 1024, 512, 128)
STEPS = (2, 4, 8, 16, 32, 128, *REGIONAL_STEPS[:-1])
REGIONAL_SOIL = ("regional soil", "regional wood", "grass", "meadow", "scrub")
OBSERVED_CROWN_CONFIDENCE = 0.43
SITE_REACH_M = 2400.0
HALO_M = 14.0
SLOPE_OFFSETS = 18 * np.array(((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)))


class SparseProfile(NamedTuple):
    taxon: str
    longitude: tuple[float, float, float, float]
    latitude: tuple[float, float, float, float]
    elevation: tuple[float, float, float, float]
    annual_balance: tuple[float, float, float, float]
    warmth: tuple[float, float, float, float]
    height: tuple[float, float]
    crown_width_ratio: tuple[float, float]
    crown_fill: float
    density: float
    spacing: float


SPARSE_PROFILES = (
    SparseProfile(
        taxon=spinosum.TAXON_ID,
        longitude=(-11.7, -10.1, -8.5, -7.1),
        latitude=(28.3, 29.2, 31.7, 32.6),
        elevation=(-70, 0, 750, 1550),
        annual_balance=(0.065, 0.11, 0.31, 0.46),
        warmth=(18, 23, 30, 36),
        height=(3.0, 7.6),
        crown_width_ratio=(1.28, 2.10),
        crown_fill=0.366,
        density=0.008,
        spacing=5.6,
    ),
    SparseProfile(
        taxon=jeffreyi.TAXON_ID,
        longitude=(-123.9, -121.2, -119.0, -116.0),
        latitude=(30, 34, 41.1, 43.3),
        elevation=(1250, 1750, 2450, 3050),
        annual_balance=(0.15, 0.24, 0.48, 0.68),
        warmth=(13, 18, 27, 33),
        height=(9.0, 21.5),
        crown_width_ratio=(0.48, 0.65),
        crown_fill=0.657,
        density=0.010,
        spacing=6.8,
    ),
)


class SparseSites(NamedTuple):
    taxon: str
    xy: np.ndarray
    marks: np.ndarray


def _band(value, bounds):
    low, start, end, high = bounds
    return smoothstep(np.clip((value - low) / (start - low), 0, 1)) * (
        1 - smoothstep(np.clip((value - end) / (high - end), 0, 1))
    )


def sparse_profiles(source):
    """Select profiles whose authored domain intersects the placement query."""
    lon_halo, lat_halo = (SITE_REACH_M + HALO_M) / source.metres
    return tuple(
        profile for profile in SPARSE_PROFILES
        if profile.longitude[0] - lon_halo < source.lon < profile.longitude[-1] + lon_halo
        and profile.latitude[0] - lat_halo < source.lat < profile.latitude[-1] + lat_halo
    )


def _establishment(profile, dem, climate, seed, lon, lat):
    native = _band(lon, profile.longitude) * _band(lat, profile.latitude)
    east = 111319.49 * np.maximum(0.05, np.cos(np.deg2rad(lat)))
    probe_lon = lon[:, None] + SLOPE_OFFSETS[:, 0] / east[:, None]
    probe_lat = lat[:, None] + SLOPE_OFFSETS[:, 1] / 111132.0
    heights, _ = dem.sample_with_zoom(probe_lat, probe_lon, allow_missing=True)
    elevation = heights[:, 0]
    grade = np.hypot(heights[:, 2] - heights[:, 1], heights[:, 4] - heights[:, 3]) / 36
    normals = climate.sample(lat, lon, 7)
    habitat = (
        native * _band(elevation, profile.elevation) * _band(normals.annual_balance, profile.annual_balance)
        * _band(normals.warmest_temperature, profile.warmth)
        * (1 - smoothstep(np.clip((grade - 0.36) / 0.48, 0, 1)))
    )
    patches = earth_pattern(ecef(lat, lon, 0), seed ^ 0xBB65, 105.0)
    return np.where(np.isfinite(habitat), habitat * (0.09 + 0.74 * patches**1.7), 0), elevation


def _crown_dimensions(profile, maturity, spread):
    height = profile.height[0] + (profile.height[1] - profile.height[0]) * maturity**0.85
    return height, height * np.interp(spread, (0, 1), profile.crown_width_ratio)


def _resolved_share(distance, source_range, size, focal):
    pixels = focal * size / np.maximum(1.0, distance)
    identifiable = smoothstep(np.clip((pixels - 0.55) / 2.25, 0, 1))
    within_plan = smoothstep(np.clip((SITE_REACH_M - source_range) / (0.28 * SITE_REACH_M), 0, 1))
    return identifiable * within_plan


def sparse_woodland_optics(source, dem, climate, seed, profiles, eye, focal, local_radius, xy):
    """Premultiplied reflectance, roughness and coverage of unresolved sparse crowns."""
    lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
    source_range = np.linalg.norm(xy, axis=1)
    distance = np.linalg.norm(xy - eye[:2], axis=1)
    result = np.zeros((len(xy), 5), dtype=np.float32)
    ranks = (np.arange(4) + 0.5) / 4
    maturity, spread = [field.ravel() for field in np.meshgrid(ranks, ranks)]
    for profile in profiles:
        selected = (
            (lon > profile.longitude[0]) & (lon < profile.longitude[-1])
            & (lat > profile.latitude[0]) & (lat < profile.latitude[-1])
            & (np.max(np.abs(xy), axis=1) > local_radius)
        )
        if not selected.any():
            continue
        establishment, elevation = _establishment(profile, dem, climate, seed, lon[selected], lat[selected])
        raw = establishment * profile.density
        spacing_area = np.pi * profile.spacing**2
        density = -np.expm1(-raw * spacing_area) / spacing_area
        height, width = _crown_dimensions(profile, maturity, spread)
        unresolved = 1 - _resolved_share(
            np.hypot(distance[selected, None], eye[2] + source.datum - elevation[:, None] - 0.65 * height),
            source_range[selected, None], np.maximum(height, width), focal,
        )
        # Fill is the union of projected leaf triangles relative to the crown disk.
        mean_area = unresolved @ (profile.crown_fill * np.pi * (width * 0.5)**2 / width.size)
        alpha = -np.expm1(-density * np.nan_to_num(mean_area))
        colour, roughness = SURFACES[SPARSE_TREE_RECIPES[profile.taxon].LEAVES]
        result[selected] = (
            result[selected] * (1 - alpha[:, None])
            + alpha[:, None] * np.asarray((*colour, roughness, 1))
        )
    return result


def procedural_sparse_sites(source, dem, climate, seed, profiles, reservations):
    """Plan stable roots and crown sizes from terrain, climate and fitted reservations."""
    reach = SITE_REACH_M + HALO_M
    origin = np.array([source.lon, source.lat])
    tiles = covering_tiles(source.lat, source.lon, reach, 14)
    for profile in profiles:
        candidates = list(tile_sites(
            source, np.zeros(2), reach, seed ^ 0x721B, density=profile.density,
            cell_size=16, tiles=tiles,
        ))
        if not candidates:
            continue
        xy, marks = (np.concatenate(parts) for parts in zip(*candidates, strict=True))
        lon, lat = (origin + xy / source.metres).T
        native = _band(lon, profile.longitude) * _band(lat, profile.latitude)
        inside = native > 0
        xy, marks, lon, lat = (field[inside] for field in (xy, marks, lon, lat))
        if not len(xy):
            continue
        establishment, _ = _establishment(profile, dem, climate, seed, lon, lat)
        height, width = _crown_dimensions(profile, marks[:, 1], np.remainder(17 * marks[:, 0], 1))
        keep = marks[:, 2] < establishment
        if not reservations.is_empty:
            keep[keep] = ~shapely.dwithin(reservations, shapely.points(xy[keep]), width[keep] / 2 + 0.7)
        xy, marks, height, width = (field[keep] for field in (xy, marks, height, width))
        if not len(xy):
            continue
        stand = spaced_sites(xy, marks[:, 0], profile.spacing)
        keep = stand & (np.linalg.norm(xy, axis=1) < SITE_REACH_M)
        if keep.any():
            random = marks[keep, :2]
            keys = np.floor(np.remainder(random * (31, 53), 1) * (1 << 24))
            yield SparseSites(profile.taxon, xy[keep], np.column_stack((keys, height[keep], width[keep])))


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


def _placements(taxon, xy, marks, ground, steps, *, focal, eyes):
    batches = defaultdict(list)
    recipe = SPARSE_TREE_RECIPES[taxon]
    foliage_step = getattr(recipe, "foliage_step", None)
    for point, (a, b, height, diameter), z, step in zip(xy, marks, ground, steps, strict=True):
        mark = int(a) * 73856093 ^ int(b) * 19349663
        form = mark % recipe.FORM_COUNT
        _, _, model_height, crown_radius = _prototype(taxon, form, 32)
        scale = height / model_height
        width = 0.5 * diameter / (crown_radius * scale)
        width_index = np.searchsorted(WIDTH_STEPS, width, side="right") - 1
        width_index = max(0, int(width_index))
        if foliage_step is not None and step < 512:
            horizontal = np.linalg.norm(eyes[:, :2] - point, axis=1)
            step = foliage_step(
                recipe.plan(form), scale, horizontal, eyes[:, 2] - z, focal,
                width_scale=WIDTH_STEPS[width_index],
            )
        group = (form * len(STEPS) + STEPS.index(step)) * len(WIDTH_STEPS) + width_index
        angle = 2 * np.pi * ((mark >> 4) % 1021) / 1021
        batches[group].append((*point, z - 0.026, angle, scale))
    for group, plants in sorted(batches.items()):
        yield group, np.asarray(plants)


def sparse_trees(sites, surfaces, eye, reach, eye_route, exclusion, *, focal, view_path=None):
    taxon, xy, marks = sites
    inside = np.max(abs(xy), axis=1) < reach
    if exclusion is not None:
        inside[inside] = ~shapely.intersects_xy(exclusion, *xy[inside].T)
    rooted = rooted_open_sites(
        None, surfaces, np.zeros(2), reach, xy[inside], marks[inside],
        materials=(*SOIL_MATERIALS, "scrub"), overhang=True,
    )
    if rooted is None:
        return
    xy, marks, ground, _ = rooted
    distance = (
        np.linalg.norm(xy - eye[:2], axis=1)
        if eye_route is None
        else shapely.distance(shapely.points(xy), eye_route)
    )
    lods = np.searchsorted((16.0, 28.0, 86.0), distance, side="right")
    eyes = np.asarray(eye)[None, :] if view_path is None else view_path
    for group, plants in _placements(
        taxon, xy, marks, ground, np.take(LOD_STEPS, lods), focal=focal, eyes=eyes,
    ):
        yield SPARSE_TREE_RECIPES[taxon].SPECIES, group, sparse_tree_variant(taxon, group), plants


def regional_sparse_crowns(taxon, xy, marks, products, focal, eye, *, view_path=None):
    """Root the same sparse stand plan on the regional surface triangles."""
    if not len(xy):
        return
    ground = ground_heights([(v, f) for name, v, f in products if name in REGIONAL_SOIL], xy)
    distance = np.hypot(np.linalg.norm(xy - eye[:2], axis=1), ground + 0.65 * marks[:, 2] - eye[2])
    size = np.maximum(marks[:, 2], marks[:, 3])
    pixels = focal * size / np.maximum(1.0, distance)
    rank = np.remainder(marks[:, 1] * 1627, 1 << 24) / (1 << 24)
    keep = np.isfinite(ground) & (rank < _resolved_share(distance, np.linalg.norm(xy, axis=1), size, focal))
    if not keep.any():
        return
    xy, marks, pixels, ground = xy[keep], marks[keep], pixels[keep], ground[keep]
    steps = np.take(REGIONAL_STEPS, np.searchsorted((3.5, 6.0, 11.0, 22.0), pixels))
    eyes = np.asarray(eye)[None, :] if view_path is None else view_path
    for group, plants in _placements(taxon, xy, marks, ground, steps, focal=focal, eyes=eyes):
        yield (taxon, group), plants
