"""Filtered vegetation reflectance for terrain beyond individually drawn plants."""

from dataclasses import dataclass

import numpy as np
import shapely
from scipy.ndimage import distance_transform_edt, gaussian_filter
from scipy.spatial import cKDTree

from outshine.geometry.polygons import mesh_footprint
from outshine.geometry.raster import paint_cells
from outshine.materials.palette import SURFACES, WALK_COVER
from outshine.sources.habitat_grid import CELLS_PER_DEGREE
from outshine.terrain.granodiorite import (
    BEDROCK,
    GRANODIORITE_UNITS,
    OUTCROPS,
    RESIDUUM,
    ROCK_MATERIAL,
)
from outshine.terrain.ground_surface import ROUTE_MATERIALS, at_grade_routes
from outshine.terrain.mapped_scree import SCREE_BLENDS
from outshine.terrain.mineral_roads import PALE_GRAVEL
from outshine.terrain.native_tracks import NATIVE_ROAD
from outshine.terrain.open_trails import ROCKY_TRAIL_SURFACES, TRAIL_BLEND_TARGETS
from outshine.terrain.quartzite import (
    BALDIM_SOURCE,
    QUARTZITE_REACH_M,
    QUARTZITE_UNITS,
    quartzite_cover,
)
from outshine.terrain.sandstone import PENINSULA_SANDSTONE_UNIT, SANDSTONE_RECIPES
from outshine.terrain.substrates.soil.mineral import OCHRE_CLAY_LOAM_SURFACE
from outshine.terrain.surface_relief import indexed_boundary_distance
from outshine.vegetation import cerrado, fynbos, paramo
from outshine.vegetation.chenopod_shrubland import ANNUAL_SALTBUSH
from outshine.vegetation.coastal_scrub import SCRUB_LANDSCAPE_REACH_M, scrub_patch
from outshine.vegetation.default_cover import (
    CANDIDATE_ROOTS_M2,
    ground_codes,
    ground_detail_distance,
    ground_detail_route,
    ground_geometry_share,
    open_grass_probability,
    open_ground_distance,
)
from outshine.vegetation.eurasian_steppe import (
    SELENGE_ORKHON_FOREST_STEPPE,
    STEPPE_ECOREGIONS,
    grass_fraction,
    sward_fraction,
)
from outshine.vegetation.forest_inventory import (
    MONTANE_FULL_PIXELS,
    MONTANE_MIN_PIXELS,
    MONTANE_RECIPES,
)
from outshine.vegetation.grass_season import STRAW_BLADES, dry_herb_fields, sward_fields
from outshine.vegetation.japanese_open_ground import open_ground_colour
from outshine.vegetation.observed_low import (
    CURED_GROUND_FORB,
    DRY_GROUND_FORB,
    FORB_LEAVES,
)
from outshine.vegetation.open_cover import planting_surface
from outshine.vegetation.open_ground import (
    GRASS_OPTICAL_AREA_M2,
    HERB_OPTICAL_AREA_M2,
    OPEN_GROUND_SOIL_SUPPORTS,
    OPEN_ROOTS_M2,
    basal_turf_depth,
    grass_optical_area,
    open_ground_stature,
    resolved_turf_fraction,
    sample_ground_field,
    unresolved_stem_fractions,
    woodland_herb_geometry_share,
    woodland_herb_projected_depth,
)
from outshine.vegetation.patagonian_shrub import PATAGONIAN_COMMUNITIES
from outshine.vegetation.plant_sites import patch_density
from outshine.vegetation.plants.cinnagrostis import intermedia
from outshine.vegetation.plants.populus import tremuloides
from outshine.vegetation.woodland_herbs import WOODLAND_HERB_FORMS

LANDSCAPE_REACH_M = 2400
OPEN_GROUND_REGIONAL_BLEND_M = (1800, 2250)
OPEN_GROUND_PATCH_REACH_M = 600
OPEN_GROUND_PATCH_FADE_M = (360, 560)
SWARD_SCATTER_FRACTION = 0.55
LANDSCAPE_MATERIALS = frozenset(
    (
        "patagonian gravel soil",
        "mojave gravelly sand",
        "regional soil",
        "ground",
        "grass",
        "meadow",
        "scrub",
        *TRAIL_BLEND_TARGETS,
        *(ROCKY_TRAIL_SURFACES[name] for name in TRAIL_BLEND_TARGETS),
        *SCREE_BLENDS,
    )
)


@dataclass(frozen=True)
class CoverDetail:
    pixels: np.ndarray
    transform: tuple[float, float, float, float]
    fade_m: tuple[float, float]
    centre: tuple[float, float] = (0., 0.)


@dataclass(frozen=True)
class SwardShadowFields:
    """Grass and forb density plus visibility of the lower surface."""

    pixels: np.ndarray
    transform: tuple[float, float, float, float]
    intermediate: CoverDetail
    detail: CoverDetail


@dataclass(frozen=True)
class LandscapeCover:
    """Premultiplied linear reflectance and blend weight on a geographic grid."""

    pixels: np.ndarray
    transform: tuple[float, float, float, float]
    materials: frozenset[str] = LANDSCAPE_MATERIALS
    detail: CoverDetail | None = None
    roughness: np.ndarray | None = None
    basal_sward: bool = False
    intermediate: CoverDetail | None = None
    sward_shadows: SwardShadowFields | None = None
    woodland_profile: np.ndarray | None = None


def raster_window(
    cover,
    field="potential_community",
    *,
    reach_m=LANDSCAPE_REACH_M,
    cells_per_degree=CELLS_PER_DEGREE,
):
    source = cover.source
    origin = np.array([source.lon, source.lat])
    radius = reach_m / source.metres
    bounds = np.r_[origin - radius, origin + radius]
    tiles = list(
        cover.atlas.community_windows(bounds)
        if field == "potential_community"
        else cover.atlas.evidence_windows(bounds, field)
    )
    if not tiles:
        return None
    tiles = np.asarray(tiles)
    lower = np.maximum(bounds[:2], tiles[:, :2].min(axis=0))
    upper = np.minimum(bounds[2:], tiles[:, 2:].max(axis=0))
    return geographic_cover_grid(source, lower, upper, cells_per_degree)


def geographic_cover_grid(source, lower, upper, cells_per_degree):
    first = np.floor(lower * cells_per_degree).astype(int)
    last = np.ceil(upper * cells_per_degree).astype(int)
    shape = last - first
    if np.any(shape <= 0):
        return None
    origin = np.array([source.lon, source.lat])
    pitch = source.metres / cells_per_degree
    corner = (first / cells_per_degree - origin) * source.metres
    gx, gy = np.meshgrid(
        corner[0] + (np.arange(shape[0]) + 0.5) * pitch[0],
        corner[1] + (np.arange(shape[1]) + 0.5) * pitch[1],
    )
    return np.stack((gx, gy), axis=-1), pitch, (*corner, *(1 / (shape * pitch)))


def smooth_ramp(distance, start, end):
    t = np.clip((distance - start) / (end - start), 0, 1)
    return t * t * (3 - 2 * t)


def montane_forest_cover(inventory, eye, focal, seed, *, water=(), openings=None):
    source = inventory.source
    bounds = shapely.total_bounds(list(inventory.montane.values()))
    origin = np.array([source.lon, source.lat])
    lower, upper = np.asarray(bounds).reshape(2, 2) / source.metres + origin
    points, _, transform = geographic_cover_grid(source, lower, upper, 8_000)
    xy = points.reshape(-1, 2)
    available = np.ones(len(xy), dtype=bool)
    for blocked in (*water, openings):
        if blocked is not None and not blocked.is_empty:
            available &= ~shapely.intersects_xy(blocked, *xy.T)
    result = np.zeros((len(xy), 4), dtype=np.float32)
    for recipe in MONTANE_RECIPES:
        footprint = inventory.montane.get(recipe.SPECIES)
        if footprint is None:
            continue
        keep = available & shapely.intersects_xy(footprint, *xy.T)
        samples = xy[keep]
        if not len(samples):
            continue
        distance = np.linalg.norm(samples - eye[:2], axis=1)
        pixels = focal * np.mean(recipe.CROWN_WIDTHS_M) / np.maximum(distance, 1)
        transfer = 1 - smooth_ramp(pixels, MONTANE_MIN_PIXELS, MONTANE_FULL_PIXELS)
        density = patch_density(source, samples, seed ^ 0xC639, scale=13.0)
        fraction = 0.48 + 0.43 * density
        litter = np.asarray(SURFACES["forest floor"][0])
        if recipe is tremuloides:
            season = inventory.aspen_season(samples)
            leaves = np.array([
                recipe.MATERIALS[name].colour if name else recipe.MATERIALS[recipe.BARK].colour
                for name in recipe.SEASON_FOLIAGE
            ])[season]
            fraction *= np.asarray(recipe.LEAF_AREA)[season]
        else:
            leaves = np.asarray(recipe.MATERIALS[recipe.LEAVES].colour)
        colour = litter + (0.66 * leaves - litter) * fraction[:, None]
        result[keep, :3] = transfer[:, None] * colour
        result[keep, 3] = transfer
    smoothed = gaussian_filter(result.reshape((*points.shape[:2], 4)), (0.70, 0.70, 0))
    smoothed[[0, -1], :] = 0
    smoothed[:, [0, -1]] = 0
    return LandscapeCover(
        np.rint(smoothed * 255).astype(np.uint8), transform,
        frozenset(("regional wood", "distant terrain")),
    )


def steppe_albedo(source, xy, land, seed):
    grass_patch = patch_density(source, xy, seed, scale=6)
    woody_patch = patch_density(source, xy, seed ^ 0x958B, scale=3.4)
    clumps = patch_density(source, xy, seed ^ 0x6BA7, scale=1.7)
    sparse = land == 60
    shrubland = land == 20
    # Class membership constrains the recipe. The sub-cell fractions are inferred.
    grass = np.where(
        sparse,
        0.065 * grass_patch**1.7,
        np.where(shrubland, 0.13, 0.51) + 0.39 * grass_patch**1.3,
    )
    shrub = np.where(
        sparse,
        0.034 * woody_patch**1.8,
        np.where(shrubland, 0.34, 0.053) + 0.39 * woody_patch**1.8,
    )
    grass *= 1 - shrub
    soil = SURFACES["patagonian gravel soil"][0]
    straw = np.array([0.155, 0.131, 0.063])
    green = np.array([0.048, 0.086, 0.029])
    leaves = np.array([0.037, 0.067, 0.026])
    grass_colour = straw + (green - straw) * (0.45 + 0.48 * grass_patch[:, None])
    colour = (
        (1 - grass - shrub)[:, None] * soil
        + grass[:, None] * grass_colour
        + shrub[:, None] * leaves
    )
    texture = 0.82 + 0.14 * woody_patch + 0.24 * clumps
    return colour * texture[:, None]


def route_footprint(source, bounds):
    transportation = [
        (geometry, tags)
        for name, geometry, tags in source.features
        if name == "transportation"
    ]
    routes = at_grade_routes(transportation, shapely.box(*bounds))
    return shapely.union_all(list(routes.values()))


def reserved_routes(source, xy, pitch, bounds, *, padding_m=None):
    occupied = route_footprint(source, bounds)
    if occupied.is_empty:
        return np.zeros(len(xy), dtype=bool)
    padding = np.linalg.norm(pitch) / 2 + 1 if padding_m is None else padding_m
    if padding:
        occupied = occupied.buffer(padding)
    return shapely.intersects_xy(occupied, xy[:, 0], xy[:, 1])


def landscape_cover(cover, eye, seed, *, dem=None, paramo_tufts=(), wet_banks=None):
    if cover is None:
        return None
    if fynbos.available(cover, eye[:2], LANDSCAPE_REACH_M):
        landscape = fynbos_landscape(cover, seed)
        if landscape is not None:
            return landscape
    if ANNUAL_SALTBUSH.intersection(
        getattr(cover.atlas, "observation_indices", ())
    ) and (claypan := claypan_landscape(cover, seed)):
        return claypan
    if cover.steppe_ecoregion is not None:
        return steppe_landscape(cover, seed)
    if cover.has_japanese_open_ground:
        return japanese_landscape(cover, seed)
    if paramo.available(cover, eye[:2], paramo.LANDSCAPE_REACH_M) and (
        grassland := paramo_landscape(cover, eye, seed, paramo_tufts)
    ):
        return grassland
    if GRANODIORITE_UNITS.intersection(getattr(cover.atlas, "geology_indices", ())):
        geology = geology_landscape(cover, seed)
        if geology is not None:
            return geology
    source = cover.source
    origin = np.array([source.lon, source.lat])
    reach = LANDSCAPE_REACH_M / source.metres
    if cover.atlas.contains_ecoregions(
        np.r_[origin - reach, origin + reach], cerrado.OPEN_SAVANNA_REGIONS
    ) and (savanna := cerrado_landscape(cover, seed, dem=dem, wet_banks=wet_banks)):
        return savanna
    if not PATAGONIAN_COMMUNITIES.intersection(cover.atlas.community_indices):
        return None
    window = raster_window(cover)
    if window is None:
        return None
    points, pitch, transform = window
    xy = points.reshape(-1, 2)
    land, _ = cover.land_cells(xy)
    allowed = cover.steppe(xy, land)
    if not allowed.any():
        return None
    distance = np.linalg.norm(xy - eye[:2], axis=1)
    bounds = (*(points[0, 0] - pitch / 2), *(points[-1, -1] + pitch / 2))
    allowed &= ~reserved_routes(cover.source, xy, pitch, bounds)
    shape = points.shape[:2]
    border = distance_transform_edt(
        np.pad(allowed.reshape(shape), 1), sampling=pitch[::-1]
    )[1:-1, 1:-1]
    weight = smooth_ramp(distance, 52, 145) * smooth_ramp(border.ravel(), 7, 28)
    weight = weight.reshape(shape)
    weight[[0, -1], :] = 0
    weight[:, [0, -1]] = 0
    picked = weight.ravel() > 0
    if not picked.any():
        return None
    pixels = np.zeros((*shape, 4), dtype=np.uint8)
    pixels[..., 3] = np.rint(255 * weight)
    colour = steppe_albedo(cover.source, xy[picked], land[picked], seed)
    pixels[..., :3].reshape(-1, 3)[picked] = np.rint(
        colour * (255 * weight.ravel()[picked, None])
    )
    return LandscapeCover(pixels, transform)


def open_ground_optics_recipe():
    """Identify the plant response used by stationary terrain samples."""
    leaves = ("grass blades", STRAW_BLADES, FORB_LEAVES, *(form.leaf for form in WOODLAND_HERB_FORMS))
    # Revise when changing the abundance, turf or optical transfer equations.
    return (
        "open-ground-optics-v2", OPEN_ROOTS_M2, grass_optical_area(0.), grass_optical_area(1.),
        HERB_OPTICAL_AREA_M2, woodland_herb_projected_depth(), SWARD_SCATTER_FRACTION,
        tuple(tuple(SURFACES[name][0]) for name in leaves),
    )


def open_ground_optics(sample, unresolved=1.0, *, share=1.0):
    """Mix the unresolved ground plant layers over the substrate."""
    optics, _ = _open_ground_optics(sample, unresolved, share)
    return optics


def _open_ground_optics(
    sample, unresolved, share, *, unresolved_forbs=None, resolved_turf=0.0, resolved_herbs=0.0,
):
    grass_area = (1 - sample.herbs) * grass_optical_area(sample.tall_grass) * unresolved
    herb_area = sample.herbs * HERB_OPTICAL_AREA_M2
    herb_area *= unresolved if unresolved_forbs is None else unresolved_forbs
    optical_area = grass_area + herb_area
    stems = OPEN_ROOTS_M2 * optical_area * sample.abundance
    stems *= open_ground_stature(sample.abundance)**2
    turf = basal_turf_depth(sample)
    turf *= 1 - resolved_turf
    leaf_depth = woodland_herb_projected_depth()
    leaf_colour = np.asarray(SURFACES[FORB_LEAVES][0])
    if sample.woodland_herb_mix is not None:
        colours = np.array([SURFACES[form.leaf][0] for form in WOODLAND_HERB_FORMS])
        leaf_colour = sample.woodland_herb_mix @ colours
    leaves = sample.woodland_herbs * leaf_depth * (1 - resolved_herbs)
    alpha = -np.expm1(-(stems + leaves + turf) * share)
    stem_cover = -np.expm1(-stems)
    stem_transmission = np.exp(-stems)
    leaf_cover = stem_transmission * -np.expm1(-leaves)
    turf_cover = stem_transmission * np.exp(-leaves) * -np.expm1(-turf)
    green = np.asarray(SURFACES["grass blades"][0])
    litter = np.asarray(SURFACES[STRAW_BLADES][0])
    leaf = green + sample.straw[:, None] * (litter - green)
    herb = np.asarray(SURFACES[FORB_LEAVES][0])
    stem_colour = grass_area[:, None] * leaf + herb_area[:, None] * herb
    np.divide(stem_colour, optical_area[:, None], out=stem_colour, where=optical_area[:, None] > 0)
    # A gap exposes the lower sward. The visible stems sample a range of
    # depths, so they receive more light on average than the turf below.
    shade = (1 - SWARD_SCATTER_FRACTION) * stem_cover
    mixture = stem_colour * (stem_cover * (1 - 0.5 * shade))[:, None]
    mixture += leaf_colour * (leaf_cover * (1 - shade))[:, None]
    mixture += leaf * (0.94 * turf_cover * (1 - shade))[:, None]
    coverage = stem_cover + leaf_cover + turf_cover
    rgb = np.divide(
        mixture, coverage[:, None], out=np.zeros_like(mixture), where=coverage[:, None] > 0,
    )
    return np.column_stack((rgb * alpha[:, None], alpha)), stem_transmission


def _verge_obstacles(occupied, blocked, extent, reach):
    """Keep complete obstacles within reach of the fitted cover grid."""
    if isinstance(blocked, shapely.MultiPolygon) and not shapely.get_precision(blocked):
        parts = shapely.get_parts(blocked)
        west, south, east, north = shapely.bounds(parts).T
        x0, y0, x1, y1 = extent
        nearby = (east >= x0 - reach) & (north >= y0 - reach) & (west <= x1 + reach) & (south <= y1 + reach)
        # Clipping to the raster would introduce artificial edges in the fade.
        blocked = shapely.multipolygons(parts[nearby])
    return shapely.union_all((occupied, blocked))


def open_ground_landscape(
    habitat, eye, blocked, exclude, *, detail_path=None, surfaces=None, substrate="ground",
    snow_depth_m=0.0, woodland_materials=(), track_regrowth=None,
):
    source = habitat.source
    route = ground_detail_route(detail_path)
    origin = np.array([source.lon, source.lat])

    # Keep fine colour and shadow maps fixed throughout a prepared walk.
    # Geographic cell boundaries stay aligned when the window moves.
    centre = eye[:2] if route is None else np.mean(np.asarray(route.bounds).reshape(2, 2), axis=0)

    fine_resolution = np.maximum(1, np.rint(source.metres / 0.70)).astype(int)
    # Reuse habitat samples on short steps. A half-block shift fits
    # inside the 14 m margin beyond the fade, which follows the eye.
    stride = 16 * source.metres / fine_resolution
    window = np.rint(centre / stride) * stride

    def raster(reach, resolution, *, fitted=False, horizon_blend=False):
        bounds = np.array([-reach, reach])[:, None]
        if fitted:
            bounds = bounds + window
        bounds = bounds / source.metres + origin
        points, pitch, transform = geographic_cover_grid(source, *bounds, resolution)
        xy = points.reshape(-1, 2)
        # Border texels are transparent in both maps. On unfitted grids
        # submerged cells transmit all light and never support roots.
        dry = not fitted
        eligible = np.ones(points.shape[:2], dtype=bool)
        eligible[[0, -1], :] = False
        eligible[:, [0, -1]] = False
        eligible = eligible.ravel()
        pixels = np.zeros((*points.shape[:2], 4), dtype=np.float32)
        shadows = np.zeros_like(pixels)
        share = 1.0
        if dry:
            if not habitat.water.is_empty:
                submerged = eligible & habitat.water_mask(xy)
                shadows.reshape(-1, 4)[submerged, 3] = 1
                eligible[submerged] = False
        else:
            extent = (*(points[0, 0] - pitch / 2), *(points[-1, -1] + pitch / 2))
            if surfaces is None:
                occupied = route_footprint(source, extent)
            else:
                fitted = planting_surface(surfaces, window, ROUTE_MATERIALS, reach=reach)
                occupied = (
                    mesh_footprint(fitted, cache=getattr(source, "partition_cache", None))
                    if fitted is not None else shapely.Polygon()
                )
            if track_regrowth is not None:
                occupied = occupied.difference(track_regrowth)
            edge_reach = 1.6
            protected = _verge_obstacles(occupied, blocked, extent, edge_reach)
            x, y = points[0, :, 0], points[:, 0, 1]
            paint_cells(eligible.reshape(points.shape[:2]), x, y, protected, False)
            eligible[eligible] = ~exclude(xy[eligible])
            share = np.ones(eligible.sum(), dtype=np.float32)
            selected = xy[eligible]
            verge = np.zeros(points.shape[:2], dtype=bool)
            paint_cells(verge, x, y, protected.buffer(edge_reach, quad_segs=2), True)
            near_edge = verge.ravel()[eligible]
            points_at_edge = selected[near_edge]
            # All selected samples lie outside reservations, so the nearest
            # boundary segment gives the same distance as the filled area.
            if isinstance(protected, (shapely.Polygon, shapely.MultiPolygon)):
                distance = indexed_boundary_distance(protected.boundary)(points_at_edge, edge_reach)
            else:
                distance = shapely.distance(protected, shapely.points(points_at_edge))
            width = 0.8 + 0.7 * patch_density(source, points_at_edge, habitat.seed ^ 0x5A2D, scale=0.8)
            share[near_edge] = smooth_ramp(distance, 0.08, width)
        # Coarse pixels cover natural receiver materials. Retaining the field
        # across subpixel reservations avoids painting broad bare margins.
        selected = xy[eligible]
        if not len(selected):
            return pixels, transform, shadows
        sample = sample_ground_field(habitat, selected, dry=dry)
        horizontal = ground_detail_distance(selected, eye[:2], route)
        distance = open_ground_distance(horizontal, sample.elevation, eye)
        rise = np.where(np.isfinite(sample.elevation), np.abs(sample.elevation - eye[2]), 0)
        sightline = distance if route is None else np.hypot(np.linalg.norm(selected - eye[:2], axis=1), rise)
        view_cosine = np.divide(rise, sightline, out=np.ones_like(rise), where=sightline > 0)
        unresolved, unresolved_forbs = unresolved_stem_fractions(distance, view_cosine, sample.tall_grass)
        if horizon_blend:
            radius = np.max(np.abs(selected), axis=1)
            share = 1 - smooth_ramp(radius, *OPEN_GROUND_REGIONAL_BLEND_M)
        resolved_turf = resolved_turf_fraction(distance, view_cosine, snow_depth_m)
        resolved_herbs = woodland_herb_geometry_share(distance)
        if track_regrowth is not None:
            # Track foliage enters through material coverage. The placement
            # reservations still keep the traversable surface clear.
            track = shapely.intersects_xy(track_regrowth, *selected.T)
            unresolved[track] = 1
            unresolved_forbs[track] = 1
            resolved_turf[track] = 0
            resolved_herbs[track] = 0
        optics, stem_transmission = _open_ground_optics(
            sample, unresolved, share, unresolved_forbs=unresolved_forbs,
            resolved_turf=resolved_turf, resolved_herbs=resolved_herbs,
        )
        pixels.reshape(-1, 4)[eligible] = optics
        strength = sample.abundance * share * open_ground_stature(sample.abundance)**2
        grass_shadows = strength * (1 - sample.herbs) * unresolved
        grass_shadows *= grass_optical_area(sample.tall_grass) / GRASS_OPTICAL_AREA_M2
        shadows.reshape(-1, 4)[eligible] = np.column_stack((
            grass_shadows, strength * sample.herbs * unresolved_forbs,
            np.zeros_like(strength), stem_transmission,
        ))
        return pixels, transform, shadows

    coarse, coarse_transform, coarse_shadows = raster(LANDSCAPE_REACH_M, 6000, horizon_blend=True)
    fine, fine_transform, fine_shadows = raster(156, fine_resolution, fitted=True)
    # Resolve grass and forb patches across the meadow past the fitted verge grid.
    patch_resolution = np.maximum(1, np.rint(source.metres / 2.8)).astype(int)
    intermediate, patch_transform, patch_shadows = raster(OPEN_GROUND_PATCH_REACH_M, patch_resolution)
    if not any(grid[..., 3].any() for grid in (coarse, fine, intermediate)):
        return None
    materials = frozenset((
        "ground", "regional soil", substrate, *OPEN_GROUND_SOIL_SUPPORTS, *woodland_materials, *WALK_COVER,
        *TRAIL_BLEND_TARGETS,
    ))
    if track_regrowth is not None:
        materials |= {NATIVE_ROAD}
    detail = CoverDetail(fine, fine_transform, (98, 142), tuple(centre))
    shadows = SwardShadowFields(
        coarse_shadows, coarse_transform,
        CoverDetail(patch_shadows, patch_transform, OPEN_GROUND_PATCH_FADE_M),
        CoverDetail(fine_shadows, detail.transform, detail.fade_m, detail.centre),
    )
    return LandscapeCover(
        coarse, coarse_transform, materials, detail, basal_sward=True, sward_shadows=shadows,
        intermediate=CoverDetail(intermediate, patch_transform, OPEN_GROUND_PATCH_FADE_M),
    )


def seasonal_grass_landscape(cover, seed, straw, *, abundance=None, dry_herb_view=None):
    coarse = seasonal_grass_raster(
        cover, seed, straw, LANDSCAPE_REACH_M, CELLS_PER_DEGREE,
        abundance=abundance, dry_herb_view=dry_herb_view,
    )
    if coarse is None:
        return None
    fine = seasonal_grass_raster(
        cover, seed, straw, 142, 120_000, abundance=abundance, dry_herb_view=dry_herb_view,
    )
    materials = frozenset(("grass", "ground", "distant terrain"))
    if cover.green_cover is not None:
        materials |= frozenset(("regional soil", "meadow"))
    if cover.low_mixture:
        materials |= frozenset(("scrub", "regional soil", "meadow"))
    if dry_herb_view is not None:
        materials |= frozenset(("scrub", "regional soil", OCHRE_CLAY_LOAM_SURFACE))
    return LandscapeCover(
        *coarse, materials,
        CoverDetail(*fine, (90, 130)) if fine is not None else None,
    )


def seasonal_grass_raster(
    cover, seed, straw, reach_m, resolution, *, abundance=None, dry_herb_view=None,
):
    window = raster_window(
        cover, "worldcover", reach_m=reach_m, cells_per_degree=resolution
    )
    if window is None:
        return None
    points, pitch, transform = window
    pixels = seasonal_grass_pixels(
        cover, points, pitch, seed, straw, abundance=abundance, dry_herb_view=dry_herb_view,
    )
    return (pixels, transform) if pixels is not None else None


def seasonal_grass_pixels(
    cover, points, pitch, seed, straw, *, abundance=None, dry_herb_view=None,
):
    shape = points.shape[:2]
    if min(shape) < 3:
        return None
    xy = points.reshape(-1, 2)
    bounds = (*(points[0, 0] - pitch / 2), *(points[-1, -1] + pitch / 2))
    if dry_herb_view is None:
        land, _ = cover.land_cells(xy, include_wood=True, include_wetland=True)
        eligible = land == 30
    else:
        land = ground_codes(cover.source, cover, xy, shapely.box(*bounds))
        eligible = np.isin(land, (20, 30))
    observation = cover.observed_green(xy) if abundance is not None else None
    if observation is not None:
        observed, confidence = observation
        eligible |= (observed > 0) & (confidence > 0)
    if observation is not None or cover.low_mixture or dry_herb_view is not None:
        eligible &= ~reserved_routes(cover.source, xy, pitch, bounds)
        for name, geometry in cover.overrides:
            if name in (None, "settlement", "water"):
                eligible &= ~shapely.intersects_xy(geometry, *xy.T)
    if not eligible.any():
        return None
    border = distance_transform_edt(
        np.pad(eligible.reshape(shape), 1), sampling=pitch[::-1]
    )[1:-1, 1:-1]
    edge_cells = 2.8 if abundance is None else 1.25
    weight = smooth_ramp(border, 0, edge_cells * max(pitch))
    weight[[0, -1], :] = 0
    weight[:, [0, -1]] = 0
    selected = weight.ravel() > 0
    if dry_herb_view is not None:
        fraction, dry, forbs = dry_herb_fields(cover.source, xy[selected], seed, straw)
    else:
        fraction, dry = sward_fields(cover.source, xy[selected], seed, straw)
        forbs = cover.forb_share(xy[selected], seed) if observation is not None and cover.low_mixture else 0
    green = np.asarray(SURFACES["grass blades"][0])
    litter = np.asarray(SURFACES[STRAW_BLADES][0])
    leaf = green + dry[:, None] * (litter - green)
    herb = np.asarray(SURFACES[FORB_LEAVES][0])
    if dry_herb_view is not None:
        green_herb = np.asarray(SURFACES[DRY_GROUND_FORB][0])
        cured_herb = np.asarray(SURFACES[CURED_GROUND_FORB][0])
        herb = green_herb + dry[:, None] * (cured_herb - green_herb)
        # Effective plant footprint areas include the low leaves and standing residue.
        graminoid_area = (1 - forbs) * 0.002
        herb_area = forbs * 0.008
        optical_area = graminoid_area + herb_area
        forbs = herb_area / optical_area
    leaf += np.asarray(forbs)[..., None] * (herb - leaf)
    alpha = weight.ravel()[selected]
    if dry_herb_view is not None:
        distance = ground_detail_distance(xy[selected], *dry_herb_view)
        probability = open_grass_probability(land[selected], abundance)
        unresolved = fraction * probability * (1 - ground_geometry_share(distance))
        alpha *= -np.expm1(-optical_area * CANDIDATE_ROOTS_M2 * unresolved)
        # The premultiplied colour for very sparse patches is often below 1/255.
        pixels = np.zeros((*shape, 4), dtype=np.float32)
        pixels.reshape(-1, 4)[selected] = np.column_stack((leaf * alpha[:, None], alpha))
        return pixels
    elif abundance is None:
        soil = np.asarray(SURFACES["ground"][0])
        colour = soil + fraction[:, None] * (leaf - soil)
    else:
        # Let the uncovered fraction retain the fitted substrate colour.
        colour = leaf
        alpha *= fraction * abundance
        if observation is not None:
            alpha += confidence[selected] * (observed[selected] - alpha)
    pixels = np.zeros((*shape, 4), dtype=np.uint8)
    pixels.reshape(-1, 4)[selected] = np.rint(
        255 * np.column_stack((colour * alpha[:, None], alpha))
    )
    return pixels


def fynbos_landscape(cover, seed):
    coarse = fynbos_raster(cover, seed, LANDSCAPE_REACH_M, CELLS_PER_DEGREE)
    if coarse is None:
        return None
    fine = fynbos_raster(cover, seed, 142.0, 120_000)
    _, rock_surfaces = SANDSTONE_RECIPES[PENINSULA_SANDSTONE_UNIT]
    materials = LANDSCAPE_MATERIALS | {
        "distant terrain", "forest floor", "regional wood", *rock_surfaces.values()
    }
    return LandscapeCover(
        *coarse, materials, CoverDetail(*fine, (90, 130)) if fine is not None else None
    )


def fynbos_raster(cover, seed, reach, resolution):
    window = raster_window(cover, reach_m=reach, cells_per_degree=resolution)
    if window is None:
        return None
    points, pitch, transform = window
    if min(points.shape[:2]) < 2:
        return None
    xy = points.reshape(-1, 2)
    strength = fynbos.habitat(cover, xy)
    if not strength.any():
        return None
    bounds = (*(points[0, 0] - pitch / 2), *(points[-1, -1] + pitch / 2))
    eligible = (strength > 0) & ~reserved_routes(cover.source, xy, pitch, bounds)
    height = cover.source.covered_height(xy).reshape(points.shape[:2])
    north, east = np.gradient(height, *pitch[::-1])
    grade = np.nan_to_num(np.hypot(north, east).ravel(), nan=0.72)
    selected = xy[eligible]
    abundance = fynbos.patch_cover(cover.source, selected, strength[eligible], grade[eligible], seed)
    variation = patch_density(cover.source, selected, seed ^ 0xC71E, scale=0.92)
    leaves = np.array((0.079, 0.109, 0.034))
    brown = np.array((0.151, 0.124, 0.060))
    colour = leaves + (brown - leaves) * (0.25 + 0.65 * variation[:, None])
    weight = np.clip(0.94 * abundance**0.77, 0, 0.96)
    pixels = np.zeros((len(xy), 4))
    pixels[eligible] = np.column_stack((colour * weight[:, None], weight))
    pixels = gaussian_filter(pixels.reshape(*points.shape[:2], 4), (0.58, 0.58, 0), mode="constant")
    pixels[[0, -1], :] = 0
    pixels[:, [0, -1]] = 0
    return np.rint(pixels * 255).astype(np.uint8), transform


def claypan_landscape(cover, seed):
    window = raster_window(
        cover, "observed_vegetation", reach_m=370, cells_per_degree=300_000
    )
    if window is None:
        return None
    points, pitch, transform = window
    xy = points.reshape(-1, 2)
    basin = getattr(cover.source, "dry_basin_footprint", None)
    if basin is not None:
        shapely.prepare(basin)
        mapped = shapely.intersects_xy(basin, *xy.T)
    else:
        lon, lat = cover.coordinates(xy)
        units, _ = cover.atlas.observed_cells(lat, lon)
        mapped = cover.atlas.observation_mask(units, ANNUAL_SALTBUSH)
    if not mapped.any():
        return None
    shape = points.shape[:2]
    border = distance_transform_edt(
        np.pad(mapped.reshape(shape), 1), sampling=pitch[::-1]
    )[1:-1, 1:-1]
    weight = 0.86 * smooth_ramp(border, max(pitch), 13)
    picked = weight.ravel() > 0
    samples = xy[picked]
    warp = np.column_stack(
        [
            patch_density(cover.source, samples, seed ^ salt, scale=0.56)
            for salt in (0xADF3, 0xCB31)
        ]
    )
    irregular = samples + 2.3 * (warp - 0.5)
    grain = patch_density(cover.source, irregular, seed ^ 0x7859, scale=0.18)
    scald = patch_density(cover.source, irregular, seed ^ 0x01D4, scale=0.39)
    drift = patch_density(cover.source, samples, seed ^ 0xE4C1, scale=1.1)
    pale = smooth_ramp(0.53 * grain + 0.40 * scald + 0.07 * drift, 0.25, 0.75)
    dark_clay = np.array([0.110, 0.118, 0.073])
    pale_clay = np.array([0.480, 0.450, 0.281])
    clay = dark_clay + pale[:, None] * (pale_clay - dark_clay)
    alpha = weight.ravel()[picked]
    pixels = np.zeros((*shape, 4), dtype=np.uint8)
    pixels.reshape(-1, 4)[picked] = np.rint(
        255 * np.column_stack((clay * alpha[:, None], alpha))
    )
    materials = frozenset(("ground", "regional soil", "grass", "scrub", PALE_GRAVEL))
    return LandscapeCover(pixels, transform, materials)


def coastal_scrub_landscape(cover, footprint, seed, fractions=()):
    """Filter the same planted community into soil reflectance between crowns."""
    regional = coastal_scrub_raster(
        cover.source, footprint, seed, SCRUB_LANDSCAPE_REACH_M, 20_000, fractions,
    )
    if regional is None:
        return None
    near = coastal_scrub_raster(cover.source, footprint, seed, 270, 95_000, fractions)
    if near is None:
        # A remote stand can approach within the wide regional footprint while
        # the immediate ground still has no mapped scrub.
        near = np.zeros((1, 1, 4), dtype=np.uint8), regional[1]
    return LandscapeCover(
        *regional, frozenset((
            "ground", "regional soil", "grass", "meadow", "scrub", "forest floor",
            "regional wood", "distant terrain",
        )),
        CoverDetail(*near, (165, 235)),
    )


def coastal_scrub_raster(source, footprint, seed, reach, cells_per_degree, fractions):
    bounds = footprint.intersection(shapely.box(-reach, -reach, reach, reach))
    if bounds.is_empty:
        return None
    low, high = np.asarray(bounds.bounds).reshape(2, 2)
    padding = 3 * source.metres / cells_per_degree
    origin = np.array([source.lon, source.lat])
    window = geographic_cover_grid(
        source, origin + (low - padding) / source.metres,
        origin + (high + padding) / source.metres, cells_per_degree,
    )
    if window is None:
        return None
    points, pitch, transform = window
    xy = points.reshape(-1, 2)
    mapped = shapely.intersects_xy(bounds, *xy.T).reshape(points.shape[:2])
    if not mapped.any():
        return None
    inner = distance_transform_edt(np.pad(mapped, 1), sampling=pitch[::-1])[1:-1, 1:-1]
    border = smooth_ramp(inner[mapped], min(pitch) / 2, 10)
    locations = xy[mapped.ravel()]
    patches = scrub_patch(source, locations, seed, fractions)
    # Gaps and exposed mineral substrate are correlated with the patch field
    # used to place individual shrubs.
    leaves = smooth_ramp(patches, 0.18, 0.63)
    albedo = np.array((0.109, 0.097, 0.056)) + leaves[:, None] * (-0.064, -0.035, -0.032)
    alpha = border * (0.78 + 0.21 * leaves)
    distance = np.linalg.norm(locations, axis=1)
    alpha *= 1 - smooth_ramp(
        distance, SCRUB_LANDSCAPE_REACH_M - 380, SCRUB_LANDSCAPE_REACH_M,
    )
    pixels = np.zeros((*mapped.shape, 4), dtype=np.uint8)
    pixels[mapped] = np.rint(255 * np.column_stack((albedo * alpha[:, None], alpha)))
    return pixels, transform


def cliff_heath_landscape(heath):
    from outshine.vegetation.cliff_heath import HEATH_FORMS

    lower, upper = np.asarray(heath.footprint.bounds).reshape(2, 2)
    source = heath.source
    origin = np.array([source.lon, source.lat])
    colours = np.array([plant.MATERIALS[plant.FOLIAGE].colour for plant, _ in HEATH_FORMS.values()])

    def raster(cells_per_degree, lo, hi):
        margin = 2 / cells_per_degree
        points, _, transform = geographic_cover_grid(
            source, origin + lo / source.metres - margin,
            origin + hi / source.metres + margin, cells_per_degree,
        )
        xy = points.reshape(-1, 2)
        active = shapely.intersects_xy(heath.footprint, *xy.T)
        pixels = np.zeros((len(xy), 4), dtype=np.uint8)
        if active.any():
            cover, mix = heath.field(xy[active])
            pixels[active] = np.rint(255 * np.column_stack(((mix @ colours) * cover[:, None], cover)))
        return pixels.reshape(*points.shape[:2], 4), transform

    regional = raster(16_000, lower, upper)
    low, high = np.maximum(lower, -292), np.minimum(upper, 292)
    fine = raster(42_000, low, high) if np.all(low < high) else (np.zeros((1, 1, 4), "u1"), regional[1])
    return LandscapeCover(
        *regional, frozenset(("ground", "regional soil", "grass", "meadow", "scrub",
                              "forest floor", "regional wood", "distant terrain")),
        CoverDetail(*fine, (150, 240)),
    )


def paramo_landscape(cover, eye, seed, tufts):
    reach = paramo.LANDSCAPE_REACH_M
    window = raster_window(cover, "worldcover", reach_m=reach, cells_per_degree=75_000)
    if window is None:
        return None
    points, _, transform = window
    xy = points.reshape(-1, 2)
    strength = paramo.suitability(cover, xy)
    if not strength.any():
        return None
    stand = paramo.grass_density(cover.source, xy, seed)
    distance = np.linalg.norm(xy - eye[:2], axis=1)
    weight = strength * (0.41 + 0.56 * stand) * (1 - smooth_ramp(distance, 145, reach))
    straw = 0.32 + 0.44 * patch_density(cover.source, xy, seed ^ 0x7A15, scale=0.83)
    colour = np.asarray(intermedia.GREEN_RGB) + straw[:, None] * (
        np.asarray(intermedia.DRY_RGB) - intermedia.GREEN_RGB
    )
    fields = np.column_stack((colour * weight[:, None], weight)).reshape(
        *points.shape[:2], 4
    )
    pixels = gaussian_filter(fields, (0.55, 0.55, 0), mode="constant")
    pixels[[0, -1], :] = 0
    pixels[:, [0, -1]] = 0
    detail = paramo_ground_detail(cover, seed, tufts)
    return LandscapeCover(np.rint(255 * pixels).astype(np.uint8), transform, detail=detail)


def paramo_ground_detail(cover, seed, tufts):
    window = raster_window(cover, "worldcover", reach_m=35.0, cells_per_degree=680_000)
    if window is None or not tufts:
        return None
    points, _, transform = window
    xy = points.reshape(-1, 2)
    organic = paramo.organic_soil(cover, xy)
    if not organic.any():
        return None
    positions = np.concatenate([placements for _, _, placements in tufts])
    reach = 0.36 * positions[:, 4]
    neighbours = min(len(positions), 4)
    distance, index = cKDTree(positions[:, :2]).query(
        xy, k=list(range(1, neighbours + 1))
    )
    relative = (distance / reach[index]).min(axis=1)
    skirt = 1 - smooth_ramp(relative, 0.36, 1.30)
    pockets, fines = paramo.soil_structure(cover.source, xy, seed)
    bare = np.array((0.074, 0.052, 0.034)) * (
        0.68 + 0.55 * pockets[:, None] + 0.24 * fines[:, None]
    )
    straw = np.array((0.240, 0.168, 0.081))
    litter = skirt * (0.44 + 0.56 * fines)
    colour = bare + litter[:, None] * (straw - bare)
    alpha = organic * (0.29 + 0.46 * skirt)
    fields = np.column_stack((colour * alpha[:, None], alpha)).reshape(
        *points.shape[:2], 4
    )
    fields[[0, -1], :] = 0
    fields[:, [0, -1], :] = 0
    return CoverDetail(np.rint(fields * 255).astype(np.uint8), transform, (15.0, 31.0))


def cerrado_landscape(cover, seed, *, dem=None, wet_banks=None):
    atlas = cover.atlas
    with_quartzite = (
        dem is not None
        and any(unit in atlas.geology_indices for unit in QUARTZITE_UNITS)
        and BALDIM_SOURCE in atlas.manifest["sources"]
    )
    coarse = cerrado_raster(
        cover, seed, dem=dem if with_quartzite else None, wet_banks=wet_banks
    )
    if coarse is None:
        return None
    fine = cerrado_raster(cover, seed, detail=True, wet_banks=wet_banks)
    materials = LANDSCAPE_MATERIALS | {"wetland", NATIVE_ROAD}
    if with_quartzite:
        materials |= {"distant terrain", "regional wood", "bare rock"}
    fade = (65.0, 92.0) if wet_banks is None else (140.0, 215.0)
    return LandscapeCover(
        *coarse,
        materials,
        CoverDetail(*fine, fade) if fine is not None else None,
    )


def cerrado_raster(cover, seed, *, detail=False, dem=None, wet_banks=None):
    if detail and wet_banks is not None:
        window = raster_window(cover, "worldcover", reach_m=235, cells_per_degree=95_000)
    elif detail:
        window = raster_window(
            cover, "worldcover", reach_m=105, cells_per_degree=288_000
        )
    elif dem is not None:
        window = raster_window(
            cover, "worldcover", reach_m=QUARTZITE_REACH_M, cells_per_degree=8000
        )
    else:
        window = raster_window(cover, "worldcover")
    if window is None:
        return None
    points, pitch, transform = window
    xy = points.reshape(-1, 2)
    land, regions = cover.land_cells(xy, include_wood=dem is not None)
    planted = cerrado.open_savanna(land, regions)
    if not planted.any() and dem is None and wet_banks is None:
        return None
    patch = cerrado.grass_patch(cover.source, xy[planted], seed)
    fraction = cerrado.grass_fraction(land[planted], patch)
    fresh = np.asarray(SURFACES[cerrado.GREEN_BLADES][0])
    dry = np.asarray(SURFACES[cerrado.DRY_BLADES][0])
    straw = cover.cerrado_straw
    shade = 0.55 + 0.28 * patch
    weight = 0.96 * fraction**0.54
    if detail:
        habitat = land[planted]
        sward = cerrado.sward_fraction(cover.source, xy[planted], habitat, patch, seed)
        straw = cerrado.sward_straw(straw, habitat)[:, None]
        fresh = fresh * (0.78, 1.13, 0.87)
        shade += 0.26 * (sward - 0.40)
        weight = np.clip(weight + 0.66 * (sward - 0.57 * fraction), 0, 0.99)
    colour = (fresh + straw * (dry - fresh)) * shade[:, None]
    fields = np.zeros((len(xy), 4))
    fields[planted] = np.column_stack((colour * weight[:, None], weight))
    if wet_banks is not None:
        indices, wet = wet_bank_reflectance(cover, wet_banks, points, pitch, seed)
        fields[indices] = wet + fields[indices] * (1 - wet[:, 3:4])
    if dem is not None:
        rows, rock = quartzite_cover(cover, dem, xy, land, seed)
        fields[rows] = rock + fields[rows] * (1 - rock[:, 3:4])
    filtered = gaussian_filter(
        fields.reshape(*points.shape[:2], 4), (0.64, 0.64, 0), mode="constant"
    )
    filtered[[0, -1], :, :] = 0
    filtered[:, [0, -1], :] = 0
    return np.rint(255 * filtered).astype(np.uint8), transform


def wet_bank_reflectance(cover, banks, points, pitch, seed):
    xy = points.reshape(-1, 2)
    indices = np.flatnonzero(shapely.contains_xy(banks, *xy.T))
    sample = xy[indices]
    bounds = (*(points[0, 0] - pitch / 2), *(points[-1, -1] + pitch / 2))
    available = ~reserved_routes(cover.source, sample, pitch, bounds)
    if cover.exclusion is not None:
        available &= ~shapely.intersects_xy(cover.exclusion, *sample.T)
    indices, sample = indices[available], sample[available]
    near_edge = shapely.distance(banks.boundary, shapely.points(sample))
    patches = patch_density(cover.source, sample, seed ^ 0x870A, scale=2.2)
    soil = np.array([0.073, 0.048, 0.029])
    fresh_growth = np.array([0.047, 0.083, 0.030])
    colour = soil + (0.24 + 0.73 * patches[:, None]) * (fresh_growth - soil)
    weight = (0.69 + 0.25 * patches) * smooth_ramp(near_edge, 0, 3.8)
    return indices, np.column_stack((colour * weight[:, None], weight))


def steppe_landscape(cover, seed):
    window = raster_window(cover, "worldcover")
    if window is None:
        return None
    points, pitch, transform = window
    xy = points.reshape(-1, 2)
    land, ecoregion = cover.land_cells(xy)
    fraction = sward_fraction(
        grass_fraction(cover.source, xy, land, ecoregion, seed), land, ecoregion
    )
    allowed = (fraction > 0) & np.isin(ecoregion, STEPPE_ECOREGIONS)
    border = distance_transform_edt(
        np.pad(allowed.reshape(points.shape[:2]), 1), sampling=pitch[::-1]
    )[1:-1, 1:-1]
    weight = 0.91 * smooth_ramp(border.ravel(), 0, 22)
    soil = np.asarray(SURFACES["ground"][0])
    dry = cover.steppe_straw
    green = np.array((0.069, 0.131, 0.040))
    straw = np.array((0.159, 0.139, 0.063))
    colour = soil + fraction[:, None] * (green + dry * (straw - green) - soil)
    pasture = (land == 30) & (ecoregion == SELENGE_ORKHON_FOREST_STEPPE)
    if pasture.any():
        green = np.array((0.043, 0.099, 0.022))
        straw = np.array((0.143, 0.130, 0.056))
        colour[pasture] = soil + fraction[pasture, None] * (
            green + dry * (straw - green) - soil
        )
    rgba = np.column_stack((colour * weight[:, None], weight))
    return LandscapeCover(
        np.rint(255 * rgba.reshape(*points.shape[:2], 4)).astype(np.uint8),
        transform,
        LANDSCAPE_MATERIALS | {NATIVE_ROAD},
    )


def japanese_landscape(cover, seed):
    window = raster_window(cover, "observed_vegetation")
    if window is None:
        return None
    points, pitch, transform = window
    xy = points.reshape(-1, 2)
    land, _ = cover.land_cells(xy, include_wood=True)
    bog, grass = cover.japanese_communities(xy, land)
    bounds = (*(points[0, 0] - pitch / 2), *(points[-1, -1] + pitch / 2))
    occupied = reserved_routes(cover.source, xy, pitch, bounds)
    weight = np.where(~occupied, np.select((bog, grass), (0.84, 0.72)), 0.0)
    rgb = open_ground_colour(cover.source, xy, bog, seed)
    fields = np.column_stack((rgb * weight[:, None], weight)).reshape(
        *points.shape[:2], 4
    )
    filtered = gaussian_filter(fields, (0.91, 0.91, 0), mode="constant")
    filtered[[0, -1], :, :] = 0
    filtered[:, [0, -1], :] = 0
    return LandscapeCover(
        np.rint(255 * filtered).astype(np.uint8),
        transform,
        LANDSCAPE_MATERIALS | {"wetland", "forest floor", "regional wood"},
    )


def geology_landscape(cover, seed):
    window = raster_window(cover, "geology")
    if window is None:
        return None
    points, pitch, transform = window
    xy = points.reshape(-1, 2)
    lon, lat = cover.coordinates(xy)
    units = cover.atlas.geology_cells(lat, lon)
    bedrock = cover.atlas.geology_mask(units, BEDROCK)
    weathered = cover.atlas.geology_mask(units, RESIDUUM)
    observations, _ = cover.atlas.observed_cells(lat, lon)
    bare = cover.atlas.observation_mask(observations, OUTCROPS)
    weight = np.select((bedrock & bare, bedrock, weathered), (0.67, 0.21, 0.12))
    bounds = (*(points[0, 0] - pitch / 2), *(points[-1, -1] + pitch / 2))
    weight[reserved_routes(cover.source, xy, pitch, bounds)] = 0
    shade = patch_density(cover.source, xy, seed ^ 0x9584, scale=27)
    base = np.where(
        bedrock[:, None],
        SURFACES[ROCK_MATERIAL][0],
        SURFACES["mojave gravelly sand"][0],
    )
    grey = base * (0.82 + 0.27 * shade[:, None])
    fields = np.column_stack((grey * weight[:, None], weight)).reshape(
        *points.shape[:2], 4
    )
    filtered = gaussian_filter(fields, (0.92, 0.92, 0), mode="constant")
    filtered[[0, -1], :, :] = 0
    filtered[:, [0, -1], :] = 0
    return LandscapeCover(np.rint(255 * filtered).astype(np.uint8), transform)
