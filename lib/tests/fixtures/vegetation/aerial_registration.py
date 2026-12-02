"""Read pinned orthophoto windows and register perspective renders to their ground."""

import io
import json
from pathlib import Path

import numpy as np
from outshine.sources.tiles import pinned_snapshot
from outshine.terrain.ground_surface import (
    ROUTE_MATERIALS,
    SOIL_MATERIALS,
    ground_heights,
)
from PIL import Image
from scipy.ndimage import map_coordinates

REGISTRATION_SAMPLES = 4


def reference_image(record, cache):
    """Return an image pinned as file bytes or as tightly packed RGB raster pixels."""
    if "image_path" in record:
        receipt = {"url": record["image_path"], "sha256": record["sha256"]}
        data = pinned_snapshot(
            receipt, cache, extract=lambda path: (Path(__file__).parent / path).read_bytes(),
        )
        with Image.open(io.BytesIO(data)) as image:
            return image.convert("RGB")
    receipt = {"url": record["image_url"], "sha256": record["sha256"]}
    if "raster_window" not in record:
        with Image.open(io.BytesIO(pinned_snapshot(receipt, cache))) as image:
            return image.convert("RGB")
    width, height = record["size_px"]
    pixels = pinned_snapshot(
        receipt, cache, max_bytes=width * height * 3,
        extract=lambda url: read_raster_window(url, record),
    )
    return Image.frombytes("RGB", (width, height), pixels)


def read_raster_window(url, record):
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.windows import Window

    window = Window(*record["raster_window"])
    overview = record.get("raster_overview", 1)
    width, height = record["size_px"]
    with rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT=25, GDAL_HTTP_MAX_RETRY=2,
    ), rasterio.open(url) as image:
        if (
            image.crs != rasterio.crs.CRS.from_user_input(record["crs"])
            or image.count < 3
            or any(dtype != "uint8" for dtype in image.dtypes[:3])
            or any(value != int(value) for value in window.flatten())
            or type(overview) is not int
            or overview < 1
            or (overview > 1 and any(overview not in image.overviews(band) for band in (1, 2, 3)))
            or (window.width, window.height) != (width * overview, height * overview)
            or any(value % overview for value in (window.col_off, window.row_off))
            or min(window.col_off, window.row_off) < 0
            or window.col_off + window.width > image.width
            or window.row_off + window.height > image.height
            or not np.allclose(image.window_bounds(window), record["bounds"], atol=1e-6, rtol=0)
            or image.transform.b != 0 or image.transform.d != 0
            or image.transform.a <= 0 or image.transform.e >= 0
        ):
            raise ValueError(f"{record['view']}: the pinned RGB raster window changed")
        rgb = image.read(
            (1, 2, 3), window=window,
            out_shape=(3, height, width), resampling=Resampling.average,
        )
    return np.moveaxis(rgb, 0, -1).tobytes()


def ground_grid(record, source):
    from pyproj import Transformer

    left, bottom, right, top = record["bounds"]
    width, height = np.asarray(record["size_px"]) * REGISTRATION_SAMPLES
    east = left + (np.arange(width) + 0.5) * ((right - left) / width)
    north = top - (np.arange(height) + 0.5) * ((top - bottom) / height)
    easting, northing = np.meshgrid(east, north)
    lon, lat = Transformer.from_crs(record["crs"], 4326, always_xy=True).transform(
        easting.ravel(), northing.ravel(),
    )
    return (np.column_stack((lon, lat)) - [source.lon, source.lat]) * source.metres


def resample_projection(image, matrix, points, size):
    width, height = size
    n = REGISTRATION_SAMPLES
    clip = np.c_[points, np.ones(len(points))] @ matrix.T
    if np.any(clip[:, 3] <= 0) or not np.isfinite(clip).all():
        raise ValueError("aerial reference grid has points behind the camera or missing heights")
    ndc = clip[:, :2] / clip[:, 3, None]
    pixels = (ndc * [0.5, -0.5] + 0.5) * image.size - 0.5
    if np.any(pixels < 0) or np.any(pixels > np.asarray(image.size) - 1):
        raise ValueError("camera overscan does not cover the pinned aerial window")
    srgb = np.asarray(image.convert("RGB"), dtype=float) / 255
    linear = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)
    bands = [
        map_coordinates(channel, pixels.T[::-1], order=1).reshape(height, n, width, n)
        for channel in linear.transpose(2, 0, 1)
    ]
    mean = np.stack(bands, axis=-1).mean(axis=(1, 3))
    rgb = np.where(mean <= 0.0031308, mean * 12.92, 1.055 * mean ** (1 / 2.4) - 0.055)
    return Image.fromarray(np.rint(rgb * 255).astype(np.uint8))


def terrain_registration(world, record):
    from outshine.rendering.glsl import projection

    xy = ground_grid(record, world.source)
    names = (*SOIL_MATERIALS, *ROUTE_MATERIALS, "water")
    height = ground_heights((world.local[name] for name in names if name in world.local), xy)
    if not np.isfinite(height).all():
        raise ValueError(f"{record['view']}: reference extends beyond the solved local support")
    plane = record["ground_plane_m"] - world.source.datum
    matrix, *_ = projection(world)
    terrain = np.column_stack((xy, height))
    flat = np.c_[xy, np.full(len(xy), plane)]
    # Horizontal error when the terrain samples are treated as lying in the plane.
    departure = (height - plane) / (world.eye[2] - height)
    shift = np.abs(departure) * np.linalg.norm(xy - world.eye[:2], axis=1)
    diagnostic = {
        "ground_height_range_m": (np.array([height.min(), height.max()]) + world.source.datum).tolist(),
        "flat_projection_shift_p50_p95_max_m": np.percentile(shift, [50, 95, 100]).tolist(),
    }
    if observation := record.get("open_water_observation"):
        diagnostic["observed_open_water"] = observed_open_water(world, record, observation)
    return matrix, terrain, flat, diagnostic


def read_open_water_observation(record, observation):
    feature = json.loads((Path(__file__).parent / observation).read_text())
    properties = feature["properties"]
    if (
        properties["raster_window_sha256"] != record["sha256"]
        or properties["acquisition_date"] != record["date"]
    ):
        raise ValueError(f"{record['view']}: water observation does not match the raster")
    return feature


def observed_open_water(world, record, observation):
    """Measure the fit against a survey image's explicitly visible water."""
    import shapely
    from shapely.geometry import shape

    feature = read_open_water_observation(record, observation)
    source = world.source
    observed = shapely.transform(
        shape(feature["geometry"]), lambda xy: (xy - [source.lon, source.lat]) * source.metres
    )
    if observed.is_empty or not observed.is_valid or observed.area <= 0:
        raise ValueError(f"{record['view']}: water observation requires a valid area")
    fitted = shapely.union_all([body.footprint for body in world.water_plan])
    overlap = observed.intersection(fitted).area
    return {
        "observed_m2": observed.area,
        "fitted_overlap_m2": overlap,
        "fitted_fraction": overlap / observed.area,
        "nearest_fitted_water_m": None if fitted.is_empty else observed.distance(fitted),
    }
