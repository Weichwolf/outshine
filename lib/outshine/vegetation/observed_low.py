"""Projected footprints and generic plant forms for screened low-cover surveys."""

from functools import cache

import numpy as np
import shapely
from pyproj import Transformer
from rasterio.features import shapes
from shapely.geometry import shape

from outshine.vegetation.blade_surface import Blade

FORB_LEAVES = "woodland low leaves"


def opening_footprint(survey, source):
    """Project optically assessed ground and keep coherent openings."""
    to_geographic = Transformer.from_crs(survey.crs, 4326, always_xy=True).transform
    origin = np.array((source.lon, source.lat))

    def project(points):
        lon, lat = to_geographic(*points.T)
        delta = (lon - origin[0] + 180) % 360 - 180
        return np.column_stack((delta, lat - origin[1])) * source.metres

    polygons = (
        shapely.transform(shape(geometry), project)
        for geometry, _ in shapes(survey.mask.astype("u1"), mask=survey.valid, transform=survey.affine)
    )
    # Retain measured margins while avoiding near-collinear mesh constraints.
    return shapely.union_all([
        shapely.make_valid(polygon).simplify(0.18).buffer(-0.30, quad_segs=2)
        for polygon in polygons if polygon.area >= 5
    ])


@cache
def forb_clump(short, variant):
    rng = np.random.default_rng(87563 + variant)
    vertices, faces = [], []
    for index in range(7 if short else 10):
        size = rng.uniform(0.089, 0.175) * (0.86 if short else 1.08)
        leaf = Blade(length=size, width=0.38 * size, widest=0.46,
                     bend=0.36, fold=0.29, lobes=0, petiole=0.007).mesh(3)
        bearing = index * 2.39996 + rng.uniform(-0.27, 0.27)
        pitch = rng.uniform(0.19, 1.07)
        across, forward, rise = leaf["vertices"].T
        horizontal = np.cos(pitch) * forward - np.sin(pitch) * rise
        height = np.sin(pitch) * forward + np.cos(pitch) * rise + (index % 3) * 0.036
        east = across * np.cos(bearing) - horizontal * np.sin(bearing)
        north = across * np.sin(bearing) + horizontal * np.cos(bearing)
        faces.append(leaf["faces"] + sum(map(len, vertices)))
        vertices.append(np.column_stack((east, north, height)))
    return np.concatenate(vertices), np.concatenate(faces)
