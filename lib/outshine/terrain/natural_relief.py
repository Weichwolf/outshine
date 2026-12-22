"""World-anchored relief on fitted terrestrial supports."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import index_triangles
from outshine.geometry.mesh_cache import read_surface, store_surface
from outshine.materials.detail_coordinates import DetailFrame
from outshine.sources.elevation import Elevation, ElevationDetail
from outshine.terrain.bedrock_face import (
    ROCK_FACE_CONTACT_M,
    rock_face_exposure,
    rock_face_recess,
)
from outshine.terrain.cover_cache import cover_key
from outshine.terrain.exposure import TerrainExposure, land_cell_window
from outshine.terrain.ground_surface import ROUTE_MATERIALS
from outshine.terrain.lattice import axes, terrain_grid, terrain_height
from outshine.terrain.microrelief import (
    BEDROCK_SURFACE_RISE_M,
    FRACTURED_SURFACE_RISE_M,
    MAX_MICRORELIEF_M,
    exposed_bedrock_relief,
    fractured_terrain_relief,
    terrain_microrelief,
)
from outshine.terrain.surface_relief import lattice_coordinates, refine_surface_reliefs
from outshine.vegetation.atlas import DESERT_BIOME
from outshine.vegetation.eurasian_steppe import STEPPE_ECOREGIONS
from outshine.vegetation.open_cover import planting_surface
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import smoothstep

TARGET_ERROR_PIXELS = 0.75
CONTACT_CLEARANCE_M = 0.22
OPEN_GRASSLAND_BIOMES = (7, 8)
GRADE_REACH_M = 0.8
GRADE_BLEND_M = 0.35
GRADE_OFFSETS = GRADE_REACH_M * np.array([[[-1, 0], [1, 0]], [[0, -1], [0, 1]]])
FITTED_GROUND_SURFACES = (
    "ground", "grass", "meadow", "forest floor", "scrub", "sand", "scree", "bare rock", "wetland",
)
SOURCE_RELIEF_LIMIT_M = 0.35
SOURCE_RELIEF_ERROR_M = 0.03
SOURCE_RELIEF_CONTACT_M = 2.0
SOURCE_RELIEF_LEVELS = 2
MAX_NATIVE_RELIEF_LEVELS = 6
ROUGHNESS_GRID_M = 4.0
ROUGHNESS_PROBE_M = 3.0
ROUGHNESS_PROBES = ROUGHNESS_PROBE_M * np.array((
    (-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1),
))
GRANITE_ROLL_M = 0.20
GRANITE_RIB_M = 0.045


@dataclass(frozen=True, slots=True)
class TerrainRelief:
    reach_m: float
    grid_m: float
    level_error_m: tuple[float, ...]
    broad_m: float
    narrow_m: float
    contact_fade_m: float
    contact_variation_m: float = 0.0
    adaptive_levels: int = 0
    height_error_m: float | None = None
    retain_coarse: bool = False
    coarse_error_m: float | None = None
    coarse_levels: int = 1
    lod_residual_m: float | None = None


BEACH_RELIEF = TerrainRelief(42.0, 0.92, (0.012,), 0.15, 0.038, 1.6)
FOREST_RELIEF = TerrainRelief(
    46.0, 2.44, (), 0.19, 0.055, 1.2, adaptive_levels=4, height_error_m=0.006,
    retain_coarse=True, coarse_error_m=0.028,
)
DRY_RELIEF = TerrainRelief(
    44.0, 2.44, (), 0.27, 0.105, 1.05, 0.58, adaptive_levels=4,
    height_error_m=0.009,
    retain_coarse=True, coarse_error_m=0.022, coarse_levels=2, lod_residual_m=0.016,
)
SEDIMENTARY_RELIEF = TerrainRelief(
    105.0, 7.2, (0.04,), 0.55, 0.1, 4.5, adaptive_levels=3,
    height_error_m=0.035, retain_coarse=True, coarse_error_m=0.15,
)


def roughness_grid(source, radius):
    pitch, phase = lattice_coordinates(ROUGHNESS_GRID_M, DetailFrame.from_source(source))
    lower = phase + np.floor((-radius - phase) / pitch) * pitch - pitch
    x, y = (np.arange(start, radius + 2 * step, step) for start, step in zip(lower, pitch))
    return np.stack(np.meshgrid(x, y), axis=-1), lower, pitch


def terrain_roughness(source, radius):
    """Infer the presence of broken ground on a world-anchored grid."""
    points, lower, pitch = roughness_grid(source, radius)
    xy = points.reshape(-1, 2)
    centre = source.covered_height(xy)
    heights = source.covered_height(
        (xy[:, None] + ROUGHNESS_PROBES).reshape(-1, 2)
    ).reshape(-1, len(ROUGHNESS_PROBES))
    neighbours = heights[:, :4].reshape(-1, 2, 2)
    east, north = (neighbours.mean(axis=2) - centre[:, None]).T
    mixed = (heights[:, 4] - heights[:, 5] - heights[:, 6] + heights[:, 7]) / 8
    mean = (east + north) * 0.5
    spread = np.hypot((east - north) * 0.5, mixed)
    # The smaller absolute curvature stays low on smooth slopes and straight crests.
    bend = np.minimum(abs(mean - spread), abs(mean + spread))
    slopes = (neighbours[:, :, 1] - neighbours[:, :, 0]) / (2 * ROUGHNESS_PROBE_M)
    grade = np.linalg.norm(slopes, axis=1)
    weight = smoothstep(np.clip((bend - 0.10) / 0.48, 0, 1))
    weight *= smoothstep(np.clip((grade - 0.12) / 0.38, 0, 1))
    weights = np.nan_to_num(weight).reshape(points.shape[:2])
    return TerrainExposure(weights, lower, pitch) if weights.any() else None


def bedrock_exposure(source, radius, substrate):
    points, lower, pitch = roughness_grid(source, radius)
    lon, lat = (points.reshape(-1, 2) / source.metres + [source.lon, source.lat]).T
    rock = substrate.sample(lat, lon)[:, 0]
    weight = smoothstep(np.clip((rock - 0.36) / 0.44, 0, 1)).reshape(points.shape[:2])
    return TerrainExposure(weight, lower, pitch) if weight.any() else None


def _relief_key(source, radius, meshes, lattice, reserve, exclusion, levels, exposures):
    """Bind the fitted supports and sampled fields used by the displacement solver."""
    dem = getattr(source, "dem", None)
    if type(dem) is not Elevation or dem.detail is not None or getattr(source, "terrain_detail", None) is not None:
        return None
    if any(field is not None and type(field) is not TerrainExposure for field in exposures):
        return None
    # Revise when changing displacement, boundary handling or subdivision.
    recipe = (
        "fitted-relief-v3", radius, levels, SOURCE_RELIEF_ERROR_M, SOURCE_RELIEF_CONTACT_M,
        tuple(source.metres), source.datum, tuple(meshes), reserve is not None,
        tuple((tile, row["sha256"]) for tile, row in dem.receipts.items()),
        tuple(field is not None for field in exposures),
        None if exclusion is None else shapely.get_precision(exclusion),
    )
    inputs = [lattice]
    for mesh in meshes.values():
        inputs.extend(mesh)
    if reserve is not None:
        inputs.extend(reserve)
    if exclusion is not None:
        inputs.append(np.frombuffer(exclusion.wkb, dtype=np.uint8))
    for field in exposures:
        if field is not None:
            inputs.extend((field.weights, field.centre, field.pitch))
    return cover_key(source, recipe, inputs)


def resample_fitted_ground(local, source, radius, *, granite=None, substrate=None):
    """Recover DEM relief between fitted vertices while retaining the contact fit."""
    meshes = {name: local[name] for name in FITTED_GROUND_SURFACES if name in local}
    if not meshes:
        return meshes
    centre = np.zeros(2)
    detail = getattr(source, "terrain_detail", None)
    native_limit = getattr(detail, "max_native_relief_m", None)
    # The existing residual recovery is for survey rasters with a native grid.
    # Fine elevation tiles already blend into the coarse heights.
    has_native_coverage = not isinstance(detail, ElevationDetail) and (
        native_limit is not None or callable(getattr(detail, "coverage", None))
    )
    lattice = local.support.terrain_lattice
    if lattice is None:
        lattice = terrain_grid(source, radius)[0]
    else:
        lattice = np.column_stack((lattice[:, :2], source.covered_height(lattice[:, :2])))
    stride = max(np.diff(axis).max() for axis in axes(lattice))
    spacing = getattr(detail, "spacing", None)
    if has_native_coverage and spacing is not None:
        spacing = max(spacing)
        if 2 * spacing <= stride and native_limit is None:
            native_limit = min(2.5, max(SOURCE_RELIEF_LIMIT_M, 0.3 * stride))
    roughness = terrain_roughness(source, radius)
    bedrock = bedrock_exposure(source, radius, substrate) if substrate is not None else None
    face = (
        rock_face_exposure(source, (-radius, -radius, radius, radius), substrate)
        if bedrock is not None else None
    )
    synthetic_rise = SOURCE_RELIEF_LIMIT_M + MAX_MICRORELIEF_M
    if bedrock is not None:
        synthetic_rise += BEDROCK_SURFACE_RISE_M
    maximum_rise = max(synthetic_rise, native_limit or 0)
    if roughness is not None:
        maximum_rise += FRACTURED_SURFACE_RISE_M
    if granite is not None:
        maximum_rise += GRANITE_ROLL_M + GRANITE_RIB_M
    reserve, exclusion = relief_contacts(
        local, centre, radius, meshes, maximum_rise,
        exclusion=local.support.shore.protection.footprint,
    )
    levels = SOURCE_RELIEF_LEVELS
    if native_limit is not None and spacing is not None:
        # Two bisections halve the longest span of a regular terrain cell.
        levels = int(np.clip(
            2 * np.ceil(np.log2(stride / spacing)),
            SOURCE_RELIEF_LEVELS, MAX_NATIVE_RELIEF_LEVELS,
        ))
    if roughness is not None or bedrock is not None:
        levels = max(levels, 3)

    directory = getattr(source, "relief_cache", None)
    key = None
    if directory is not None:
        key = _relief_key(
            source, radius, meshes, lattice, reserve, exclusion, levels,
            (roughness, bedrock, face, granite),
        )
    if key is not None:
        cached = read_surface(directory, key)
        if cached is not None and [name for name, _, _ in cached] == list(meshes):
            return {name: (v, f) for name, v, f in cached}

    def displacement(points, contact_distance, _sample):
        xy = points[:, :2]
        clearance = contact_distance(xy, ROCK_FACE_CONTACT_M if face is not None else SOURCE_RELIEF_CONTACT_M)
        elevation = source.covered_height(xy)
        height = elevation - terrain_height(lattice, xy)
        height = np.where(np.isfinite(height), height, 0.0)
        coarse_relief = np.clip(height, -SOURCE_RELIEF_LIMIT_M, SOURCE_RELIEF_LIMIT_M)
        relief = coarse_relief + terrain_microrelief(source, xy)
        if bedrock is not None:
            weights = bedrock.sample(xy)
            active = weights > 0
            relief[active] += weights[active] * exposed_bedrock_relief(source, xy[active])
        if granite is not None:
            weights = granite.sample(xy)
            active = weights > 0
            stations = xy[active]
            roll = 2 * patch_density(source, stations, 0x29A7, scale=0.65) - 1
            ribs = 2 * patch_density(source, stations, 0x0EB2, scale=0.22) - 1
            relief[active] += weights[active] * (GRANITE_ROLL_M * roll + GRANITE_RIB_M * ribs)
        if has_native_coverage:
            native_relief = (
                coarse_relief if native_limit is None else np.clip(height, -native_limit, native_limit)
            )
            relief += source.raster_coverage(xy) * (native_relief - relief)
        if roughness is not None:
            weights = roughness.sample(xy)
            active = weights > 0
            relief[active] += weights[active] * fractured_terrain_relief(source, xy[active])
        if face is not None:
            edge = radius - np.max(abs(xy), axis=1)
            setback = np.minimum(edge, clearance)
            fade = smoothstep(np.clip(setback / ROCK_FACE_CONTACT_M, 0, 1))
            active = fade > 0
            relief[active] += fade[active] * rock_face_recess(
                source, xy[active], elevation[active], face,
            )
        contact = smoothstep(np.clip(clearance / SOURCE_RELIEF_CONTACT_M, 0, 1))
        return contact * relief

    refined = refine_surface_reliefs(
        meshes, centre, displacement, reach_m=radius, step_m=None, clearance_m=0,
        reserve=reserve, exclusion=exclusion, retain_coarse=True,
        footprint_cache=getattr(source, "partition_cache", None),
        coarse_error_m=SOURCE_RELIEF_ERROR_M, coarse_levels=levels,
    )
    result = {
        name: mesh if mesh is meshes[name] else index_triangles(*mesh)
        for name, mesh in refined.items()
    }
    if key is not None:
        store_surface(directory, key, [(name, *mesh) for name, mesh in result.items()])
    return result


def relief_contacts(local, centre, reach, materials, maximum_rise, *, exclusion=None, ground=None):
    reserved = (*ROUTE_MATERIALS, "water", "foundation")
    decks = local.support.suspended_route_decks
    if not decks:
        return planting_surface(local, centre, reserved, reach=reach), exclusion
    window = shapely.box(*(centre - reach), *(centre + reach))
    decks = tuple(deck for deck in decks if deck.footprint.intersects(window))
    if not decks:
        return planting_surface(local, centre, reserved, reach=reach), exclusion
    if ground is None:
        ground = planting_surface(local, centre, materials, reach=reach)
    if ground is None:
        return planting_surface(local, centre, reserved, reach=reach), exclusion

    vertices, faces = ground
    triangles = np.asarray(vertices)[np.asarray(faces)]
    footprint = shapely.polygons(triangles[..., :2])
    terrain = shapely.STRtree(footprint)
    skipped = {}
    for deck in decks:
        if deck.material not in reserved:
            continue
        covered = terrain.query(deck.footprint, predicate="intersects")
        # The highest vertex also bounds the height on each fitted triangle.
        if len(covered) and triangles[covered, :, 2].max() + maximum_rise < deck.soffit_m:
            skipped.setdefault(deck.material, []).append(deck.faces)
    surfaces = {role: local[role] for role in reserved if role in local}
    for role, caps in skipped.items():
        vertices, faces = surfaces[role]
        keep = np.ones(len(faces), dtype=bool)
        for cap in caps:
            keep[cap] = False
        surfaces[role] = vertices, np.asarray(faces)[keep]
    contacts = [part for deck in decks for part in deck.ground_contacts]
    exclusion = shapely.union_all([exclusion, *contacts])
    return planting_surface(surfaces, centre, reserved, reach=reach), exclusion


def dry_relief_prior(atlas, source, centre, *, reach_m=DRY_RELIEF.reach_m):
    _, regions, anchor, pitch = land_cell_window(atlas, source, centre, reach_m)
    found = np.unique(regions)
    biomes = atlas.manifest["ecoregions"]
    desert = []
    grassland = list(STEPPE_ECOREGIONS)
    for key in found:
        metadata = biomes.get(str(key))
        if metadata is None:
            continue
        biome = int(metadata[1])
        if biome == DESERT_BIOME:
            desert.append(key)
        elif biome in OPEN_GRASSLAND_BIOMES:
            grassland.append(key)
    weights = np.select(
        (np.isin(regions, desert), np.isin(regions, grassland)), (1.0, 2.0 / 3.0),
    )
    return TerrainExposure(weights, anchor, pitch) if weights.any() else None


def relief_reaches(recipe, focal, height_above_ground):
    reaches = []
    for error in recipe.level_error_m:
        slant = focal * error / TARGET_ERROR_PIXELS
        if slant <= height_above_ground:
            break
        horizontal = np.sqrt(slant**2 - height_above_ground**2)
        reaches.append(min(float(horizontal), recipe.reach_m))
    return tuple(reaches)


def grade_difference(xyz, sample, distance_to_boundary, edge):
    probes = xyz[:, None, None, :2] + GRADE_OFFSETS
    adjacent = sample(probes.reshape(-1, 2)).reshape(-1, 2, 2)
    valid = np.isfinite(adjacent)
    weights = valid.astype(float)
    near = (edge[:, None, None] < GRADE_REACH_M + GRADE_BLEND_M) & valid
    if near.any():
        clearance = distance_to_boundary(probes[near], GRADE_BLEND_M)
        weights[near] *= smoothstep(np.clip(clearance / GRADE_BLEND_M, 0, 1))
    # Blend one-sided height differences. A sample fades before crossing
    # a support edge. With no reliable samples, the estimate tends to zero.
    delta = np.where(valid, adjacent - xyz[:, 2, None, None], 0.0) * [-1, 1]
    return 2 * (weights * delta).sum(axis=2) / np.maximum(1, weights.sum(axis=2))


def relief_field(source, xy, grade, recipe, seed):
    broad = 2 * patch_density(source, xy, seed ^ 0x5426, scale=0.57) - 1
    fine = 2 * patch_density(source, xy, seed ^ 0xA54B, scale=0.24) - 1
    slope = np.linalg.norm(grade, axis=1) / (2 * GRADE_REACH_M)
    runoff = smoothstep(np.clip((slope - 0.10) / 0.55, 0, 1))
    troughs = -(np.maximum(-fine, 0) ** 1.4)
    return recipe.broad_m * broad + recipe.narrow_m * (fine + runoff * (troughs - fine))


def dry_relief_field(source, xy, grade, recipe, seed):
    magnitude = np.linalg.norm(grade, axis=1)
    fall_line = grade / np.maximum(magnitude[:, None], 0.10)
    broad = 2 * patch_density(source, xy, seed ^ 0x928E, scale=0.89) - 1
    fine = 2 * patch_density(source, xy, seed ^ 0x373D, scale=0.30) - 1
    # Stretch the drainage pattern along the local fall line. Both sides
    # of the sample are used so the direction has no discontinuous sign.
    stations = xy[:, None] + fall_line[:, None] * np.array([-1.8, 0, 1.8])[None, :, None]
    noise = patch_density(source, stations.reshape(-1, 2), seed ^ 0xA35F, scale=0.28)
    channels = smoothstep(np.clip((0.62 - noise.reshape(-1, 3).mean(axis=1)) / 0.35, 0, 1))
    slope = magnitude / (2 * GRADE_REACH_M)
    runoff = smoothstep(np.clip((slope - 0.035) / 0.25, 0, 1))
    steep = 1 - smoothstep(np.clip((slope - 0.73) / 0.47, 0, 1))
    small = (1 - runoff) * fine - runoff * channels
    return steep * (recipe.broad_m * broad + recipe.narrow_m * small)


def natural_surface_relief(mesh, *args, **options):
    return natural_surface_reliefs({None: mesh}, *args, **options)[None]


def natural_surface_reliefs(
    meshes,
    source,
    centre,
    focal,
    altitude_m,
    seed,
    recipe,
    *,
    reserve=None,
    exclusion=None,
    habitat=None,
    prior=None,
    organic=None,
    field=relief_field,
    reference_ground=None,
    coarse_contacts=None,
):
    habitat_edge = habitat.boundary if habitat is not None else None
    clearance_reach = max(
        CONTACT_CLEARANCE_M + recipe.contact_fade_m + 0.5 * recipe.contact_variation_m,
        GRADE_REACH_M + GRADE_BLEND_M,
    )

    def taper(xy):
        distance = np.linalg.norm(xy - centre, axis=1)
        return smoothstep(np.clip((recipe.reach_m - distance) / (0.37 * recipe.reach_m), 0, 1))

    def displacement(points, distance_to_boundary, sample):
        xy = points[:, :2]
        setback = distance_to_boundary(xy, clearance_reach)
        edge = setback
        if habitat_edge is not None:
            edge = np.minimum(edge, shapely.distance(shapely.points(xy), habitat_edge))
        fade = recipe.contact_fade_m
        if recipe.contact_variation_m:
            width = patch_density(source, xy, seed ^ 0x606D, scale=0.78) - 0.5
            fade += recipe.contact_variation_m * width
        contact = smoothstep(np.clip((edge - CONTACT_CLEARANCE_M) / fade, 0, 1))
        grade = grade_difference(points, sample, distance_to_boundary, edge)
        result = contact * field(source, xy, grade, recipe, seed)
        if organic is not None:
            result += organic(points, sample, setback)
        if prior is not None:
            result *= prior.sample(xy)
        return result

    refined = refine_surface_reliefs(
        meshes,
        centre,
        displacement,
        reach_m=recipe.reach_m,
        step_m=recipe.grid_m,
        clearance_m=CONTACT_CLEARANCE_M,
        reserve=reserve,
        exclusion=exclusion,
        habitat=habitat,
        frame=DetailFrame.from_source(source),
        refinement_reaches_m=relief_reaches(recipe, focal, altitude_m),
        reference_ground=reference_ground,
        adaptive_projection=(focal, altitude_m, TARGET_ERROR_PIXELS, recipe.adaptive_levels)
        if recipe.adaptive_levels else None,
        height_error_m=recipe.height_error_m,
        taper=taper,
        retain_coarse=recipe.retain_coarse,
        coarse_contacts=coarse_contacts,
        footprint_cache=getattr(source, "partition_cache", None),
        coarse_error_m=recipe.coarse_error_m,
        coarse_levels=recipe.coarse_levels,
        lod_residual_m=recipe.lod_residual_m,
    )
    return {
        name: mesh if mesh is meshes[name] else index_triangles(*mesh)
        for name, mesh in refined.items()
    }
