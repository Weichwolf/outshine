"""Tall snow tussock on inventoried grassland, from crowns to terrain colour."""

from functools import cache

import numpy as np
import shapely
from scipy.ndimage import distance_transform_edt

from outshine.sources.habitat_grid import CELLS_PER_DEGREE
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.terrain.rock_support import rock_support
from outshine.vegetation.landscape_cover import (
    LANDSCAPE_MATERIALS,
    CoverDetail,
    LandscapeCover,
    raster_window,
    reserved_routes,
    smooth_ramp,
)
from outshine.vegetation.open_cover import planting_surface
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.chionochloa import rigida
from outshine.vegetation.woodland_sites import spaced_sites

MAP_UNIT = "LCDB5:43"
CANDIDATES_M2 = 7.6
SPACING_M = 0.35
CROWN_OPTICAL_AREA_M2 = 0.31
FULL_GEOMETRY_M = 39
GEOMETRY_REACH_M = 102
MATERIAL_REACH_M = 3800
SALT = 0xC573
SOIL_SUPPORT = ("ground", "grass", "meadow", "scrub", "regional soil")


def habitat(cover, xy):
    if cover is None or MAP_UNIT not in cover.atlas.observation_indices:
        return np.zeros(len(xy), dtype=bool)
    lon, lat = cover.coordinates(xy)
    observed, _ = cover.atlas.observed_cells(lat, lon)
    supported = cover.atlas.observation_mask(observed, (MAP_UNIT,))
    candidates = np.flatnonzero(supported)
    if len(candidates):
        land, _ = cover.land_cells(xy[candidates], include_wood=True)
        allowed = np.isin(land, (20, 30, 60))
        built = land == 50
        if built.any():
            # The grassland inventory and exact road footprint resolve mixed built-up pixels.
            samples = xy[candidates[built]]
            pitch = cover.source.metres / CELLS_PER_DEGREE
            limits = np.r_[samples.min(axis=0) - pitch, samples.max(axis=0) + pitch]
            allowed[built] = reserved_routes(cover.source, samples, 2 * pitch, limits)
        supported[candidates] = allowed
        supported[candidates] &= cover.atlas.native_mask(
            lat[candidates],
            lon[candidates],
            rigida.NOMINATE_TAXON_ID,
        )
    return supported


def community_fields(cover, xy, seed, dem):
    source = cover.source
    broad = patch_density(source, xy, seed ^ 0x9563, scale=15)
    stand = patch_density(source, xy, seed ^ SALT, scale=2.2)
    mixture = 0.65 * stand + 0.35 * broad
    north_slope = np.zeros(len(xy))
    if dem is not None and len(xy):
        east, north = xy.T
        offsets = np.r_[north - 12, north + 12]
        lon, lat = cover.coordinates(np.column_stack((np.tile(east, 2), offsets)))
        height, _ = dem.sample_with_zoom(
            lat, (lon + 180) % 360 - 180, allow_missing=True
        )
        south, north = np.split(height, 2)
        north_slope = np.clip(np.nan_to_num((north - south) / 24), -0.75, 0.75)
    # A rising north coordinate indicates a cool south-facing hillslope.
    density = (0.08 + 0.81 * mixture**1.4) * (0.86 + 0.38 * north_slope)
    # Narrow-leaved snow tussock holds cured leaves in the standing crown.
    cured = np.clip(0.71 + 0.48 * (0.52 - mixture) - 0.22 * north_slope, 0.30, 0.92)
    return density, cured


def geometry_share(distance):
    return 1 - smooth_ramp(distance, FULL_GEOMETRY_M, GEOMETRY_REACH_M)


def crown_distance(xy, height, eye):
    horizontal = np.linalg.norm(xy - eye[:2], axis=1)
    return np.hypot(horizontal, height - eye[2])


def crown_opacity(density, share):
    # Matérn type II thinning gives the retained stem intensity for a
    # homogeneous patch. Model the expected unresolved crown transmittance.
    area = np.pi * SPACING_M**2
    intensity = -np.expm1(-CANDIDATES_M2 * density * area) / area
    return -np.expm1(-intensity * (1 - share) * CROWN_OPTICAL_AREA_M2)


@cache
def crown_extent(variant):
    return max(
        np.linalg.norm(vertices[:, :2], axis=1).max()
        for vertices, _ in rigida.crown(variant, 2, True).values()
    )


def batches(cover, surfaces, eye, seed, dem):
    if cover is None or MAP_UNIT not in cover.atlas.observation_indices:
        return
    centre = eye[:2]
    reach = GEOMETRY_REACH_M + 2
    chunks = list(
        tile_sites(
            cover.source,
            centre,
            reach,
            seed ^ SALT,
            density=CANDIDATES_M2,
            cell_size=3,
        )
    )
    if not chunks:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*chunks, strict=True))
    allowed = habitat(cover, xy)
    xy, marks = xy[allowed], marks[allowed]
    if not len(xy):
        return
    density, cured = community_fields(cover, xy, seed, dem)
    chosen = marks[:, 2] < density
    support = rock_support(
        surfaces, centre, reach + 4, cover.exclusion, materials=SOIL_SUPPORT
    )
    if support is None:
        return
    heights_at, domain = support
    xy, marks = xy[chosen], np.column_stack((marks[chosen], cured[chosen]))
    height = heights_at(xy)
    supported = np.isfinite(height) & shapely.contains_xy(domain, *xy.T)
    xy, marks, height = xy[supported], marks[supported], height[supported]
    distance = crown_distance(xy, height, eye)
    if not (distance < GEOMETRY_REACH_M).any():
        return
    clearance = shapely.distance(domain.boundary, shapely.points(xy))
    scale = 0.63 + 0.49 * np.mod(13 * marks[:, 1], 1)
    variants = np.floor(3 * np.mod(7 * marks[:, 0], 1)).astype(int)
    radius = np.array([crown_extent(int(v)) for v in variants]) * scale
    eligible = np.flatnonzero(clearance > radius + 0.06)
    kept = eligible[spaced_sites(xy[eligible], marks[eligible, 0], SPACING_M)]
    share = geometry_share(distance)
    kept = kept[np.mod(31 * marks[kept, 0], 1) < share[kept]]
    if not len(kept):
        return
    lod = np.digitize(distance[kept], (46.0, 18.0))
    cured = np.mod(19 * marks[kept, 1], 1) < marks[kept, 3]
    group = (variants[kept] * 3 + lod) * 2 + cured
    turns = 2 * np.pi * marks[:, 1]
    for key in np.unique(group):
        variant, mode = divmod(int(key), 6)
        detail, dry = divmod(mode, 2)
        rows = kept[group == key]
        yield (
            rigida.PROFILE,
            int(key),
            rigida.crown(variant, detail, bool(dry)),
            np.column_stack(
                (
                    xy[rows],
                    height[rows] - 0.01,
                    turns[rows],
                    scale[rows],
                )
            ),
        )


def landscape(cover, eye, seed, dem, surfaces):
    if cover is None or MAP_UNIT not in cover.atlas.observation_indices:
        return None
    ground = planting_surface(surfaces, eye[:2], SOIL_SUPPORT, reach=GEOMETRY_REACH_M)
    height = indexed_surface_elevations(ground) if ground is not None else None
    coarse = raster(cover, eye, seed, dem, MATERIAL_REACH_M, 2 * CELLS_PER_DEGREE, height)
    if coarse is None:
        return None
    detail = raster(cover, eye, seed, dem, 315, 112_000, height)
    return LandscapeCover(
        *coarse,
        LANDSCAPE_MATERIALS | {"distant terrain"},
        CoverDetail(*detail, (220, 288)) if detail is not None else None,
    )


def raster(cover, eye, seed, dem, reach, resolution, ground_height):
    window = raster_window(
        cover,
        "observed_vegetation",
        reach_m=reach,
        cells_per_degree=resolution,
    )
    if window is None:
        return None
    points, pitch, transform = window
    shape = points.shape[:2]
    xy = points.reshape(-1, 2)
    eligible = habitat(cover, xy)
    if not eligible.any():
        return None
    bounds = (*(points[0, 0] - pitch / 2), *(points[-1, -1] + pitch / 2))
    eligible &= ~reserved_routes(cover.source, xy, pitch, bounds)
    rows = np.flatnonzero(eligible)
    density, cured = community_fields(cover, xy[rows], seed, dem)
    share = np.zeros(len(rows))
    if ground_height is not None:
        near = np.linalg.norm(xy[rows] - eye[:2], axis=1) < GEOMETRY_REACH_M
        samples = xy[rows[near]]
        share[near] = geometry_share(crown_distance(samples, ground_height(samples), eye))
    opacity = crown_opacity(density, share)
    edges = distance_transform_edt(
        np.pad(eligible.reshape(shape), 1), sampling=pitch[::-1]
    )[1:-1, 1:-1]
    edge = smooth_ramp(edges.ravel()[rows], 0, 2.1 * max(pitch))
    litter = 0.15 + 0.31 * density
    # Retain the dry sheath skirt and gaps even where the crowns are fully resolved.
    straw = np.array(rigida.MATERIALS[rigida.STRAW].colour)
    green = np.array(rigida.MATERIALS[rigida.GREEN].colour)
    sheath = np.array(rigida.MATERIALS[rigida.SHEATH].colour)
    dry = 0.30 + 0.61 * cured
    foliage = green + dry[:, None] * (straw - green)
    shade = 0.67 + 0.54 * patch_density(
        cover.source, xy[rows], seed ^ 0x3CAE, scale=2.3
    )
    if max(pitch) < 1.6:
        clumps = patch_density(cover.source, xy[rows], seed ^ 0x513E, scale=0.27)
        shade *= 1 + 0.24 * (clumps - 0.5) * (1 - share)
    lower = litter * (1 - opacity)
    channels = np.column_stack(
        (
            edge[:, None]
            * shade[:, None]
            * (foliage * opacity[:, None] + sheath * lower[:, None]),
            edge * (opacity + lower),
        )
    )
    pixels = np.zeros((len(xy), 4), dtype=np.uint8)
    pixels[rows] = np.rint(channels * 255)
    pixels = pixels.reshape(*shape, 4)
    pixels[[0, -1], :] = 0
    pixels[:, [0, -1]] = 0
    return pixels, transform
