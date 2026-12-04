"""Read content-addressed native windows from tiled rasters and bounded exports."""

import gzip
from io import BytesIO
from urllib.request import Request, urlopen
from zipfile import ZipFile

import numpy as np

from .tiles import pinned_snapshot


def pinned_raster_window(recipe, cache, *, max_dimension=512):
    import rasterio
    from affine import Affine
    from rasterio.windows import Window

    col, row, width, height = recipe["window"]
    if (
        any(type(value) is not int for value in recipe["window"])
        or min(col, row) < 0
        or not (1 <= width <= max_dimension and 1 <= height <= max_dimension)
    ):
        raise ValueError("expected a bounded native raster window")
    window = Window(col, row, width, height)
    transform = Affine(*recipe["transform"])
    crs = rasterio.crs.CRS.from_user_input(recipe["crs"])
    size = 4 * width * height

    def read_window(raster, url):
        if (
            raster.crs != crs
            or raster.window_transform(window) != transform
            or col + width > raster.width
            or row + height > raster.height
        ):
            raise ValueError(f"pinned raster grid changed: {url}")
        values = raster.read(1, window=window, masked=True)
        return values.astype("<f4").filled(np.nan).tobytes()

    def extract(url):
        if snapshot := recipe.get("window_snapshot"):
            with gzip.open(snapshot, "rb") as stream:
                return stream.read(size + 1)
        member = recipe.get("archive_member")
        if member or recipe.get("download", False):
            request = Request(
                url, headers={"User-Agent": "Outshine reference renderer/1.0"}
            )
            limit = (32 if member else 4) * 1024**2
            with urlopen(request, timeout=45) as response:
                data = response.read(limit + 1)
            if not 0 < len(data) <= limit:
                raise ValueError(f"invalid raster download size: {url}")
            if member:
                with ZipFile(BytesIO(data)) as archive:
                    entry = archive.getinfo(member)
                    if not 0 < entry.file_size <= limit:
                        raise ValueError(f"invalid raster archive member size: {url}")
                    data = archive.read(entry)
            with rasterio.MemoryFile(data) as memory, memory.open() as raster:
                return read_window(raster, url)
        with (
            rasterio.Env(
                GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="20"
            ),
            rasterio.open(f"/vsicurl/{url}") as raster,
        ):
            return read_window(raster, url)

    data = pinned_snapshot(recipe, cache, max_bytes=size, extract=extract)
    if len(data) != size:
        raise ValueError("incorrect pinned raster window length")
    return np.frombuffer(data, dtype="<f4").reshape(height, width), transform, crs


def pinned_raster_mosaic(recipes, cache):
    """Join native windows on one grid before interpolating their heights."""
    if not recipes:
        raise ValueError("a raster mosaic requires native windows")
    windows = [pinned_raster_window(recipe, cache) for recipe in recipes]
    _, frame, crs = windows[0]
    inverse = ~frame
    pieces = []
    for values, transform, part_crs in windows:
        basis = (transform.a, transform.b, transform.d, transform.e)
        origin = inverse * (transform.c, transform.f)
        offset = np.rint(origin).astype(int)
        if (
            part_crs != crs or basis != (frame.a, frame.b, frame.d, frame.e)
            or not np.allclose(origin, offset, atol=1e-7, rtol=0)
        ):
            raise ValueError("raster mosaic windows require a common native grid")
        pieces.append((values, offset, offset + values.shape[::-1]))
    lo = np.min([start for _, start, _ in pieces], axis=0)
    hi = np.max([stop for _, _, stop in pieces], axis=0)
    width, height = hi - lo
    if max(width, height) > 512:
        raise ValueError("raster mosaic exceeds the native window limit")
    mosaic = np.full((height, width), np.nan, dtype="<f4")
    used = np.zeros(mosaic.shape, dtype=bool)
    for values, start, stop in pieces:
        col, row = start - lo
        right, bottom = stop - lo
        slots = np.s_[row:bottom, col:right]
        if used[slots].any():
            raise ValueError("raster mosaic windows overlap")
        mosaic[slots] = values
        used[slots] = True
    return mosaic, frame * frame.translation(*lo), crs
