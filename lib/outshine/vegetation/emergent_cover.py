"""Filtered reflectance of emergent plant communities on the mapped bank."""

import numpy as np
import shapely

from outshine.vegetation.landscape_cover import LandscapeCover, geographic_cover_grid
from outshine.vegetation.waterline_plants import bank_density, bank_mesh_share


def emergent_bank_cover(source, stands, water, exclusion, eye, seed, *, trail_materials=()):
    origin = shapely.Point(eye)
    patches = [
        (patch, stand.banks) for stand in stands
        if (patch := stand.local_polygon(source)).dwithin(origin, 1800)
    ]
    if not patches:
        return None
    lower, upper = np.asarray(shapely.total_bounds([patch for patch, _ in patches])).reshape(2, 2)
    offset = np.array([source.lon, source.lat])
    lower = (lower - 4) / source.metres + offset
    upper = (upper + 4) / source.metres + offset
    extent = upper - lower
    resolution = min(64_000, 2046 / extent.max(), np.sqrt(350_000 / extent.prod()))
    grid = geographic_cover_grid(source, lower, upper, resolution)
    if grid is None:
        return None
    points, _, transform = grid
    xy = points.reshape(-1, 2)
    available = ~shapely.intersects_xy(shapely.union(water, exclusion), *xy.T)
    pixels = np.zeros((len(xy), 4))
    for patch, growth in patches:
        take = available & shapely.intersects_xy(patch, *xy.T)
        subset = xy[take]
        residual = 1 - bank_mesh_share(subset, eye, growth)
        density = bank_density(source, subset, patch, seed, growth)
        fraction = density * (growth.ground_cover + (1 - growth.ground_cover) * residual)
        live, dry = np.asarray(growth.colours)
        green = growth.ground_live + (0.74 - growth.ground_live) * residual
        colour = dry + green[:, None] * (live - dry)
        pixels[take, :3] += 0.76 * colour * fraction[:, None]
        pixels[take, 3] += fraction
    pixels /= np.maximum(1, pixels[:, 3:4])
    return LandscapeCover(
        np.rint(255 * pixels).astype(np.uint8).reshape((*points.shape[:2], 4)),
        transform,
        frozenset(("ground", "grass", "scrub", "meadow", "wetland", "regional soil", *trail_materials)),
    )
