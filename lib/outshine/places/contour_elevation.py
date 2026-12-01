"""Interpolate a projected metric window inside pinned surveyed contours."""

import json

import numpy as np
import shapely
from scipy.interpolate import LinearNDInterpolator
from scipy.spatial import cKDTree

from outshine.places.sources import pinned_snapshot


def contour_window(recipe, cache):
    from affine import Affine
    from pyproj import Transformer
    from rasterio.crs import CRS
    from shapely.geometry import shape

    crs = CRS.from_epsg(recipe["crs"])
    if not crs.is_projected or crs.linear_units != "metre":
        raise ValueError("contours require a projected metric grid")
    west, south, east, north = recipe["bounds"]
    spacing = recipe["spacing_m"]
    max_gap = recipe["max_gap_m"]
    if not (
        np.isfinite((west, south, east, north, spacing, max_gap)).all()
        and east > west and north > south and spacing > 0 and max_gap >= spacing
    ):
        raise ValueError("invalid contour grid bounds or spacing")
    width, height = np.ceil([(east - west) / spacing, (north - south) / spacing]).astype(int)
    if not (2 <= width <= 1024 and 2 <= height <= 1024):
        raise ValueError("contour grid exceeds the bounded window")
    window = shapely.box(west, south, east, north).buffer(max_gap)
    data = json.loads(pinned_snapshot(recipe, cache, max_bytes=8 * 1024**2))
    if data.get("type") != "FeatureCollection" or data.get("exceededTransferLimit"):
        raise ValueError("incomplete contour observation window")
    project = Transformer.from_crs(4326, crs, always_xy=True).transform
    samples = []
    for feature in data["features"]:
        line = shape(feature["geometry"])
        if line.geom_type not in ("LineString", "MultiLineString"):
            raise ValueError("contour features must contain lines")
        clipped = shapely.transform(line, project, interleaved=False).intersection(window)
        if not clipped.length:
            continue
        raw = feature["properties"][recipe["elevation_field"]]
        elevation = float(raw.removesuffix(" m") if isinstance(raw, str) else raw)
        if not np.isfinite(elevation):
            raise ValueError("non-finite contour elevation")
        xy = shapely.get_coordinates(shapely.segmentize(clipped, spacing))
        samples.append(np.column_stack((xy, np.full(len(xy), elevation))))
    if not samples:
        raise ValueError("no surveyed contours in the requested window")
    grid = interpolate_contours(
        np.concatenate(samples), west, north, height, width, spacing, max_gap
    )
    return grid, Affine(spacing, 0, west, 0, -spacing, north), crs


def interpolate_contours(values, west, north, height, width, spacing, max_gap):
    coordinate = np.round(values[:, :2] - [west, north], 3)
    unique, index, inverse = np.unique(
        coordinate, axis=0, return_index=True, return_inverse=True
    )
    heights = values[index, 2]
    if not np.allclose(heights[inverse], values[:, 2], rtol=0, atol=0.1):
        raise ValueError("survey contours disagree at the same position")
    gx, gy = np.meshgrid(
        spacing * (np.arange(width) + 0.5),
        -spacing * (np.arange(height) + 0.5),
    )
    points = np.column_stack((gx.ravel(), gy.ravel()))
    distance, _ = cKDTree(unique).query(points)
    result = LinearNDInterpolator(unique, heights)(points)
    result[distance > max_gap] = np.nan
    return result.reshape(height, width)
