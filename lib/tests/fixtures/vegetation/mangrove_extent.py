"""Read release-pinned Global Mangrove Watch windows on the atlas grid."""

import hashlib
from math import ceil, floor

import numpy as np
import rasterio
from outshine.sources.habitat_grid import TILE_CELLS
from rasterio.windows import Window

ARCHIVE_NAME = "gmw_mng_2020_v4019_gtiff.zip"
SOURCE = {
    "url": "https://zenodo.org/records/12756047/files/gmw_mng_2020_v4019_gtiff.zip?download=1",
    "metadata_url": "https://doi.org/10.5281/zenodo.12756047",
    "release": "Global Mangrove Watch 2020 v4.0.19",
    "license": "CC-BY-4.0",
    "sha256": "ead1a893d0578880ae7f63f22ee72f55518f999515b5ad32d65aeecb7b2804c8",
}
NATIVE_DEGREES = 0.0001


def mangrove_window(bounds, archive, members):
    west, south, east, north = bounds
    # Release members are named by their northwest corner.
    latitude, longitude = ceil((south + north) / 2), floor((west + east) / 2)
    name = f"{'N' if latitude >= 0 else 'S'}{abs(latitude):02d}"
    name += f"{'E' if longitude >= 0 else 'W'}{abs(longitude):03d}"
    member = f"GMW_{name}_v4019_mng.tif"
    if member not in members:
        return None
    uri = f"/vsizip/{archive.resolve()}/{member}"
    with rasterio.open(uri) as raster:
        if (
            raster.crs is None or raster.crs.to_epsg() != 4326
            or not np.allclose(raster.res, NATIVE_DEGREES, rtol=0, atol=1e-12)
        ):
            raise ValueError(f"unexpected Global Mangrove Watch grid in {member}")
        window = Window(
            round((west - raster.bounds.left) / NATIVE_DEGREES),
            round((raster.bounds.top - north) / NATIVE_DEGREES),
            round((east - west) / NATIVE_DEGREES),
            round((north - south) / NATIVE_DEGREES),
        )
        if not (
            0 <= window.col_off <= raster.width - window.width
            and 0 <= window.row_off <= raster.height - window.height
        ):
            raise ValueError(f"atlas window {bounds} outside {member}")
        values = raster.read(1, window=window, out_shape=(TILE_CELLS, TILE_CELLS))
    if values.dtype != np.dtype("u1") or values.max() > 1:
        raise ValueError(f"invalid Global Mangrove Watch mask in {member}")
    return values, {
        "archive_sha256": SOURCE["sha256"],
        "member": member,
        "window": bounds,
        "pixel_sha256": hashlib.sha256(values.tobytes()).hexdigest(),
    }
