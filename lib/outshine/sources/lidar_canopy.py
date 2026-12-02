"""Derive a bounded canopy height grid from pinned first-return lidar tiles."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

import numpy as np
from pyproj import CRS, Transformer
from scipy.ndimage import gaussian_filter, map_coordinates

from .raster import pinned_raster_window
from .tiles import pinned_snapshot


def lidar_canopy_window(recipe, cache):
    ground, transform, crs = pinned_raster_window(recipe["ground"], cache)
    if (
        crs.linear_units != "metre"
        or min(ground.shape) < 2
        or transform.b != 0
        or transform.d != 0
        or min(abs(transform.a), abs(transform.e)) == 0
    ):
        raise ValueError("lidar canopy requires a north-aligned ground grid in metres")
    width = 4 * ground.size

    def derive(url):
        import laspy

        root = url.rsplit("/", 1)[0]
        tiles = recipe["tiles"]
        if not 1 <= len(tiles) <= 128 or any(
            len(tile.split("-")) != 4
            or not all(part.isascii() and part.isdecimal() for part in tile.split("-"))
            for tile in tiles
        ):
            raise ValueError("lidar canopy requires a bounded set of EPT data keys")
        source_crs = CRS.from_epsg(recipe["point_crs"])
        to_ground = Transformer.from_crs(source_crs, crs, always_xy=True)
        to_lidar = Transformer.from_crs(crs, source_crs, always_xy=True)
        a, b = transform * (0, 0), transform * ground.shape[::-1]
        west, south, east, north = to_lidar.transform_bounds(
            *np.minimum(a, b), *np.maximum(a, b)
        )

        def points(tile):
            data = pinned_snapshot(
                {"url": f"{root}/ept-data/{tile}.laz", "sha256": tiles[tile]},
                cache,
                max_bytes=2 * 1024**2,
            )
            with laspy.open(BytesIO(data)) as stream:
                if (
                    stream.header.parse_crs() != source_crs
                    or stream.header.point_count > 200_000
                ):
                    raise ValueError(f"unexpected lidar CRS or tile size: {tile}")
                cloud = stream.read()
            x, y = np.asarray(cloud.x), np.asarray(cloud.y)
            keep = (x >= west) & (x <= east) & (y >= south) & (y <= north)
            x, y = to_ground.transform(x[keep], y[keep])
            columns, rows = (~transform) * (x, y)
            return np.column_stack(
                (
                    rows,
                    columns,
                    cloud.z[keep],
                    cloud.classification[keep],
                    cloud.return_number[keep],
                )
            )

        with ThreadPoolExecutor(max_workers=5) as pool:
            observations = np.concatenate(list(pool.map(points, sorted(tiles))))
        height = first_return_canopy(
            ground, transform, observations, recipe["height_band_m"]
        )
        return height.astype("<f4").tobytes()

    data = pinned_snapshot(recipe, cache, max_bytes=width, extract=derive)
    if len(data) != width:
        raise ValueError("incorrect lidar canopy grid length")
    return np.frombuffer(data, dtype="<f4").reshape(ground.shape), transform, crs


def first_return_canopy(ground, transform, points, height_band):
    """Use repeated elevated first returns above locally supported bare earth."""
    rows, cols, z, code, order = points.T
    height, width = ground.shape
    inside = (
        (rows >= 0.5) & (rows <= height - 0.5) & (cols >= 0.5) & (cols <= width - 0.5)
    )
    rows, cols, z, code, order = (
        field[inside] for field in (rows, cols, z, code, order)
    )
    xy = (rows - 0.5, cols - 0.5)
    residual = z - map_coordinates(ground, xy, order=1)
    row_pitch, col_pitch = abs(transform.e), abs(transform.a)
    grade = np.hypot(*np.gradient(ground, row_pitch, col_pitch))
    stable = np.isfinite(residual) & (map_coordinates(grade, xy, order=1) < 0.85)
    controls = residual[stable & (code == 2)]
    if not len(controls) or abs(offset := np.median(controls)) > 0.30:
        raise ValueError("bare-earth lidar returns do not agree with the pinned ground")
    residual -= offset
    first = stable & (order == 1) & np.isin(code, (1, 2, 3, 4, 5))
    low, high = height_band
    elevated = first & (code != 2) & (residual >= low) & (residual < high)
    index = rows.astype(int) * width + cols.astype(int)
    sigma = (1.0 / row_pitch, 1.0 / col_pitch)

    def density(mask, weights=None):
        count = np.bincount(index[mask], weights=weights, minlength=ground.size)
        return gaussian_filter(
            count.reshape(ground.shape).astype(float), sigma, mode="constant"
        )

    hits = density(elevated)
    exposure = density(first)
    total = density(elevated, residual[elevated])
    # Use density per square metre to reject isolated high returns on steep edges.
    eligible = (hits >= 0.55 * row_pitch * col_pitch) & (hits >= 0.25 * exposure)
    result = np.divide(total, hits, out=np.zeros_like(hits), where=eligible)
    return np.where(np.isfinite(ground), np.round(result, 2), np.nan)
