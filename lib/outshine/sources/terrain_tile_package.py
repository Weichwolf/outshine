"""Sample a pinned grayscale terrain display cache with an explicit height calibration."""

import json
from io import BytesIO
from zipfile import ZipFile

import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt, gaussian_filter

from .tiles import pinned_snapshot

ENTRY_OFFSET = 64
INDEX_BYTES = 8
OFFSET_MASK = (1 << 40) - 1


def image_tile(bundle, row, col, packet_size, size):
    index = ENTRY_OFFSET + INDEX_BYTES * (row * packet_size + col)
    word = int.from_bytes(bundle[index : index + INDEX_BYTES], "little")
    offset, length = word & OFFSET_MASK, word >> 40
    if not length:
        return np.full(size, np.nan, dtype="f4")
    if offset + length > len(bundle):
        raise ValueError("terrain tile lies outside its cache bundle")
    with Image.open(BytesIO(bundle[offset : offset + length])) as image:
        rgba = np.asarray(image.convert("RGBA"))
    if rgba.shape != (*size, 4) or np.any(
        (np.ptp(rgba[:, :, :3], axis=2) > 1) & (rgba[:, :, 3] == 255)
    ):
        raise ValueError("expected a grayscale terrain cache tile")
    return np.where(rgba[:, :, 3] == 255, rgba[:, :, 0], np.nan).astype("f4")


def display_terrain_window(recipe, cache):
    from affine import Affine
    from rasterio.crs import CRS

    col, row, width, height = recipe["window"]
    zoom = recipe["cache_zoom"]
    floor, metres_per_level = recipe["height_calibration_m"]
    blur = recipe["smooth_m"]
    edge_reach, edge_ceiling = recipe.get("low_edge_m", (0.0, floor))
    if (
        not all(type(v) is int for v in (col, row, width, height, zoom))
        or min(col, row) < 0
        or not (1 <= width <= 3072 and 1 <= height <= 3072)
        or not (0 <= zoom <= 24)
        or not np.isfinite(
            (floor, metres_per_level, blur, edge_reach, edge_ceiling)
        ).all()
        or not (
            metres_per_level > 0
            and blur > 0
            and edge_reach >= 0
            and edge_ceiling >= floor
        )
    ):
        raise ValueError("invalid terrain cache window or calibration")
    payload = pinned_snapshot(recipe, cache, max_bytes=32 * 1024**2)
    with ZipFile(BytesIO(payload)) as archive:
        metadata = json.loads(archive.read("root.json"))
        tile_info = metadata["tileInfo"]
        index_crs = int(tile_info["spatialReference"]["latestWkid"])
        resolution = next(
            (
                level["resolution"]
                for level in tile_info["lods"]
                if level["level"] == zoom
            ),
            None,
        )
        packet = metadata["storageInfo"]["packetSize"]
        size = (tile_info["rows"], tile_info["cols"])
        if (
            index_crs != recipe["crs"]
            or metadata["storageInfo"]["storageFormat"]
            != "esriMapCacheStorageModeCompactV2"
            or not (1 <= packet <= 256 and size == (256, 256))
            or resolution is None
            or not np.isfinite(resolution)
            or resolution <= 0
        ):
            raise ValueError("unsupported terrain display cache layout")
        planes = cache_window(archive, zoom, packet, size, col, row, width, height)
        origin = tile_info["origin"]
    valid = np.isfinite(planes)
    if not valid.any():
        raise ValueError("terrain display cache has no data in the pinned window")
    sigma = blur / resolution
    smoothed = gaussian_filter(np.where(valid, planes, 0), sigma)
    coverage = gaussian_filter(valid.astype("f4"), sigma)
    heights = np.full(planes.shape, np.nan, dtype="f4")
    heights[valid] = floor + metres_per_level * smoothed[valid] / coverage[valid]
    if edge_reach:
        distance, indices = distance_transform_edt(
            ~valid,
            sampling=resolution,
            return_indices=True,
        )
        nearest = heights[tuple(indices)]
        edge = (~valid) & (distance <= edge_reach) & (nearest <= edge_ceiling)
        heights[edge] = nearest[edge]
    affine = Affine(resolution, 0, origin["x"], 0, -resolution, origin["y"])
    return heights, affine * Affine.translation(col, row), CRS.from_epsg(index_crs)


def cache_window(archive, zoom, packet, size, col, row, width, height):
    tile_height, tile_width = size
    left, top = col // tile_width, row // tile_height
    right, bottom = (col + width - 1) // tile_width, (row + height - 1) // tile_height
    window = np.full(
        ((bottom - top + 1) * tile_height, (right - left + 1) * tile_width),
        np.nan,
        dtype="f4",
    )
    bundles = {}
    for y in range(top, bottom + 1):
        for x in range(left, right + 1):
            start_row, start_col = y - y % packet, x - x % packet
            name = f"tile/L{zoom:02d}/R{start_row:04x}C{start_col:04x}.bundle"
            if name not in bundles:
                bundles[name] = (
                    archive.read(name) if name in archive.namelist() else None
                )
            if (bundle := bundles[name]) is not None:
                y0, x0 = (y - top) * tile_height, (x - left) * tile_width
                window[y0 : y0 + tile_height, x0 : x0 + tile_width] = image_tile(
                    bundle,
                    y % packet,
                    x % packet,
                    packet,
                    size,
                )
    return window[
        row % tile_height : row % tile_height + height,
        col % tile_width : col % tile_width + width,
    ]
