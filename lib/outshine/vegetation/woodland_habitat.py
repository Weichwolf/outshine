"""Potential woodland from weather and terrain on the ordinary render path."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np
import shapely

from outshine.geometry.geodesy import ecef
from outshine.geometry.triangle_clip import clip_triangles
from outshine.sources.elevation import Elevation
from outshine.terrain.cover_cache import cached_cover
from outshine.terrain.natural_substrate import NaturalSubstrate
from outshine.terrain.site import DEMHeights, sample_site
from outshine.vegetation.plant_sites import earth_pattern
from outshine.water.shore_grade import smoothstep
from outshine.weather.climate_normals import (
    ClimateNormals,
    ClimateSample,
    root_zone_kernel,
)

WOODLAND_THRESHOLD = 0.56
WOODLAND_CLOSED_SCORE = 0.68
WOODLAND_SUPPORTED_SCORE = 0.65
WOODLAND_CELLS_PER_DEGREE = 1152
ROOTING_PROBE_M = 140.0
LANDFORM_PROBE_M = 380.0


class WoodlandSample(NamedTuple):
    score: np.ndarray
    conifer_share: np.ndarray


def conifer_share(climate: ClimateSample):
    # Cool summer climates favour needles, including dry temperate forests.
    dry = smoothstep(np.clip((0.72 - climate.annual_balance) / 0.32, 0, 1))
    return smoothstep(np.clip((20 + 8 * dry - climate.warmest_temperature) / 10, 0, 1))


def woodland_establishment(score):
    """Relative mature stem density from the treeline to a stocked stand."""
    return smoothstep(np.clip(
        (score - WOODLAND_THRESHOLD) / (WOODLAND_CLOSED_SCORE - WOODLAND_THRESHOLD), 0, 1,
    ))


def woodland_stocking(latitude, longitude, seed, needle_share):
    """Persistent opening and cohort structure inside the potential stand."""
    earth = ecef(latitude, (longitude + 180) % 360 - 180, 0)
    return woodland_stocking_ecef(earth, seed, needle_share)


def woodland_stocking_ecef(earth, seed, needle_share):
    return _stocking(_thinning(earth, seed), needle_share)


def _thinning(earth, seed):
    gap = earth_pattern(earth, seed ^ 0x5A32, 82.0)
    neighbourhood = earth_pattern(earth, seed ^ 0xA43D, 210.0)
    return smoothstep(np.clip((0.70 * gap + 0.30 * neighbourhood - 0.47) / 0.25, 0, 1))


def _stocking(thinning, needle_share):
    gap_depth = 0.48 + 0.38 * needle_share
    return 1 - gap_depth * thinning


@dataclass(frozen=True, slots=True)
class WoodlandHabitat:
    elevation: Elevation
    climate: ClimateNormals
    seed: int
    water_at: Callable[[np.ndarray, np.ndarray], np.ndarray] | None = None
    substrate: NaturalSubstrate | None = None
    field_source: object | None = field(default=None, repr=False, compare=False)

    def _field_recipe(self):
        # Custom terrain detail has no stable replay contract. Revise the
        # recipe when changing site probes, climate response or plant rules.
        if (
            getattr(self.field_source, "cover_cache", None) is None
            or self.elevation.detail is not None
            or self.substrate is None or self.substrate.elevation is not self.elevation
        ):
            return None
        return (
            "woodland-potential-v1" if root_zone_kernel.get() is None else "woodland-potential-compute-v1",
            self.seed, self.substrate.seed,
            ROOTING_PROBE_M, LANDFORM_PROBE_M,
            self.climate.digest, self.climate.surface_digest,
            sorted((tile, row["sha256"]) for tile, row in self.elevation.receipts.items()),
        )

    def sample(self, latitude, longitude):
        latitude, longitude = np.broadcast_arrays(latitude, longitude)
        shape = latitude.shape
        lat = latitude.ravel()
        lon = (longitude.ravel() + 180) % 360 - 180
        recipe = self._field_recipe() if len(lat) >= 4096 else None

        def build():
            # Bound the monthly water balance and terrain probes independently
            # of the number of visible stems or the horizon grid resolution.
            result = np.empty((2, len(lat)))
            for first in range(0, len(lat), 16384):
                batch = slice(first, first + 16384)
                result[:, batch] = self._potential(lat[batch], lon[batch])
            return result

        if recipe is None:
            score, needles = build()
        else:
            score, needles = cached_cover(
                self.field_source, recipe, (lat, lon), (2, len(lat)), np.float64, build,
            )
        # Water follows the current fitted shore, even on a habitat cache hit.
        if self.water_at is not None:
            wet = self.water_at(lat, lon)
            score[wet] = needles[wet] = 0
        return WoodlandSample(score.reshape(shape), needles.reshape(shape))

    def _potential(self, lat, lon):
        minerals = None
        if (
            type(self.substrate) is NaturalSubstrate and self.substrate.elevation is self.elevation
            and type(self.elevation) is Elevation and self.elevation.detail is None
            and np.array_equal(lon, (lon + 180) % 360 - 180)
        ):
            site, minerals = self.substrate.sample_with_site(lat, lon, ROOTING_PROBE_M, LANDFORM_PROBE_M)
        else:
            site = sample_site(DEMHeights(self.elevation), lat, lon, ROOTING_PROBE_M, landform_m=LANDFORM_PROBE_M)
            if self.substrate is not None:
                minerals = self.substrate.sample(lat, lon)
        height = site.height
        hollow = np.clip(site.hollow_m / 15.0, -1, 1)
        broad_hollow = np.clip(site.shelter_m / 45.0, -1, 1)
        convexity = -np.maximum(site.hollow_m / ROOTING_PROBE_M, site.shelter_m / LANDFORM_PROBE_M)
        crest = smoothstep(np.clip((convexity - 0.04) / 0.13, 0, 1))
        rooting = 1 - smoothstep(np.clip((site.grade - 0.42) / 0.52, 0, 1))
        anchorage_loss = 0.14
        retention = 1.0
        if minerals is not None:
            rock, fragments = minerals.T
            # On exposed crests, shallow ground also limits crown anchorage.
            # Fractured rock elsewhere can still support roots with adequate water.
            anchorage_loss = 0.14 + 0.65 * (rock + 0.45 * fragments)
            retention = 1 - 0.32 * rock - 0.13 * fragments
        rooting *= 1 - crest * anchorage_loss
        rooted = np.nan_to_num(rooting * retention)
        normals = self.climate.root_zone(
            lat, lon, 7,
            elevation_m=height,
            capacity_mm=56 + 69 * rooted + 200 * rooted**2,
            infiltration=1 + 0.18 * hollow + 0.10 * broad_hollow,
            exposure=1 + 0.23 * site.solar_exposure,
        )
        thermal = smoothstep(np.clip((normals.growing_temperature - 6.0) / 2.4, 0, 1))
        thermal *= smoothstep(np.clip((normals.thermal_days - 65.0) / 45.0, 0, 1))
        moisture = 1 - smoothstep(np.clip((normals.water.deficit_mm - 380.0) / 330.0, 0, 1))
        moisture *= 1 - smoothstep(np.clip(
            (normals.water.deficit_fraction - 0.50) / 0.28, 0, 1,
        ))
        # Summer stress can limit closure without forbidding woodland.
        # Require both growing-season uptake and a viable share of demand.
        uptake = smoothstep(np.clip((normals.water.growing_use_mm - 180.0) / 190.0, 0, 1))
        supply = smoothstep(np.clip((0.78 - normals.water.deficit_fraction) / 0.22, 0, 1))
        moisture = np.maximum(moisture, np.minimum(uptake, supply))
        earth = ecef(lat, lon, 0)
        landscape = earth_pattern(earth, self.seed ^ 0xF269, 1350.0)
        patches = earth_pattern(earth, self.seed ^ 0x7305, 260.0)
        relief = 0.14 * np.clip(site.relief_m / 32, 0, 1) * (1 - crest)
        variation = 0.20 + 0.82 * landscape + 0.29 * patches + relief
        capacity = thermal * moisture * rooting
        # Landscape noise can shape marginal woodland. On favourable sites,
        # retain enough stems for a stand and let crown spacing create gaps.
        support = smoothstep(np.clip((capacity - 0.68) / 0.30, 0, 1))
        score = np.maximum(capacity * variation, WOODLAND_SUPPORTED_SCORE * support)
        land = np.isfinite(height)
        climate = self.climate.sample(lat, lon, elevation_m=height)
        needles = np.where(land, conifer_share(climate), 0)
        return np.where(land, score, 0), needles

    def establishment(self, source, xy):
        lon, lat = (xy / source.metres + [source.lon, source.lat]).T
        sample = self.sample(lat, lon)
        density = woodland_establishment(sample.score)
        for start in range(0, len(xy), 16384):
            batch = slice(start, start + 16384)
            density[batch] *= woodland_stocking(
                lat[batch], lon[batch], self.seed, sample.conifer_share[batch],
            )
        return density

    def established(self, source, xy, rank):
        """Reject guaranteed gaps before probing terrain and monthly water."""
        lon, lat = (xy / source.metres + [source.lon, source.lat]).T
        thinning = np.empty(len(xy))
        for start in range(0, len(xy), 16384):
            batch = slice(start, start + 16384)
            earth = ecef(lat[batch], (lon[batch] + 180) % 360 - 180, 0)
            thinning[batch] = _thinning(earth, self.seed)
        # Establishment is at most one and conifers only deepen gaps.
        # Leave a margin for rounding near the smoothstep endpoints.
        keep = rank < _stocking(thinning, 0.) + 8 * np.finfo(float).eps
        if keep.any():
            sample = self.sample(lat[keep], lon[keep])
            density = woodland_establishment(sample.score) * _stocking(thinning[keep], sample.conifer_share)
            keep[keep] = rank[keep] < density
        return keep

    def grid_establishment(self, source, xy):
        """Interpolate only the contributing vertices of each woodland triangle."""
        if not len(xy):
            return np.empty(0)
        geographic = xy / source.metres + [source.lon, source.lat]
        cells = geographic * WOODLAND_CELLS_PER_DEGREE
        lower = np.floor(cells).astype(np.int64)
        x, y = (cells - lower).T
        # Each cell splits along SW–NE. The third vertex is SE or NW.
        weights = np.column_stack((1 - np.maximum(x, y), np.abs(x - y), np.minimum(x, y)))
        # A stride spanning both latitude endpoints keeps signed longitudes
        # distinct and preserves lexicographic order without sorting pairs.
        south = lower[:, 1].min()
        stride = lower[:, 1].max() - south + 2
        sw = lower[:, 0] * stride + (lower[:, 1] - south)
        keys = np.column_stack((sw, sw + np.where(x > y, stride, 1), sw + stride + 1))
        used = weights > 0
        vertices, inverse = np.unique(keys[used], return_inverse=True)
        east, north = np.divmod(vertices, stride)
        sample = self.sample(
            (north + south) / WOODLAND_CELLS_PER_DEGREE, east / WOODLAND_CELLS_PER_DEGREE,
        )
        indices = np.zeros_like(keys)
        indices[used] = inverse
        score = (weights * sample.score[indices]).sum(axis=1)
        needles = (weights * sample.conifer_share[indices]).sum(axis=1)
        longitude, latitude = geographic.T
        density = woodland_establishment(score)
        active = np.flatnonzero(density)
        if active.size:
            density[active] *= woodland_stocking(latitude[active], longitude[active], self.seed, needles[active])
        return density

    def footprint(self, source, reach):
        origin = np.array([source.lon, source.lat])
        delta = reach / source.metres
        lower = np.floor((origin - delta) * WOODLAND_CELLS_PER_DEGREE).astype(int)
        upper = np.ceil((origin + delta) * WOODLAND_CELLS_PER_DEGREE).astype(int)
        axes = [
            np.arange(lo, hi + 1) / WOODLAND_CELLS_PER_DEGREE
            for lo, hi in zip(lower, upper, strict=True)
        ]
        lon, lat = np.meshgrid(*axes)
        score = self.sample(lat, lon).score.ravel() - WOODLAND_THRESHOLD
        extent = shapely.box(-reach, -reach, reach, reach)
        if (score >= 0).all():
            return extent
        if not (score >= 0).any():
            return shapely.Polygon()
        xy = np.column_stack((lon.ravel(), lat.ravel()))
        xy = (xy - origin) * source.metres
        return woodland_footprint(xy, score, lon.shape[1]).intersection(extent)


def woodland_footprint(xy, score, width):
    # Collapse runs of fully wooded cells. Only threshold cells need interpolation.
    inside = (score >= 0).reshape(-1, width)
    pairs = inside[:, :-1] & inside[:, 1:]
    full = pairs[:-1] & pairs[1:]
    transitions = np.diff(full, axis=1, prepend=False, append=False)
    rows, columns = np.nonzero(transitions)
    start = rows[::2] * width + columns[::2]
    end = (rows[::2] + 1) * width + columns[1::2]
    # Snap both representations once before union to avoid slivers at shared edges.
    corners = np.rint(xy * 1000) / 1000
    strips = shapely.box(*corners[start].T, *corners[end].T)
    pairs = inside[:, :-1] | inside[:, 1:]
    row, column = np.nonzero((pairs[:-1] | pairs[1:]) & ~full)
    sw = row * width + column
    triangles = np.concatenate((
        np.column_stack((sw, sw + 1, sw + width + 1)),
        np.column_stack((sw, sw + width + 1, sw + width)),
    ))
    vertices, faces = clip_triangles(xy, triangles, score)
    vertices = np.rint(vertices * 1000) / 1000
    fringe = shapely.polygons(vertices[faces])
    # Strip sides can span many triangle edges. Remove the internal
    # diagonals first, unless snapping collapsed or misaligned a cut.
    if len(fringe) and shapely.is_valid(fringe).all() and shapely.coverage_is_valid(fringe):
        rim = shapely.coverage_union_all(fringe)
        return shapely.union(shapely.union_all(strips), rim, grid_size=0.001)
    return shapely.union_all(np.concatenate((strips, fringe)), grid_size=0.001)
