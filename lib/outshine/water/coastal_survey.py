"""Pinned bed elevations, tidal datum and mapped cover for a reference water body."""

import json
from functools import cached_property, partial

import numpy as np
import shapely
from scipy.ndimage import distance_transform_edt, map_coordinates
from shapely.geometry import shape

from outshine.geometry.polygons import polygons
from outshine.sources.raster import pinned_raster_window as survey_window
from outshine.sources.tiles import lzma2_file_range, pinned_snapshot
from outshine.water.shore_grade import smoothstep

# Representative cover within the survey's continuous and patchy classes.
SEAGRASS_COVER = {"Continuous Seagrass": 0.58, "Patchy (Discontinuous) Seagrass": 0.17}
COVER_EDGE_M = 2.5
SURVEY_RADIUS_M = 320


def survey_raster(source, recipe, cache):
    from rasterio.crs import CRS
    from rasterio.io import MemoryFile, ZipMemoryFile
    from rasterio.warp import transform_bounds

    if "window" in recipe:
        return survey_window(recipe, cache)
    member = recipe.get("member")
    limit = (256 if member else 16) * 1024**2
    extraction = recipe.get("lzma2_member")
    read_member = partial(lzma2_file_range, **extraction) if extraction else None
    payload = pinned_snapshot(recipe, cache, max_bytes=limit, extract=read_member)
    archive = ZipMemoryFile(payload) if member else MemoryFile(payload)
    with archive, archive.open(member) if member else archive.open() as raster:
        crs = raster.crs
        if "crs" in recipe:
            declared = CRS.from_epsg(recipe["crs"])
            if crs is not None and crs != declared:
                raise ValueError("survey raster CRS differs from the pinned CRS")
            crs = declared
        if crs is None:
            raise ValueError("survey raster requires a horizontal CRS")
        if member:
            east, north = SURVEY_RADIUS_M / source.metres
            bounds = transform_bounds(
                "EPSG:4326",
                crs,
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
            crs,
        )


def raster_coordinates(source, xy, grid, project):
    lon, lat = (xy / source.metres + [source.lon, source.lat]).T
    col, row = grid * project(lon, lat)
    return np.array([row - 0.5, col - 0.5])


def geojson_feature_collection(payload):
    document = json.loads(payload)
    retained = {key: document[key] for key in ("type", "crs", "features") if key in document}
    return json.dumps(retained, sort_keys=True, separators=(",", ":")).encode()


class SurveyedDepth:
    def __init__(self, elevation, affine, crs, level, *, edge_extension_m=0):
        from pyproj import CRS, Transformer

        if not np.isfinite(edge_extension_m) or edge_extension_m < 0:
            raise ValueError("survey bed edge extension must be finite and nonnegative")
        valid = np.isfinite(elevation)
        self.depth = np.where(valid, np.maximum(0, level - elevation), 0)
        self.valid = valid.astype("f4")
        crs = CRS.from_user_input(crs)
        dx, dy = abs(affine.a), abs(affine.e)
        if crs.is_geographic:
            rows, cols = elevation.shape
            lon, lat = affine * (cols / 2, rows / 2)
            geod = crs.get_geod()
            dx = geod.inv(lon, lat, lon + dx, lat)[2]
            dy = geod.inv(lon, lat, lon, lat + dy)[2]
        self.spacing = np.array([dy, dx])
        self.edge_extension_m = edge_extension_m
        self.distance_to_survey = None
        if edge_extension_m and valid.any():
            # Extend the nearest surveyed depth into missing cells before blending the bed.
            distance, nearest = distance_transform_edt(
                ~valid, sampling=self.spacing, return_indices=True,
            )
            self.distance_to_survey = distance
            self.depth = self.depth[tuple(nearest)]
        else:
            distance = distance_transform_edt(np.pad(valid, 1), sampling=self.spacing)[
                1:-1, 1:-1
            ]
            self.weight = smoothstep(np.clip(distance / 5.0, 0, 1)).astype("f4")
        self.grid = ~affine
        self.project = Transformer.from_crs(4326, crs, always_xy=True).transform

    def sample(self, source, xy):
        coords = raster_coordinates(source, xy, self.grid, self.project)
        if self.distance_to_survey is not None:
            inside = np.clip(coords, 0, (np.array(self.depth.shape) - 1)[:, None])
            distance = map_coordinates(self.distance_to_survey, inside, order=1)
            distance += np.linalg.norm((coords - inside) * self.spacing[:, None], axis=0)
            weight = smoothstep(np.clip(1 - distance / self.edge_extension_m, 0, 1))
            return map_coordinates(self.depth, inside, order=1), weight
        valid = map_coordinates(self.valid, coords, order=1, mode="constant")
        depth = map_coordinates(self.depth, coords, order=1, mode="constant")
        influence = map_coordinates(self.weight, coords, order=1, mode="constant")
        return np.divide(
            depth, valid, out=np.zeros_like(depth), where=valid > 0
        ), influence

    def contains(self, source, xy):
        coords = raster_coordinates(source, xy, self.grid, self.project)
        return map_coordinates(self.valid, coords, order=1, mode="constant") >= 0.999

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
    def __init__(self, codes, affine, crs, code_fractions=None):
        from pyproj import Transformer

        if code_fractions is None:
            classes = np.where(np.isfinite(codes), codes % 10, 0)
            self.rock = np.select((classes == 3, classes == 2), (1.0, 0.38)).astype(
                "f4"
            )
        else:
            self.rock = np.zeros(codes.shape, dtype="f4")
            for code, fraction in code_fractions.items():
                if not 0 <= fraction <= 1:
                    raise ValueError("surveyed substrate fractions must be in [0, 1]")
                self.rock[codes == int(code)] = fraction
        self.grid = ~affine
        self.project = Transformer.from_crs(4326, crs, always_xy=True).transform

    def sample(self, source, xy, *, attachment=False):
        coords = raster_coordinates(source, xy, self.grid, self.project)
        return map_coordinates(
            self.rock, coords, order=0 if attachment else 1, mode="constant"
        )


class MappedCover:
    def __init__(self, source, document, class_field, class_fractions):
        anchor = np.array([source.lon, source.lat])
        geometries, fractions = [], []
        for feature in document["features"]:
            fraction = class_fractions.get(feature["properties"][class_field], 0.0)
            if not fraction:
                continue
            if not 0 < fraction <= 1:
                raise ValueError("mapped cover requires fractions between zero and one")
            for polygon in polygons(shapely.make_valid(shape(feature["geometry"]))):
                geometries.append(
                    shapely.transform(polygon, lambda xy: (xy - anchor) * source.metres)
                )
                fractions.append(fraction)
        self.index = shapely.STRtree(geometries)
        shapely.prepare(self.index.geometries)
        self.fractions = np.asarray(fractions, dtype=float)
        self.boundaries = shapely.boundary(geometries)
        self.interiors = shapely.buffer(geometries, -COVER_EDGE_M)
        shapely.prepare(self.interiors)

    def sample(self, source, xy, *, attachment=False):
        points = shapely.points(xy)
        rows, zones = self.index.query(points)
        inside = shapely.contains(self.index.geometries[zones], points[rows])
        rows, zones = rows[inside], zones[inside]
        weights = self.fractions[zones]
        if not attachment:
            boundary = ~shapely.contains(self.interiors[zones], points[rows])
            distance = shapely.distance(
                points[rows[boundary]], self.boundaries[zones[boundary]]
            )
            weights[boundary] *= smoothstep(np.clip(distance / COVER_EDGE_M, 0, 1))
        result = np.zeros(len(points))
        np.maximum.at(result, rows, weights)
        return result


class CoastalSurvey:
    def __init__(self, source, recipe, cache):
        datum = recipe["vertical_datum"]
        bed_datum = recipe.get("bed", {}).get("vertical_datum", "NAVD88")
        if datum not in ("NAVD88", "local_msl", "IGN78", "NZVD2016") or bed_datum != datum:
            raise ValueError("coastal bed and water level require the same datum")
        self.source = source
        self.cache = cache
        self.recipe = recipe
        self.key = recipe["water_class"], str(recipe["source_id"])
        self.level_m = float(recipe["water_level_m"])
        if not np.isfinite(self.level_m):
            raise ValueError("coastal survey requires a finite gauge level")
        if "kelp" in recipe and "substrate" not in recipe:
            raise ValueError("kelp habitat requires observed substrate classes")
        if "kelp" in recipe:
            kelp = recipe["kelp"]
            placement = kelp.get("placement", "mapped")
            if placement not in ("mapped", "habitat") or (
                ("canopy" in kelp) != (placement == "mapped")
            ):
                raise ValueError("kelp requires mapped canopy or habitat placement")
        if "reef" in recipe and "substrate" not in recipe:
            raise ValueError("reef relief requires observed substrate classes")

    @cached_property
    def bottom(self):
        return SurveyedDepth(
            *survey_raster(self.source, self.recipe["bed"], self.cache),
            self.level_m,
            edge_extension_m=float(self.recipe["bed"].get("edge_extension_m", 0)),
        )

    @cached_property
    def substrate(self):
        recipe = self.recipe.get("substrate")
        if recipe is None:
            return None
        if "rock_classes" in recipe:
            document = recipe.get("geojson")
            if document is None:
                document = json.loads(pinned_snapshot(recipe, self.cache))
            return MappedCover(
                self.source,
                document,
                recipe["class_field"],
                recipe["rock_classes"],
            )
        return SurveyedSubstrate(
            *survey_raster(self.source, recipe, self.cache),
            code_fractions=recipe.get("code_fractions"),
        )

    @cached_property
    def seagrass_map(self):
        recipe = self.recipe["seagrass"]
        normalize = (
            geojson_feature_collection if recipe.get("canonical_geojson") else None
        )
        return json.loads(pinned_snapshot(recipe, self.cache, normalize=normalize))

    @cached_property
    def cover(self):
        recipe = self.recipe["seagrass"]
        return MappedCover(
            self.source,
            self.seagrass_map,
            recipe.get("class_field", "DESCRIPT"),
            recipe.get("class_fractions", SEAGRASS_COVER),
        )

    @cached_property
    def dead_matte(self):
        recipe = self.recipe.get("seagrass", {})
        if not (classes := recipe.get("dead_matte_classes")):
            return None
        return MappedCover(
            self.source,
            self.seagrass_map,
            recipe.get("class_field", "DESCRIPT"),
            classes,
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

    def kelp_eligible(self, xy):
        if self.recipe["kelp"].get("placement") == "habitat":
            return self.measured_bed(xy)
        rows, _ = self.kelp_cover.query(shapely.points(xy), predicate="within")
        cover = np.zeros(len(xy), dtype=bool)
        cover[rows] = True
        return cover

    def plant_cover(self, xy):
        return self.cover.sample(self.source, xy)

    def measured_bed(self, xy):
        depth, supported = self.bottom.sample(self.source, xy)
        return (depth > 0) & (supported >= 0.999) & self.bottom.contains(self.source, xy)

    def rock_plant_cover(self, xy):
        return self.substrate.sample(self.source, xy, attachment=True) * self.measured_bed(xy)
