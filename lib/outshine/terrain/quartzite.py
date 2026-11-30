"""Exposed quartzite over mapped units in the southern Espinhaço."""

import numpy as np

from outshine.vegetation.plant_sites import patch_density

BALDIM_SOURCE = "baldim_geology"
BALDIM_NAMESPACE = "SGB-100K"
QUARTZITE_SYMBOLS = ("MP3edgm", "NP12miqt")
QUARTZITE_UNITS = tuple(f"{BALDIM_NAMESPACE}:{symbol}" for symbol in QUARTZITE_SYMBOLS)
QUARTZITE_REACH_M = 7600


def quartzite_cover(cover, dem, xy, land, seed):
    """Return grid indices and premultiplied hillside reflectance in mapped terrain."""
    atlas = cover.atlas
    source = cover.source
    lon, lat = cover.coordinates(xy)
    allowed = np.isin(land, (10, 20, 30, 60))
    rows = np.flatnonzero(allowed)
    geology = atlas.geology_cells(lat[allowed], lon[allowed])
    mapped = np.isin(
        geology,
        [
            atlas.geology_indices[u]
            for u in QUARTZITE_UNITS
            if u in atlas.geology_indices
        ],
    )
    rows = rows[mapped]
    if not len(rows):
        return rows, np.empty((0, 4))
    compass = np.array(((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)))
    step = 18.0
    points = xy[rows, None, :] + step * compass
    longitude, latitude = cover.coordinates(points.reshape(-1, 2))
    height, _ = dem.sample_with_zoom(latitude, longitude, allow_missing=True)
    height = height.reshape(-1, len(compass))
    valid = np.isfinite(height).all(axis=1)
    height, rows = height[valid], rows[valid]
    centre, west, east, south, north = height.T
    grade = np.hypot(east - west, north - south) / (2 * step)
    slope_break = np.maximum(
        np.abs(east + west - 2 * centre), np.abs(north + south - 2 * centre)
    )
    erosion = patch_density(source, xy[rows], seed ^ 0x03A4, scale=5.1)
    seams = patch_density(source, xy[rows], seed ^ 0xA11D, scale=12.7)
    depth = centre + 19 * erosion + 47 * seams
    layering = 0.60 * np.sin(2 * np.pi * depth / 47) + 0.40 * np.sin(
        2 * np.pi * depth / 29
    )
    ledges = np.clip(0.5 + 0.63 * layering, 0, 1)

    threshold = np.where(land[rows] == 10, 0.57, 0.23)
    inclination = np.clip((grade - threshold) / 0.46, 0, 1)
    erosion_weight = np.clip(
        0.22 + 0.41 * erosion + 0.41 * ledges + 0.075 * slope_break, 0, 1
    )
    bare = np.where(land[rows] == 60, 0.83 * np.clip((grade - 0.09) / 0.19, 0, 1), 0)
    exposure = np.maximum(inclination * erosion_weight, bare)
    hillside = np.clip((grade - threshold + 0.08) / 0.28, 0, 1)
    weight = np.maximum(exposure, hillside * np.where(land[rows] == 10, 0.38, 0.85))
    low, high = np.asarray(
        atlas.manifest["sources"][BALDIM_SOURCE]["bounds_wgs84"]
    ).reshape(2, 2)
    coordinates = np.column_stack((lon[rows], lat[rows]))
    margin = (np.minimum(coordinates - low, high - coordinates) * source.metres).min(
        axis=1
    )
    fade = np.clip(margin / 320, 0, 1)
    weight *= fade * fade * (3 - 2 * fade)

    weathered = np.array((0.055, 0.060, 0.063))
    fresh = np.array((0.191, 0.180, 0.164))
    rock = (
        weathered
        + (fresh - weathered) * (0.07 + 0.68 * ledges + 0.17 * erosion)[:, None]
    )
    green = np.array((0.066, 0.101, 0.047))
    dry = np.array((0.121, 0.111, 0.062))
    pockets = (green + cover.cerrado_straw * (dry - green)) * (
        0.63 + 0.44 * erosion
    )[:, None]
    colour = pockets + (rock - pockets) * exposure[:, None]
    return rows, np.column_stack((colour * weight[:, None], weight))
