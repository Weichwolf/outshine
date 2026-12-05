"""Blend a pinned native DEM window into the shared terrain elevation sampler."""

import numpy as np
import shapely
from scipy.ndimage import distance_transform_edt, map_coordinates

from outshine.geometry.geodesy import ecef

from .raster import pinned_raster_mosaic, pinned_raster_window


class RasterSamples:
    def __init__(self, recipe, cache, *, max_dimension=512):
        from pyproj import Transformer

        if recipe.get("format") == "contour_geojson":
            from .contour_elevation import contour_window

            values, self.affine, self.crs = contour_window(recipe, cache)
        elif recipe.get("format") == "calibrated_terrain_cache":
            from .terrain_tile_package import display_terrain_window

            values, self.affine, self.crs = display_terrain_window(recipe, cache)
        elif recipe.get("format") == "ept_canopy":
            from .lidar_canopy import lidar_canopy_window

            values, self.affine, self.crs = lidar_canopy_window(recipe, cache)
        elif "windows" in recipe:
            values, self.affine, self.crs = pinned_raster_mosaic(recipe["windows"], cache)
        else:
            values, self.affine, self.crs = pinned_raster_window(
                recipe, cache, max_dimension=max_dimension,
            )
        self.valid = np.isfinite(values)
        self.values = np.where(self.valid, values, 0)
        self.shape = values.shape
        self.grid = ~self.affine
        self.project = Transformer.from_crs(4326, self.crs, always_xy=True).transform
        self.mask = self.valid.astype("f4")

    def pixels(self, longitude, latitude):
        x, y = self.project(longitude, latitude)
        inverse = self.grid
        column = inverse.a * x + inverse.b * y + inverse.c
        row = inverse.d * x + inverse.e * y + inverse.f
        return np.array((row, column))

    def covers(self, pixels):
        return ((pixels >= 0) & (pixels <= np.asarray(self.shape)[:, None])).all(axis=0)

    def sample(self, pixels):
        coverage = self.interpolate(self.mask, pixels)
        values = self.interpolate(self.values, pixels)
        return np.divide(
            values,
            coverage,
            out=np.full(len(values), np.nan),
            where=self.covers(pixels) & (coverage > 0),
        )

    @staticmethod
    def interpolate(values, pixels):
        return map_coordinates(values, pixels - 0.5, order=1, mode="nearest")


class RasterElevationDetail:
    def __init__(self, recipe, cache, *, pins=None, fallback=None):
        elevation = recipe["elevation"]
        geoid = recipe.get("geoid")
        base = recipe.get("base")
        if base is not None:
            if base["zoom"] > recipe["zoom"]:
                raise ValueError("the base survey must precede finer terrain detail")
            fallback = RasterElevationDetail(base, cache, pins=pins, fallback=fallback)
        windows = elevation.get("windows", (elevation,))
        self.receipts = [
            {"kind": "terrain raster", "url": row["url"], "sha256": row["sha256"]}
            for row in (*windows, geoid)
            if row is not None
        ]
        if pins is not None and any(
            pins.get(row["url"]) != row["sha256"] for row in self.receipts
        ):
            raise ValueError(
                "terrain raster and geoid must match the capture source pins"
            )
        if base is not None:
            self.receipts[:0] = fallback.receipts
        self.zoom = recipe["zoom"]
        self.feather_m = float(recipe["feather_m"])
        self.coverage_feather_m = float(recipe.get("coverage_feather_m", self.feather_m))
        limit = recipe.get("max_native_relief_m")
        self.max_native_relief_m = None if limit is None else float(limit)
        if self.max_native_relief_m is not None and (
            not np.isfinite(self.max_native_relief_m) or self.max_native_relief_m <= 0
        ):
            raise ValueError("native terrain relief requires a positive finite limit")
        if (
            type(self.zoom) is not int
            or not 13 <= self.zoom <= 22
            or not np.isfinite((self.feather_m, self.coverage_feather_m)).all()
            or min(self.feather_m, self.coverage_feather_m) <= 0
        ):
            raise ValueError(
                "terrain raster requires a detail zoom and a positive feather"
            )
        self.fallback = fallback
        self.elevation = RasterSamples(elevation, cache)
        self.geoid = RasterSamples(geoid, cache) if geoid is not None else None
        affine = self.elevation.affine
        self.geographic_scale = None
        if self.elevation.crs.linear_units == "metre":
            self.spacing = np.array((np.hypot(affine.b, affine.e), np.hypot(affine.a, affine.d)))
        elif self.elevation.crs.is_geographic and affine.b == affine.d == 0:
            from pyproj import Transformer

            # Preserve native cell coordinates and measure the bounded window's
            # feather and route distances at its centre.
            rows, columns = self.elevation.shape
            x, y = affine * (columns / 2, rows / 2)
            to_wgs84 = Transformer.from_crs(self.elevation.crs, 4326, always_xy=True)
            lon, lat = to_wgs84.transform([x, x, x + affine.a], [y, y + affine.e, y])
            stations = ecef(lat, lon, 0)
            self.spacing = np.linalg.norm(stations[1:] - stations[0], axis=1)
            self.geographic_scale = self.spacing[::-1] / np.abs([affine.a, affine.e])
        else:
            raise ValueError("terrain detail requires a metre grid or an axis-aligned geographic grid")
        distance = distance_transform_edt(
            np.pad(self.elevation.valid, 1), sampling=self.spacing
        )[1:-1, 1:-1]
        self.valid_distance = np.maximum(0, distance - 0.5 * self.spacing.min())
        self.route_weight = None

    def protect_routes(self, footprint, *, margin_m, feather_m):
        """Preserve the coarse support under mapped corridors and their shoulders."""
        from rasterio.features import rasterize

        if (
            not np.isfinite((margin_m, feather_m)).all()
            or margin_m < 0
            or feather_m <= 0
        ):
            raise ValueError(
                "terrain route protection requires a valid margin and feather"
            )
        self.route_weight = None
        if footprint.is_empty:
            return
        projected = shapely.transform(
            footprint, self.elevation.project, interleaved=False
        )
        if margin_m:
            if self.geographic_scale is None:
                projected = projected.buffer(margin_m)
            else:
                origin = np.asarray(self.elevation.affine * (0, 0))
                scale = self.geographic_scale
                metric = shapely.transform(projected, lambda xy: (xy - origin) * scale)
                projected = shapely.transform(metric.buffer(margin_m), lambda xy: origin + xy / scale)
        reserved = rasterize(
            [(projected, 1)],
            out_shape=self.elevation.shape,
            transform=self.elevation.affine,
            all_touched=True,
            dtype="uint8",
        )
        if reserved.any():
            distance = distance_transform_edt(reserved == 0, sampling=self.spacing)
            t = np.clip((distance - 0.5 * self.spacing.min()) / feather_m, 0, 1)
            self.route_weight = t * t * (3 - 2 * t)

    def blend(self, world, heights, zooms):
        if self.fallback is not None:
            self.fallback.blend(world, heights, zooms)
        indices = np.flatnonzero(zooms <= self.zoom)
        if not len(indices):
            return
        longitude = 360 * world[indices, 0] - 180
        latitude = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * world[indices, 1]))))
        pixels = self.elevation.pixels(longitude, latitude)
        inside = self.elevation.covers(pixels)
        if not inside.any():
            return
        pixels = pixels[:, inside]
        detail = self.elevation.sample(pixels)
        valid = np.isfinite(detail)
        if self.geoid is not None and valid.any():
            geoid = self.geoid.pixels(longitude[inside][valid], latitude[inside][valid])
            correction = self.geoid.sample(geoid)
            if not np.isfinite(correction).all():
                raise ValueError(
                    "vertical datum grid does not cover the terrain raster"
                )
            detail[valid] -= correction
        indices = indices[inside][valid]
        pixels, detail = pixels[:, valid], detail[valid]
        weight = self._weight(pixels)
        base = heights[indices]
        coarse = np.isfinite(base)
        heights[indices] = np.where(coarse, base + weight * (detail - base), detail)
        zooms[indices[~coarse | (weight >= 0.5)]] = self.zoom

    def _weight(self, pixels):
        edge = np.minimum(pixels, np.asarray(self.elevation.shape)[:, None] - pixels)
        edge_distance = (edge * self.spacing[:, None]).min(axis=0)
        valid_distance = self.elevation.interpolate(self.valid_distance, pixels)
        t = np.clip(
            np.minimum(edge_distance / self.feather_m, valid_distance / self.coverage_feather_m),
            0,
            1,
        )
        weight = t * t * (3 - 2 * t)
        if self.route_weight is not None:
            weight *= self.elevation.interpolate(self.route_weight, pixels)
        return weight

    def coverage(self, longitude, latitude):
        pixels = self.elevation.pixels(longitude, latitude)
        inside = self.elevation.covers(pixels)
        confidence = np.zeros(len(longitude))
        confidence[inside] = self._weight(pixels[:, inside])
        return confidence
