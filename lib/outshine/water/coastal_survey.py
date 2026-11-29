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
SURVEY_RADIUS_M = 320


def survey_raster(source, recipe, cache):
    from rasterio.io import MemoryFile, ZipMemoryFile
    from rasterio.warp import transform_bounds

    member = recipe.get("member")
    limit = (256 if member else 16) * 1024**2
    payload = pinned_snapshot(recipe, cache, max_bytes=limit)
    archive = ZipMemoryFile(payload) if member else MemoryFile(payload)
    with archive, archive.open(member) if member else archive.open() as raster:
        if member:
            east, north = SURVEY_RADIUS_M / source.metres
            bounds = transform_bounds(
                "EPSG:4326",
                raster.crs,
                source.lon - east,
                source.lat - north,
                source.lon + east,
                source.lat + north,
            )
            window = raster.window(*bounds).round_offsets().round_lengths()
            values = raster.read(1, window=window, boundless=True, masked=True)
            transform = raster.window_transform(window)
        else:
            values = raster.read(1, masked=True)
            transform = raster.transform
        return (
            values.astype("f4").filled(np.nan),
            transform,
            raster.crs,
        )


def raster_coordinates(source, xy, grid, project):
    lon, lat = (xy / source.metres + [source.lon, source.lat]).T
    col, row = grid * project(lon, lat)
    return np.array([row - 0.5, col - 0.5])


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
        coords = raster_coordinates(source, xy, self.grid, self.project)
        valid = map_coordinates(self.valid, coords, order=1, mode="constant")
        depth = map_coordinates(self.depth, coords, order=1, mode="constant")
        influence = map_coordinates(self.weight, coords, order=1, mode="constant")
        return np.divide(
            depth, valid, out=np.zeros_like(depth), where=valid > 0
        ), influence

    def soundings_around(self, source, xy):
        fractional = raster_coordinates(source, xy, self.grid, self.project).T
        origin = np.floor(fractional)
        step = np.array([[0, 0], [0, 1], [1, 0], [1, 1]])
        corners = origin[:, None] + step
        position = fractional[:, None] - origin[:, None]
        weights = np.where(step == 1, position, 1 - position).prod(axis=-1)
        row, col = corners.reshape(-1, 2).T + 0.5
        east, north = (~self.grid) * (col, row)
        lon, lat = self.project(east, north, direction="INVERSE")
        local = (np.column_stack((lon, lat)) - [source.lon, source.lat]) * source.metres
        return local.reshape(-1, 4, 2), weights


class SurveyedSubstrate:
    def __init__(self, codes, affine, crs):
        from pyproj import Transformer

        classes = np.where(np.isfinite(codes), codes % 10, 0)
        self.classes = classes.astype("u1")
        self.rock = np.where(classes == 3, 1.0, np.where(classes == 2, 0.38, 0)).astype(
            "f4"
        )
        self.grid = ~affine
        self.project = Transformer.from_crs(4326, crs, always_xy=True).transform

    def sample(self, source, xy, *, attachment=False):
        coords = raster_coordinates(source, xy, self.grid, self.project)
        if attachment:
            classes = map_coordinates(self.classes, coords, order=0, mode="constant")
            return np.where(classes == 3, 1.0, np.where(classes == 2, 0.38, 0))
        return map_coordinates(self.rock, coords, order=1, mode="constant")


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
        if "kelp" in recipe and "substrate" not in recipe:
            raise ValueError("kelp habitat requires observed substrate classes")
        if "reef" in recipe and "substrate" not in recipe:
            raise ValueError("reef relief requires observed substrate classes")

    @cached_property
    def bottom(self):
        return SurveyedDepth(
            *survey_raster(self.source, self.recipe["bed"], self.cache), self.level_m
        )

    @cached_property
    def substrate(self):
        if "substrate" in self.recipe:
            return SurveyedSubstrate(
                *survey_raster(self.source, self.recipe["substrate"], self.cache)
            )
        return None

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

    @cached_property
    def kelp_cover(self):
        from pyogrio.raw import read

        payload = pinned_snapshot(self.recipe["kelp"]["canopy"], self.cache)
        metadata, _, shapes, _ = read(payload, columns=[])
        if metadata["crs"] != "EPSG:4326":
            raise ValueError("kelp canopy requires WGS84 coordinates")
        anchor = np.array([self.source.lon, self.source.lat])
        shapes = shapely.transform(
            shapely.from_wkb(shapes), lambda xy: (xy - anchor) * self.source.metres
        )
        return shapely.STRtree(shapes)

    def canopy_cover(self, xy):
        rows, _ = self.kelp_cover.query(shapely.points(xy), predicate="within")
        cover = np.zeros(len(xy), dtype=bool)
        cover[rows] = True
        return cover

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
