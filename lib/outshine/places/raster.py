"""Read content-addressed native windows from remotely tiled rasters."""

import numpy as np

from .sources import pinned_snapshot


def pinned_raster_window(recipe, cache):
    import rasterio
    from affine import Affine
    from rasterio.windows import Window

    col, row, width, height = recipe["window"]
    if (
        any(type(value) is not int for value in recipe["window"])
        or min(col, row) < 0
        or not (1 <= width <= 512 and 1 <= height <= 512)
    ):
        raise ValueError("expected a bounded native raster window")
    window = Window(col, row, width, height)
    transform = Affine(*recipe["transform"])
    crs = rasterio.crs.CRS.from_epsg(recipe["crs"])
    size = 4 * width * height

    def extract(url):
        with (
            rasterio.Env(
                GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="20"
            ),
            rasterio.open(f"/vsicurl/{url}") as raster,
        ):
            if (
                raster.crs != crs
                or raster.window_transform(window) != transform
                or col + width > raster.width
                or row + height > raster.height
            ):
                raise ValueError(f"pinned raster grid changed: {url}")
            values = raster.read(1, window=window, masked=True)
            return values.astype("<f4").filled(np.nan).tobytes()

    data = pinned_snapshot(recipe, cache, max_bytes=size, extract=extract)
    if len(data) != size:
        raise ValueError("incorrect pinned raster window length")
    return np.frombuffer(data, dtype="<f4").reshape(height, width), transform, crs
