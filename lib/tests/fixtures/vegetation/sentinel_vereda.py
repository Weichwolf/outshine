"""Compile a pinned Sentinel-2 observation of the dry-season vereda."""

import hashlib
import io
import json
from pathlib import Path

import numpy as np
import shapely
from outshine.vegetation.atlas import tile_bounds
from outshine.vegetation.vereda import VEREDA_CORE, VEREDA_MARGIN
from rasterio.features import shapes
from rasterio.transform import Affine
from rasterio.warp import Resampling, reproject, transform_geom
from shapely.geometry import shape

EXTENT = shapely.box(-46.667, -10.571, -46.655, -10.559)
RECEIPT = Path(__file__).with_name("development") / "jalapao-sentinel.json"


def decode_bands(receipt):
    data = RECEIPT.with_name(receipt["window"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != receipt["sha256"]:
        raise ValueError("changed Jalapão Sentinel window")
    with np.load(io.BytesIO(data), allow_pickle=False) as archive:
        for name, band in receipt["bands"].items():
            samples = archive[name]
            width, height = band["window"][2:]
            if (
                samples.shape != (height, width)
                or samples.dtype != np.dtype("<u2")
                or hashlib.sha256(samples.tobytes()).hexdigest() != band["sha256"]
            ):
                raise ValueError(f"changed Jalapão Sentinel band {name}")
            values = samples.astype(np.float32) * band["scale"] + band["offset"]
            values[samples == 0] = np.nan
            yield name, values


def vereda_classes(red, nir, swir, scene):
    ndvi = (nir - red) / np.maximum(nir + red, 1e-4)
    ndmi = (nir - swir) / np.maximum(nir + swir, 1e-4)
    clear_land = np.isin(scene, (4, 5))
    margin = clear_land & (ndvi >= 0.32) & (ndmi >= -0.015)
    core = margin & (ndvi >= 0.43) & (ndmi >= 0.035)
    return margin.astype(np.uint8) + core


def jalapao_observations(keys, offset):
    region = shapely.union_all(
        [shapely.box(*tile_bounds(key)).intersection(EXTENT) for key in keys]
    )
    if not region.area:
        return [], [], {}
    receipt = json.loads(RECEIPT.read_text())
    arrays = dict(decode_bands(receipt))
    red_band = receipt["bands"]["red"]
    affine, crs = Affine(*red_band["transform"]), red_band["crs"]
    for name in ("swir16", "scl"):
        band = receipt["bands"][name]
        target = np.full_like(arrays["red"], np.nan)
        reproject(
            arrays[name],
            target,
            src_transform=Affine(*band["transform"]),
            src_crs=band["crs"],
            dst_transform=affine,
            dst_crs=crs,
            src_nodata=np.nan,
            dst_nodata=np.nan,
            resampling=Resampling.nearest,
        )
        arrays[name] = target
    classes = vereda_classes(
        arrays["red"], arrays["nir"], arrays["swir16"], arrays["scl"]
    )
    polygons = []
    for geometry, value in shapes(classes, mask=classes > 0, transform=affine):
        if shape(geometry).area < 200:
            continue
        polygon = shapely.make_valid(shape(transform_geom(crs, "EPSG:4326", geometry)))
        clipped = polygon.intersection(region)
        if clipped.area:
            polygons.append((clipped, offset + int(value)))
    records = [
        {
            "map_unit": unit,
            "label": label,
            "map_year": 2023,
            "height_class": 0,
            "density_class": 0,
        }
        for unit, label in (
            (VEREDA_MARGIN, "Moist vegetation signal on the dry-season image"),
            (VEREDA_CORE, "Strong moist vegetation signal on the dry-season image"),
        )
    ]
    return records, polygons, {"jalapao_sentinel_vegetation": receipt}
