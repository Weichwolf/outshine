"""Projected footprints and generic plant forms for screened low-cover surveys."""

from functools import cache

import numpy as np
import shapely
from pyproj import Transformer
from rasterio.features import shapes
from shapely.geometry import shape

from outshine.vegetation.blade_surface import Blade

FORB_LEAVES = "woodland low leaves"
DRY_GROUND_FORB = "dry ground herb leaves"
CURED_GROUND_FORB = "cured ground herb leaves"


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
def forb_clump(short, variant, *, dry_ground=False, detailed=False):
    """Basal rosettes with arching outer leaves and an upright growing centre."""
    rng = np.random.default_rng(87563 + variant)
    vertices, faces = [], []
    if dry_ground:
        count = (6, 8, 7)[variant]
        lengths = (0.055, 0.127)
        width = (0.17, 0.25, 0.31)[variant]
    else:
        count = 7 if short else 10
        lengths = (0.089, 0.175)
        width = (0.43, 0.27, 0.37)[variant]
    length_scale = (0.77 if dry_ground else 0.86) if short else 1.08
    for index in range(count):
        inner = index / (count - 1)
        size = rng.uniform(*lengths) * length_scale * (1.10 - 0.22 * inner)
        bearing = index * 2.39996 + rng.uniform(-0.27, 0.27)
        pitch = 0.68 + 0.69 * inner + rng.uniform(-0.12, 0.12)
        petiole = size * (0.14, 0.09, 0.21)[variant]
        blade = Blade(
            length=size, width=width * size, widest=(0.39, 0.50, 0.61)[variant],
            bend=-rng.uniform(0.78, 1.04) * (1 - 0.74 * inner),
            fold=rng.uniform(0.11, 0.26), twist=rng.uniform(-0.36, 0.36),
            lobes=0, petiole=petiole, base_fill=0.065,
        )
        leaf = blade.mesh(8, across=2) if detailed else blade.mesh(4)
        across, forward, rise = leaf["vertices"].T
        # The blade origin is the top of the petiole. Seat its other end in soil.
        forward = forward + petiole
        horizontal = np.cos(pitch) * forward - np.sin(pitch) * rise
        height = np.sin(pitch) * forward + np.cos(pitch) * rise - 0.003
        east = across * np.cos(bearing) - horizontal * np.sin(bearing)
        north = across * np.sin(bearing) + horizontal * np.cos(bearing)
        faces.append(leaf["faces"] + sum(map(len, vertices)))
        vertices.append(np.column_stack((east, north, height)))
    return np.concatenate(vertices), np.concatenate(faces)
