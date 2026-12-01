"""Pinned habitat classes and inferred depth for a mapped shallow reef."""

import json

import numpy as np
import shapely
from scipy.ndimage import gaussian_filter, map_coordinates
from shapely.geometry import shape

from outshine.sources.tiles import pinned_snapshot
from outshine.vegetation.plant_sites import patch_density
from outshine.water.coastal_survey import raster_coordinates
from outshine.water.shore_grade import smoothstep
from outshine.water.surveyed_reef import fractured_rock

LAGOON_CAPTURE_M = 184.0
CELLS_PER_DEGREE = 22_000

# Representative depths for the geometric prior, in metres below the fitted coast.
ZONE_DEPTHS = {
    "Terrestrial Reef Flat": 1.45,
    "Inner Reef Flat": 1.80,
    "Outer Reef Flat": 2.60,
    "Reef Crest": 0.90,
    "Back Reef Slope": 4.60,
    "Reef Slope": 7.0,
}
# The mixed Coral/Algae class and the seagrass class inform colour. Only hard
# substrate adds relief. Neither column specifies individual organisms.
BENTHIC_RESPONSE = {
    "Coral/Algae": (0.96, 1.0),
    "Rock": (0.90, 0.84),
    "Rubble": (0.62, 0.43),
    "Seagrass": (0.78, 0.0),
    "Sand": (0.0, 0.0),
}


def canonical_habitat_geojson(payload):
    """Drop volatile server metadata and feature identifiers from a complete WFS cut."""
    document = json.loads(payload)
    rows = document["features"]
    if document["type"] != "FeatureCollection" or len(rows) != document["numberMatched"]:
        raise ValueError("incomplete coastal habitat extract")
    features = [
        json.dumps(
            [row["properties"]["class_name"], row["geometry"]],
            sort_keys=True, separators=(",", ":"),
        )
        for row in rows
    ]
    return ("[" + ",".join(sorted(features)) + "]").encode()


def raster_classes(rows, names, bounds, transform, size):
    from rasterio.features import rasterize

    by_name = {name: index for index, name in enumerate(names, 1)}
    shapes = []
    for name, geometry in rows:
        if name not in by_name:
            continue
        part = shapely.make_valid(shape(geometry)).intersection(bounds)
        if part.area > 0:
            shapes.append((part, by_name[name]))
    if not shapes:
        raise ValueError("coastal habitat extract has no supported cells")
    return rasterize(shapes, out_shape=size, transform=transform, dtype="uint8")


class MappedLagoon:
    def __init__(self, recipe, cache):
        from affine import Affine

        limits = np.asarray(recipe["bounds_lon_lat"], dtype=float).reshape(2, 2)
        lo, hi = limits
        if not np.all((hi > lo) & (hi - lo <= 0.05)) or np.any(abs(limits) > [180, 90]):
            raise ValueError("coastal habitat requires a bounded longitude/latitude window")
        bounds = shapely.box(*lo, *hi)
        lower = np.floor(lo * CELLS_PER_DEGREE).astype(int) - 4
        upper = np.ceil(hi * CELLS_PER_DEGREE).astype(int) + 4
        size = tuple((upper - lower)[::-1])
        transform = Affine.translation(lower[0], upper[1]) * Affine.scale(1, -1)
        transform = Affine.scale(1 / CELLS_PER_DEGREE) * transform
        self.grid = ~transform
        depth_rows = self._rows(recipe["geomorphic"], cache)
        bottom_rows = self._rows(recipe["benthic"], cache)
        zones = raster_classes(depth_rows, ZONE_DEPTHS, bounds, transform, size)
        bottom = raster_classes(bottom_rows, BENTHIC_RESPONSE, bounds, transform, size)
        values = np.asarray((0.0, *ZONE_DEPTHS.values()), dtype="f4")[zones]
        self.depth = gaussian_filter(values, 0.85, mode="constant")
        self.support = gaussian_filter((zones != 0).astype("f4"), 0.85, mode="constant")
        lookup = np.asarray(((0.0, 0.0), *BENTHIC_RESPONSE.values()), dtype="f4")
        self.cover, self.hardground = lookup[bottom].transpose(2, 0, 1)
        sand = (bottom == tuple(BENTHIC_RESPONSE).index("Sand") + 1).astype("f4")
        self.sand = gaussian_filter(sand, 0.65, mode="constant")

    @staticmethod
    def _rows(recipe, cache):
        return json.loads(pinned_snapshot(recipe, cache, normalize=canonical_habitat_geojson))

    def _coordinates(self, source, xy):
        return raster_coordinates(source, xy, self.grid, lambda lon, lat: (lon, lat))

    def coverage(self, source, xy):
        return map_coordinates(self.support, self._coordinates(source, xy), order=1, mode="constant")

    def sand_fraction(self, source, xy):
        return map_coordinates(self.sand, self._coordinates(source, xy), order=1, mode="constant")

    def substrate(self, source, xy, seed):
        mapped = map_coordinates(
            self.cover, self._coordinates(source, xy), order=1, mode="constant"
        )
        islands = patch_density(source, xy, seed ^ 0x7E71, scale=0.69)
        gaps = patch_density(source, xy, seed ^ 0x4CCE, scale=0.31)
        varied = 1.06 * (0.64 * islands + 0.36 * gaps - 0.5)
        return np.clip(mapped + 4 * mapped * (1 - mapped) * varied, 0, 1)

    def bed_depth(self, source, xy, shore_distance, baseline, seed):
        coords = self._coordinates(source, xy)
        support = map_coordinates(self.support, coords, order=1, mode="constant")
        depth = map_coordinates(self.depth, coords, order=1, mode="constant")
        nominal = np.divide(depth, support, out=baseline.copy(), where=support > 1e-5)
        # The classified platform controls depth offshore. Retain the fitted
        # shore taper even where the map extends into the intertidal strip.
        nominal = np.minimum(nominal, 0.30 * shore_distance)
        hard = map_coordinates(self.hardground, coords, order=1, mode="constant")
        relief = 0.36 * hard * fractured_rock(source, xy, seed)
        relief *= smoothstep(np.clip(shore_distance / 7.0, 0, 1))
        return baseline + support * (np.maximum(0, nominal - relief) - baseline)


def lagoon_profiles(source, bodies, recipes, cache):
    keys = {(body.water_class, body.source_id) for body in bodies}
    result = {}
    for recipe in recipes:
        key = "ocean", str(recipe["source_id"])
        west, south, east, north = recipe["bounds_lon_lat"]
        reach = (LAGOON_CAPTURE_M + 250) / source.metres
        extent = shapely.box(*np.r_[
            np.array([source.lon, source.lat]) - reach,
            np.array([source.lon, source.lat]) + reach,
        ])
        if key in keys and extent.intersects(shapely.box(west, south, east, north)):
            result[key] = MappedLagoon(recipe, cache)
    return result
