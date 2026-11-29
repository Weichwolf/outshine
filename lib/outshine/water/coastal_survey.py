"""Pinned bed elevations, tidal datum and mapped cover for a reference water body."""

import json
from functools import cached_property

import numpy as np
import shapely
from scipy.ndimage import distance_transform_edt, map_coordinates
from shapely.geometry import shape

from outshine.places.sources import pinned_snapshot
from outshine.terrain.ground_surface import polygons
from outshine.water.shore_grade import smoothstep

# Representative cover within the survey's continuous and patchy classes.
SEAGRASS_COVER = {"Continuous Seagrass": 0.58, "Patchy (Discontinuous) Seagrass": 0.17}


class SurveyedDepth:
    def __init__(self, elevation, affine, crs, level):
        from pyproj import Transformer

        valid = np.isfinite(elevation)
        self.depth = np.where(valid, np.maximum(0, level - elevation), 0)
        self.valid = valid.astype("f4")
        spacing = (abs(affine.e), abs(affine.a))
        distance = distance_transform_edt(np.pad(valid, 1), sampling=spacing)[
            1:-1, 1:-1
        ]
        self.weight = smoothstep(np.clip(distance / 5.0, 0, 1)).astype("f4")
        self.grid = ~affine
        self.project = Transformer.from_crs(4326, crs, always_xy=True).transform

    def sample(self, source, xy):
        lon, lat = (xy / source.metres + [source.lon, source.lat]).T
        col, row = self.grid * self.project(lon, lat)
        coords = np.array([row - 0.5, col - 0.5])
        valid = map_coordinates(self.valid, coords, order=1, mode="constant")
        depth = map_coordinates(self.depth, coords, order=1, mode="constant")
        influence = map_coordinates(self.weight, coords, order=1, mode="constant")
        return np.divide(
            depth, valid, out=np.zeros_like(depth), where=valid > 0
        ), influence


class CoastalSurvey:
    def __init__(self, source, recipe, cache):
        if recipe["vertical_datum"] != "NAVD88":
            raise ValueError(
                "coastal soundings and gauge require the same NAVD88 datum"
            )
        self.source = source
        self.cache = cache
        self.recipe = recipe
        self.key = recipe["water_class"], str(recipe["source_id"])
        self.level_m = float(recipe["water_level_m"])
        if not np.isfinite(self.level_m):
            raise ValueError("coastal survey requires a finite gauge level")

    @cached_property
    def bottom(self):
        from rasterio.io import MemoryFile

        payload = pinned_snapshot(self.recipe["bed"], self.cache)
        with MemoryFile(payload) as archive, archive.open() as raster:
            data = raster.read(1, masked=True).astype("f4").filled(np.nan)
            return SurveyedDepth(data, raster.transform, raster.crs, self.level_m)

    @cached_property
    def cover(self):
        document = json.loads(pinned_snapshot(self.recipe["seagrass"], self.cache))
        anchor = np.array([self.source.lon, self.source.lat])
        geometries, fractions = [], []
        for feature in document["features"]:
            fraction = SEAGRASS_COVER.get(feature["properties"]["DESCRIPT"])
            if fraction is None:
                continue
            for polygon in polygons(shapely.make_valid(shape(feature["geometry"]))):
                geometries.append(
                    shapely.transform(
                        polygon, lambda xy: (xy - anchor) * self.source.metres
                    )
                )
                fractions.append(fraction)
        return (
            shapely.STRtree(geometries),
            np.array(fractions),
            shapely.boundary(geometries),
        )

    def plant_cover(self, xy):
        index, fractions, boundaries = self.cover
        points = shapely.points(xy)
        rows, areas = index.query(points, predicate="within")
        distance = shapely.distance(points[rows], boundaries[areas])
        weights = np.zeros(len(xy))
        np.maximum.at(
            weights, rows, fractions[areas] * smoothstep(np.clip(distance / 2.5, 0, 1))
        )
        return weights
