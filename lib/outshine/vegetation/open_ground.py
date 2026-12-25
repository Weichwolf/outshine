"""Shared procedural abundance and seasonal composition on open terrain."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple

import numpy as np
import shapely

from outshine.geometry.geodesy import ecef, local_metric
from outshine.geometry.mesh_buffers import ordered_rows
from outshine.geometry.point_grid import PolygonGrid, rectangle_coverage
from outshine.geometry.segment_crossings import (
    grid_distances,
    segment_distance,
    segment_index,
)
from outshine.sources.elevation import Elevation
from outshine.terrain.cover_cache import cached_cover, cover_key
from outshine.terrain.natural_substrate import NaturalSubstrate
from outshine.terrain.site import DEMHeights, sample_site
from outshine.vegetation.canopy_light import (
    STAND_LIGHT_BLEND_M,
    StandGroundLight,
    canopy_litter_cover,
    grass_light_response,
)
from outshine.vegetation.graminoid import graminoid_tuft_mesh
from outshine.vegetation.grass_season import sward_response
from outshine.vegetation.meadow import coarse_tuft, meadow_tuft, short_tuft
from outshine.vegetation.observed_low import forb_clump
from outshine.vegetation.plant_sites import earth_patterns
from outshine.vegetation.shoot_proxy import grass_strips
from outshine.vegetation.woodland_herbs import (
    WOODLAND_HERB_FORMS,
    small_herb,
    woodland_herb_mixture,
    woodland_herb_template,
)
from outshine.water.shore_grade import smoothstep
from outshine.weather.climate_normals import ClimateNormals, root_zone_kernel

OPEN_ROOTS_M2 = 30.0
OPEN_GROUND_REACH_M = 80.0
FULL_GEOMETRY_REACH_M = 24.0
OPEN_GROUND_SCALE = (0.62, 1.30)
GRASS_COARSE_REACH_M = (40.0, 49.0)
SHORT_TUFT_FRACTION = 0.38
GRASS_OPTICAL_AREA_M2 = 0.045
TALL_GRASS_OPTICAL_AREA_M2 = 0.057
HERB_OPTICAL_AREA_M2 = 0.048
PROJECTION_COSINES = np.array((0.15, 0.24, 0.37, 0.54, 0.75, 0.90, 1.0))
PROJECTION_AZIMUTHS = np.arange(8) * (2 * np.pi / 8)
BASAL_TURF_ROOTS_M2 = 520.0
BASAL_TURF_REACH_M = 17.0
BASAL_TURF_MAX_DEPTH = 3.75
BASAL_TURF_SCALE_SPAN = 0.52
WOODLAND_HERB_ROOTS_M2 = 58.0
WOODLAND_HERB_REACH_M = 20.0
WOODLAND_HERB_SCALE = (0.64, 1.16)
OPEN_GROUND_SOIL_SUPPORTS = frozenset(("grass", "meadow", "scrub"))
SLOPE_PROBE_M = 7.0
LANDFORM_PROBE_M = 76.0
BANK_INFLUENCE_M = 34.0


class OpenGroundSample(NamedTuple):
    abundance: np.ndarray
    straw: np.ndarray
    herbs: np.ndarray
    turf: np.ndarray
    elevation: np.ndarray
    woodland_herbs: np.ndarray | float = 0.0
    # Shares of projected foliage depth, with the generic form as the fallback.
    woodland_herb_mix: np.ndarray | None = None
    minerals: np.ndarray | None = None
    tall_grass: np.ndarray | float = 0.0
    litter: np.ndarray | None = None


def _ground_field_key(habitat, elevation):
    """Identify ordinary scene inputs before sampling the view-independent plant field."""
    source = habitat.source
    light = habitat.canopy_light
    # Custom height detail and exclusion functions have no replay contract.
    if (
        getattr(source, "cover_cache", None) is None or elevation.detail is not None
        or habitat.woodland_herb_exclusion is not None or habitat.climate is None
        or habitat.substrate is None or habitat.substrate.elevation is not elevation
        or habitat.inland_water is None or not isinstance(light, StandGroundLight)
        or light.crowns.cache is None
    ):
        return None
    # Revise when changing terrain probes, stand establishment or plant response.
    recipe = (
        "ground-habitat-v4" if root_zone_kernel.get() is None else "ground-habitat-compute-v4",
        tuple(source.metres), source.datum,
        sorted((tile, row["sha256"]) for tile, row in elevation.receipts.items()),
        habitat.climate.digest, habitat.climate.surface_digest, habitat.seed, habitat.substrate.seed,
        habitat.season_month, habitat.snow_depth_m, SLOPE_PROBE_M, LANDFORM_PROBE_M, BANK_INFLUENCE_M,
        light.crowns.stand_key.hexdigest(), light.stocked_transmission, STAND_LIGHT_BLEND_M,
    )
    boundaries = (habitat.water, habitat.inland_water, light.coverage)
    return cover_key(source, recipe, (np.frombuffer(area.wkb, dtype=np.uint8) for area in boundaries))


def sample_ground_field(habitat, xy, *, dry=False, openness=None):
    """Share exact plant samples between views, leaving optical transfer to the camera."""
    def evaluate():
        if openness is not None:
            return habitat.sample(xy, dry=dry, openness=openness)
        return habitat.sample(xy, dry=True) if dry else habitat.sample(xy)

    key = getattr(habitat, "field_key", None)
    if key is None or not len(xy):
        return evaluate()
    forms = len(WOODLAND_HERB_FORMS)

    def build():
        sample = evaluate()
        mix = sample.woodland_herb_mix
        # A real mixture sums to one. Zero columns retain the generic fallback.
        if mix is None:
            mix = np.zeros((len(xy), forms))
        return np.column_stack((
            sample.abundance, sample.straw, sample.herbs, sample.turf, sample.elevation,
            sample.woodland_herbs, sample.tall_grass, sample.litter, sample.minerals, mix,
        ))

    inputs = (xy,) if openness is None else (xy, np.asarray(openness))
    field = cached_cover(habitat.source, key, inputs, (len(xy), 10 + forms), np.float64, build)
    mix = field[:, 10:]
    return OpenGroundSample(
        *field[:, :6].T, np.ascontiguousarray(mix) if mix.any() else None,
        np.ascontiguousarray(field[:, 8:10]), field[:, 6], field[:, 7],
    )


SURFACE_CACHE_MIN = 2048
SURFACE_BATCH = 16_384


def small_surface_weights(source, patches, substrate, habitat):
    """Batch subthreshold patches by precision, keeping larger cache keys independent."""
    batches = {}
    sampled = {}

    def sample(rows):
        points = [patches[i] for i in rows]
        weights = surface_weights(source, np.concatenate(points), substrate, habitat)
        offsets = np.cumsum([len(part) for part in points[:-1]])
        sampled.update(zip(rows, np.split(weights, offsets), strict=True))

    for i, xy in patches.items():
        if not 0 < len(xy) < SURFACE_CACHE_MIN:
            continue
        rows, count = batches.get(xy.dtype, ([], 0))
        if count + len(xy) > SURFACE_BATCH:
            sample(rows)
            rows, count = [], 0
        rows.append(i)
        batches[xy.dtype] = rows, count + len(xy)
    for rows, _ in batches.values():
        sample(rows)
    return sampled


def surface_weights(source, xy, substrate, habitat=None):
    """Sample mineral and litter fractions before adding fitted road shoulders."""
    shape = (len(xy), 3 if habitat is not None else 2)
    if substrate is None:
        return np.zeros(shape, dtype=np.float32)

    def build():
        weights = np.empty(shape, dtype=np.float32)
        for start in range(0, len(xy), SURFACE_BATCH):
            batch = slice(start, start + SURFACE_BATCH)
            # Cut triangles repeat horizontal corners. Probe each position
            # once, then restore draw order before fitting the shoulders.
            points = xy[batch]
            first, inverse = ordered_rows(points)
            if len(first) < len(points):
                points = points[first]
            else:
                inverse = slice(None)
            lon, lat = (points / source.metres + [source.lon, source.lat]).T
            weights[batch, :2] = substrate.sample(lat, lon)[inverse]
            if habitat is not None:
                litter = canopy_litter_cover(habitat.canopy_light(points))
                weights[batch, 2] = litter[inverse]
        return weights

    if (
        habitat is None or habitat.field_key is None or len(xy) < SURFACE_CACHE_MIN
        or habitat.source is not source or habitat.substrate is not substrate
    ):
        return build()
    return cached_cover(source, ("surface-weights-v1", habitat.field_key), (xy,), shape, np.float32, build)


def open_ground_geometry_share(distance):
    fade = (OPEN_GROUND_REACH_M - distance) / (OPEN_GROUND_REACH_M - FULL_GEOMETRY_REACH_M)
    return smoothstep(np.clip(fade, 0, 1))


def forb_detail_share(distance):
    """Stagger leaf refinement across the near field without changing stature."""
    return np.clip((12.0 - distance) / 6.0, 0, 1)


def open_ground_stature(abundance):
    return 0.82 + 0.48 * abundance


def grass_optical_area(tall_grass):
    return GRASS_OPTICAL_AREA_M2 + (TALL_GRASS_OPTICAL_AREA_M2 - GRASS_OPTICAL_AREA_M2) * tall_grass


@cache
def tall_grass_tuft(coarse):
    blades = graminoid_tuft_mesh(
        0xD42C, 5 if coarse else 12, 2 if coarse else 3,
        length_m=(0.43, 0.78), width_m=(0.010, 0.021) if coarse else (0.0055, 0.013),
        lean_rad=(0.04, 0.26), bend_rad=(-1.18, -0.09),
    )
    return blades["vertices"], blades["faces"]


TUFT_TABLE = Path(__file__).with_name("data") / "tuft-projections-1.json"


def tuft_projection_key(geometry):
    """Ignore platform roundoff in plant coordinates, retaining topology and sampling."""
    vertices, faces = geometry
    nanometres = np.rint(vertices * 1e9).astype("<i8")
    digest = sha256()
    for values in (nanometres, faces, PROJECTION_COSINES, PROJECTION_AZIMUTHS):
        digest.update(repr((values.shape, values.dtype.str)).encode())
        digest.update(np.ascontiguousarray(values))
    return digest.hexdigest()


@cache
def _tuft_table():
    return json.loads(TUFT_TABLE.read_text(encoding="utf-8"))


def projected_tuft_area(geometry):
    baked = _tuft_table().get(tuft_projection_key(geometry))
    return measure_tuft_area(geometry) if baked is None else baked


def measure_tuft_area(geometry):
    """Average the union of leaf silhouettes per projected unit of ground."""
    vertices, faces = geometry
    azimuth = PROJECTION_AZIMUTHS
    axes = np.column_stack((np.cos(azimuth), np.sin(azimuth)))
    across = vertices[:, :2] @ axes.T
    along = vertices[:, :2] @ np.column_stack((-axes[:, 1], axes[:, 0])).T
    areas = []
    for cosine in PROJECTION_COSINES:
        height = along * cosine - vertices[:, 2, None] * np.sqrt(1 - cosine**2)
        projections = np.stack((across.T, height.T), axis=-1)
        leaves = shapely.polygons(projections[:, faces])
        area = [shapely.union_all(yaw[shapely.area(yaw) > 1e-10]).area for yaw in leaves]
        areas.append(np.mean(area) / cosine)
    return areas


@cache
def ground_tuft_areas(project=projected_tuft_area):
    def average(forms):
        return np.mean([project(form) for form in forms], axis=0)

    def rosettes(detailed):
        # Stature stays fixed, so mix once before interpolating for each ground sample.
        short, tall = (
            average(forb_clump(stature, i, detailed=detailed) for i in range(3))
            for stature in (True, False)
        )
        return SHORT_TUFT_FRACTION * short + (1 - SHORT_TUFT_FRACTION) * tall

    return (
        average(short_tuft(i) for i in range(3)),
        project(meadow_tuft(True)[0]),
        project(meadow_tuft(True)[1]),
        SHORT_TUFT_FRACTION * np.array(project(coarse_tuft()))
        + (1 - SHORT_TUFT_FRACTION) * np.array(project(coarse_tuft(True))),
        project(tall_grass_tuft(False)),
        project(tall_grass_tuft(True)),
        rosettes(False),
        rosettes(True),
    )


def unresolved_stem_fractions(distance, view_cosine, tall_grass=0.0):
    """Keep the optical area the actual meshes do not cover at this angle."""
    remaining = np.ones(distance.shape + (2,))
    active = distance < OPEN_GROUND_REACH_M
    if not active.any():
        return remaining.T
    view = view_cosine[active]
    short, tall, flat, coarse, bunch, coarse_bunch, forb, near_forb = (
        np.interp(view, PROJECTION_COSINES, area) for area in ground_tuft_areas()
    )
    distance = distance[active]
    tall = np.where(distance > FULL_GEOMETRY_REACH_M, flat, tall)
    start, end = GRASS_COARSE_REACH_M
    coarse_share = np.clip((distance - start) / (end - start), 0, 1)
    grass_area = SHORT_TUFT_FRACTION * short + (1 - SHORT_TUFT_FRACTION) * tall
    grass_area += coarse_share * (coarse - grass_area)
    bunch_area = bunch + coarse_share * (coarse_bunch - bunch)
    tall_grass = np.broadcast_to(tall_grass, active.shape)[active]
    grass_area += tall_grass * (bunch_area - grass_area)
    forb_area = forb + forb_detail_share(distance) * (near_forb - forb)
    lo, hi = OPEN_GROUND_SCALE
    mean_scale_squared = (lo**2 + lo * hi + hi**2) / 3
    retained = open_ground_geometry_share(distance) * mean_scale_squared
    remaining[active, 0] -= np.minimum(1, retained * grass_area / grass_optical_area(tall_grass))
    remaining[active, 1] -= np.minimum(1, retained * forb_area / HERB_OPTICAL_AREA_M2)
    return remaining.T


def basal_turf_root_fraction(sample):
    grass = sample.turf * (1 - 0.35 * sample.herbs)
    rooted = smoothstep(np.clip((grass - 0.14) / 0.38, 0, 1))
    closed = smoothstep(np.clip((grass - 0.50) / 0.35, 0, 1))
    return 0.44 * rooted + 0.56 * closed


def basal_turf_area_fraction(straw):
    return 1 - 0.50 * straw


def basal_turf_depth(sample):
    return BASAL_TURF_MAX_DEPTH * basal_turf_root_fraction(sample) * basal_turf_area_fraction(sample.straw)


def basal_turf_geometry_share(distance, snow_depth_m):
    # Use the same ranked roots for placement and optical transfer. Resolve
    # the dense lower canopy at walking distance and retain a fifth beyond it.
    near = smoothstep(np.clip((8.0 - distance) / 5.0, 0, 1))
    middle = smoothstep(np.clip((BASAL_TURF_REACH_M - distance) / 10, 0, 1))
    emerged = smoothstep(np.clip((0.065 - snow_depth_m) / 0.045, 0, 1))
    return (0.8 * near + 0.2 * middle) * emerged


@cache
def basal_tuft():
    # Negative curvature continues the outward lean in the blade frame.
    blades = graminoid_tuft_mesh(
        0x81C6, 10, 2, length_m=(0.065, 0.128), width_m=(0.004, 0.009),
        lean_rad=(0.18, 0.63), bend_rad=(-1.35, -0.55),
    )
    return blades["vertices"], blades["faces"]


def small_shoot(name, vertices, faces):
    """Only substitute a template when the original geometry is still intact."""
    points, triangles = basal_tuft()
    if vertices is points and faces is triangles:
        return grass_strips(points)
    return small_herb(name, vertices, faces)


@cache
def basal_turf_projected_depth():
    """Depth of fully established turf at each sampled viewing angle."""
    area = np.asarray(projected_tuft_area(basal_tuft()))
    mean_area_scale = 1 + BASAL_TURF_SCALE_SPAN**2 / 12
    return BASAL_TURF_ROOTS_M2 * area * mean_area_scale


def resolved_turf_fraction(distance, view_cosine, snow_depth_m):
    resolved = basal_turf_geometry_share(distance, snow_depth_m)
    active = resolved > 0
    if active.any():
        depth = np.interp(view_cosine[active], PROJECTION_COSINES, basal_turf_projected_depth())
        resolved[active] *= np.minimum(1, depth / BASAL_TURF_MAX_DEPTH)
    return resolved


def woodland_herb_light(openness):
    light = smoothstep(np.clip((openness - 0.04) / 0.20, 0, 1))
    shelter = 1 - smoothstep(np.clip((openness - 0.64) / 0.34, 0, 1))
    return light * shelter


def woodland_herb_geometry_share(distance):
    return smoothstep(np.clip((WOODLAND_HERB_REACH_M - distance) / 12.0, 0, 1))


@cache
def woodland_herb_projected_depth(form=0):
    """Normal-incidence depth of the herb layer at full root density."""
    parts, _ = woodland_herb_template(form)
    vertices, faces = parts[WOODLAND_HERB_FORMS[form].leaf]
    leaves = shapely.polygons(vertices[faces, :2])
    area = shapely.union_all(leaves[shapely.area(leaves) > 1e-10]).area
    lo, hi = WOODLAND_HERB_SCALE
    return WOODLAND_HERB_ROOTS_M2 * area * (lo**2 + lo * hi + hi**2) / 3


@cache
def woodland_herb_root_multipliers():
    """Root rates that produce the reference depth with each form's leaf area."""
    depths = np.array([woodland_herb_projected_depth(i) for i in range(len(WOODLAND_HERB_FORMS))])
    return depths[0] / depths


def _bank_candidates(index, points, limits):
    # Bound the broad phase even if every edge overlaps every cell.
    batch = max(1, (1 << 20) // len(index))
    groups, edges = [], []
    total = 0
    for start in range(0, len(points), batch):
        part = slice(start, start + batch)
        group, edge = index.query(points[part], predicate="dwithin", distance=limits[part])
        total += len(edge)
        if total > 1 << 20:
            return None
        groups.append(group + start)
        edges.append(edge)
    return np.concatenate(groups), np.concatenate(edges)


def _bank_reach(index, edges, xy, origin, span):
    """Mark cells inside any expanded segment envelope, including both endpoints."""
    step = BANK_INFLUENCE_M
    shape = np.floor(span / step) + 1
    if len(xy) < 2048 or len(edges) > 1 << 20 or not 64 <= np.prod(shape) <= min(len(xy) * 4, 1 << 20):
        return None
    # Mark rectangles by their four corners. Two prefix sums cover even
    # long segments without enumerating every cell along each shoreline.
    bounds = shapely.bounds(index.geometries[edges])
    bounds += np.array([-step, -step, step, step])
    size = shape.astype(np.intp)
    lower = np.clip(np.floor((bounds[:, :2] - origin) / step), 0, size).astype(np.intp)
    upper = np.clip(np.floor((bounds[:, 2:] - origin) / step) + 1, 0, size).astype(np.intp)
    grid = rectangle_coverage(size, lower, upper)
    return grid[tuple(np.floor((xy - origin) / step).astype(np.intp).T)]


def _dense_bank_distances(index, xy):
    """Share nearest-edge searches across dense ground samples in local metres."""
    if len(xy) < 2048 or not 0 < len(index) <= 1 << 20:
        return None
    origin = xy.min(axis=0)
    span = xy.max(axis=0) - origin
    # Aim for sixteen samples per cell, without widening distant searches.
    step = np.clip(4 * np.sqrt(np.prod(span) / len(xy)), 2.0, 8.0)
    shape = np.floor(span / step) + 1
    if not np.isfinite(shape).all() or np.prod(shape) > len(xy) / 2:
        return None

    x, y = np.floor((xy - origin) / step).astype(np.intp).T
    width = int(shape[1])
    cells, owner = np.unique(x * width + y, return_inverse=True)
    centres = origin + (np.column_stack(divmod(cells, width)) + 0.5) * step
    points = shapely.points(centres)
    # From centre to sample and back costs at most one cell diagonal.
    # Round up so even equally near edges at the opposite corner qualify.
    pad = 1.5 * step
    reach = BANK_INFLUENCE_M + pad
    (hits, _), nearest = index.query_nearest(
        points, max_distance=reach, all_matches=False, return_distance=True,
    )
    limits = np.zeros(len(points))
    limits[hits] = np.minimum(nearest + pad, reach)

    candidates = _bank_candidates(index, points, limits)
    if candidates is None:
        return None
    group, edge = candidates
    counts = np.bincount(group, minlength=len(points))
    sizes = counts[owner]
    pairs = sizes.sum()
    if pairs > min(1 << 21, 16 * len(xy)):
        return None

    # Expand each cell's edge list in sample order. Measure original points
    # against original segments, including all ties and the exact range cap.
    first = counts.cumsum() - counts
    rows = np.repeat(np.arange(len(xy)), sizes)
    slots = np.arange(pairs) + (first[owner] - (sizes.cumsum() - sizes))[rows]
    offsets = np.argsort(group, kind="stable")[slots]
    lines = index.geometries[edge]
    if np.all(shapely.get_num_coordinates(lines) == 2) and np.all(
        shapely.get_type_id(lines) == shapely.GeometryType.LINESTRING
    ):
        coords = shapely.get_coordinates(lines).reshape(-1, 4)
        x, y = xy.T
        distances = np.empty(pairs)
        for start in range(0, pairs, 65536):
            part = slice(start, start + 65536)
            samples = rows[part]
            distances[part] = segment_distance(x[samples], y[samples], *(c[offsets[part]] for c in coords.T))
    else:
        distances = shapely.distance(shapely.points(xy[rows]), lines[offsets])
    result = np.full(len(xy), BANK_INFLUENCE_M)
    np.minimum.at(result, rows, distances)
    return result


@dataclass(frozen=True, slots=True)
class OpenGroundHabitat:
    source: object
    height_at: object
    water: shapely.Geometry
    seed: int
    season_month: float
    climate: ClimateNormals | None = None
    canopy_light: Callable[[np.ndarray], np.ndarray] | None = None
    woodland_herb_exclusion: Callable[[np.ndarray], np.ndarray] | None = None
    snow_depth_m: float = 0.0
    inland_water: shapely.Geometry | None = None
    substrate: NaturalSubstrate | None = None
    field_elevation: Elevation | None = field(default=None, repr=False, compare=False)
    field_key: str | None = field(init=False, default=None, repr=False, compare=False)
    _water_grid: PolygonGrid = field(init=False, repr=False, compare=False)
    _banks: shapely.STRtree | None = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        water = self.water if self.inland_water is None else self.inland_water
        banks = None
        if not water.is_empty:
            shapely.prepare(water)
            if isinstance(water, (shapely.Polygon, shapely.MultiPolygon)):
                banks, _ = segment_index((water.boundary,))
            else:
                banks = shapely.STRtree(shapely.get_parts(water))
        object.__setattr__(self, "_banks", banks)
        object.__setattr__(self, "_water_grid", PolygonGrid(self.water))
        if self.field_elevation is not None:
            object.__setattr__(self, "field_key", _ground_field_key(self, self.field_elevation))

    def _bank_distance(self, xy, *, wet=None):
        """Distance to filled inland water, with only local shoreline edges in the search."""
        water = self.water if self.inland_water is None else self.inland_water
        if not len(xy):
            return np.empty(0)
        xy = np.asarray(xy, dtype=float)
        x, y = xy.T
        origin = np.array((x.min(), y.min()))
        end = np.array((x.max(), y.max()))
        bounds = shapely.box(*(origin - BANK_INFLUENCE_M), *(end + BANK_INFLUENCE_M))
        edges = self._banks.query(bounds)
        if not len(edges):
            # Without a shoreline crossing the box, the whole batch is on one side.
            wet = shapely.intersects_xy(water, *xy[0])
            return np.full(len(xy), 0.0 if wet else BANK_INFLUENCE_M)

        if wet is None:
            wet = shapely.intersects_xy(water, *xy.T)
        near = _bank_reach(self._banks, edges, xy, origin, end - origin)
        outside = np.flatnonzero(~wet if near is None else near & ~wet)
        distance = np.where(wet, 0., BANK_INFLUENCE_M)
        if not len(outside):
            return distance
        dry = xy[outside]
        # Only polygon banks are indexed as individual two-point segments.
        # The grid reports infinity beyond the moisture influence radius.
        if isinstance(water, (shapely.Polygon, shapely.MultiPolygon)):
            gaps = grid_distances(self._banks, dry, BANK_INFLUENCE_M)
            if gaps is not None:
                distance[outside] = np.minimum(gaps, BANK_INFLUENCE_M)
                return distance
        dense = _dense_bank_distances(self._banks, dry)
        if dense is not None:
            distance[outside] = dense
            return distance
        (hits, _), measured = self._banks.query_nearest(
            shapely.points(dry), max_distance=BANK_INFLUENCE_M,
            all_matches=False, return_distance=True,
        )
        distance[outside[hits]] = np.minimum(measured, BANK_INFLUENCE_M)
        return distance

    def _probe_heights(self, lat, lon):
        source = self.source
        origin = source.lon, source.lat
        if self.height_at is not None:
            points = local_metric(lon.ravel(), lat.ravel(), origin, source.metres)
            return self.height_at(points).reshape(lat.shape)

        return DEMHeights(self.field_elevation, source)(lat, lon)

    def water_mask(self, xy):
        return self._water_grid.test(xy)

    def sample(self, xy, *, dry=False, openness=None):
        origin = self.source.lon, self.source.lat
        longitude, latitude = (np.array(origin) + xy / self.source.metres).T
        longitude = (longitude + 180) % 360 - 180

        probe = self._probe_heights if self.height_at is not None else DEMHeights(self.field_elevation, self.source)
        if (
            self.height_at is None and type(self.field_elevation) is Elevation and self.field_elevation.detail is None
            and type(self.substrate) is NaturalSubstrate and self.substrate.elevation is self.field_elevation
            and probe.can_share_probes(latitude, longitude, max(SLOPE_PROBE_M, LANDFORM_PROBE_M))
            and np.array_equal(longitude, (longitude + 180) % 360 - 180)
        ):
            site, minerals = self.substrate.sample_with_site(
                latitude, longitude, SLOPE_PROBE_M, LANDFORM_PROBE_M, site_datum=self.source.datum,
            )
        else:
            site = sample_site(probe, latitude, longitude, SLOPE_PROBE_M, landform_m=LANDFORM_PROBE_M)
            minerals = self.substrate.sample(latitude, longitude) if self.substrate is not None else None
        height = site.height
        hollow = np.clip(site.hollow_m / 2.4, -1, 1)
        shelter = np.clip(site.shelter_m / 4.0, -1, 1)
        solar_exposure = site.solar_exposure
        earth = ecef(latitude, longitude, 0)

        # Vary unresolved soil retention at patch and stand scales.
        patch, stand, fine, coarse, herbs_patch = earth_patterns(
            earth, (self.seed ^ 0x83D7, 38.0), (self.seed ^ 0x24B7, 130.0),
            (self.seed ^ 0x3E79, 6.0), (self.seed ^ 0x94AF, 27.0), (self.seed ^ 0xECAA, 7.0),
        )
        retention = 0.32 * patch + 0.68 * stand - 0.5
        establishment = 0.58 + 0.92 * retention + 0.30 * shelter + 0.07 * hollow
        establishment -= 0.17 * solar_exposure
        occupancy = smoothstep(np.clip((establishment - 0.28) / 0.53, 0, 1))

        rootable = 1 - smoothstep(np.clip((site.grade - 0.29) / 0.72, 0, 1))
        if minerals is not None:
            rootable *= 1 - minerals @ np.array((0.56, 0.23))
        wet = np.zeros(len(xy), dtype=bool) if dry else self.water_mask(xy)
        land = np.isfinite(height) & ~wet
        bank = np.zeros(len(xy))
        if self._banks is not None:
            same_water = self.inland_water is None or self.inland_water is self.water
            distance = self._bank_distance(xy, wet=wet if same_water else None)
            bank = 1 - smoothstep(distance / BANK_INFLUENCE_M)

        elevation = np.nan_to_num(height) + self.source.datum
        if self.climate is None:
            warmth = 29 - 0.39 * np.abs(latitude) - 0.006 * elevation
            dry_belt = np.exp(-((np.abs(latitude) - 29) / 9.1) ** 2)
            moisture = 0.76 - 0.87 * dry_belt
            winter_phase = np.where(latitude < 0, 6, 0)
            winter = (1 + np.cos(np.pi * (self.season_month - 1.8 - winter_phase) / 6)) / 2
            dormant = winter**0.8 * (1 - dry_belt)
            seasonal_dryness = 0.0
            moisture += 0.09 * hollow + 0.12 * shelter
            moisture += 0.11 * retention - 0.08 * solar_exposure + 0.24 * bank
            growth = smoothstep(np.clip((moisture - 0.13) / 0.53, 0, 1))
            tall_capacity = 0.0
        else:
            normals = self.climate.root_zone(
                latitude, longitude, self.season_month,
                elevation_m=height + self.source.datum,
                capacity_mm=45 * (0.45 + 0.55 * np.nan_to_num(rootable)) * (1 + 0.35 * retention),
                infiltration=1 + 0.18 * hollow + 0.24 * shelter,
                exposure=1 + 0.23 * solar_exposure,
                runon_mm_day=1.1 * bank,
            )
            warmth = normals.warmest_temperature
            dormant = 1 - smoothstep(np.clip((normals.seasonal_temperature - 1.5) / 13.5, 0, 1))
            seasonal_dryness = 1 - smoothstep(np.clip((normals.water.seasonal_supply - 0.22) / 0.68, 0, 1))
            growth = smoothstep(np.clip((normals.water.annual_supply - 0.15) / 0.47, 0, 1))
            warmth_for_tall_grass = smoothstep(np.clip((normals.growing_temperature - 13) / 9, 0, 1))
            water_for_tall_grass = smoothstep(np.clip((normals.water.growing_use_mm - 300) / 650, 0, 1))
            tall_capacity = warmth_for_tall_grass * water_for_tall_grass
        growing_capacity = smoothstep(np.clip((warmth + 6) / 12, 0, 1))
        cure = 0.12 + 0.58 * (1 - growth) + 0.67 * dormant + 0.26 * seasonal_dryness
        cure = np.clip(cure + 0.25 * (0.60 - occupancy) + 0.10 * solar_exposure, 0, 1)
        sward, straw = sward_response(fine, coarse, cure)
        herbs = 0.07 + 0.23 * herbs_patch
        herbs = growth * (herbs + 0.17 * (1 - occupancy)) + (1 - growth) * herbs * 0.45
        rooting = np.where(land, growing_capacity * rootable, 0.0)
        if openness is None:
            openness = self.canopy_light(xy) if self.canopy_light is not None else 1.0
        shoot_light, turf_light = grass_light_response(openness)
        tall_light = smoothstep(np.clip((openness - 0.42) / 0.54, 0, 1))
        tall_grass = rooting * tall_capacity * tall_light * (0.30 + 0.66 * patch)
        shoots = rooting * growth * shoot_light
        abundance = shoots * np.minimum(sward * (0.20 + 1.47 * occupancy), 1)
        # Established low foliage can close over the soil before tall shoots fill in.
        turf_capacity = rooting * np.sqrt(growth) * turf_light
        turf = turf_capacity * (0.22 + 0.78 * occupancy)
        # Root-zone water already accounts for drainage on exposed crests.
        # Only the fallback without monthly water balance needs a retention estimate.
        closure = turf_capacity
        if self.climate is None:
            retained = 1 + 0.32 * np.minimum(shelter, 0)
            closure = rooting * growth * turf_light * retained
        closed_sward = smoothstep(np.clip((closure - 0.72) / 0.26, 0, 1))
        turf = np.maximum(turf, 0.92 * closed_sward)
        if self.climate is not None:
            # A continuous sward also carries upright blades. Add grass between
            # established herbs while preserving their expected root count.
            filled = np.maximum(abundance, shoots * sward * closed_sward)
            herbs *= np.divide(abundance, filled, out=np.ones_like(filled), where=filled > 0)
            abundance = filled
        light = woodland_herb_light(openness)
        emerged = smoothstep(np.clip((0.14 - self.snow_depth_m) / 0.12, 0, 1))
        woodland_herbs = (
            rooting * np.sqrt(growth) * light * (1 - 0.85 * dormant)
            * (0.08 + 0.86 * herbs_patch) * emerged
        )
        if self.woodland_herb_exclusion is not None:
            candidates = np.flatnonzero(woodland_herbs > 0)
            if candidates.size:
                woodland_herbs[candidates[self.woodland_herb_exclusion(xy[candidates])]] = 0
        woodland_mix = (
            woodland_herb_mixture(earth, warmth, growth, openness, self.seed)
            if woodland_herbs.any() else None
        )
        litter = None
        if self.substrate is not None and self.canopy_light is not None:
            litter = np.where(land, canopy_litter_cover(openness), 0)
        return OpenGroundSample(
            abundance, straw, herbs, turf, height, woodland_herbs, woodland_mix, minerals, tall_grass, litter,
        )
