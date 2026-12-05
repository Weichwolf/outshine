"""Montane woodland composition and grouped spruce needle sprays."""

import numpy as np
import shapely

from outshine.vegetation.woodland_habitat import conifer_share, thermal_ceiling
from outshine.weather.climate_normals import climate_normals

SPRAY_WIDTH_M = 0.156


def conifer_sites(source, xy, relative_height, rank, *, features=None):
    if not getattr(source, "development_land_cover", True):
        longitude, latitude = (xy / source.metres + [source.lon, source.lat]).T
        monthly = climate_normals().sample(latitude, longitude, 7)
        warmth = thermal_ceiling(latitude, relative_height + source.datum, monthly.warmest_temperature)
        return rank < conifer_share(warmth)
    share = np.zeros(len(xy))
    if 43.5 <= source.lat <= 49.5 and 5 <= source.lon <= 17:
        # A montane fallback for untyped forest in the central European reference.
        fraction = np.clip((relative_height + source.datum - 1200) / 370, 0, 1)
        share = fraction**2 * (3 - 2 * fraction)
    leaf_types = {"broadleaved": 0.0, "mixed": 0.5, "needleleaved": 1.0}
    for layer, shape, tags in source.features if features is None else features:
        leaf_type = tags.get("leaf_type")
        if (
            layer == "landcover"
            and tags.get("class") == "wood"
            and leaf_type in leaf_types
        ):
            share[shapely.contains_xy(shape, *xy.T)] = leaf_types[leaf_type]
    return rank < share


def needle_sprays(plant, step, *, spray_width=SPRAY_WIDTH_M, cross_width=0.83):
    """Use two intersecting tapered profiles per physical needle window."""
    span = 0.12 * np.sqrt(step)
    budget = plant.window_summary(nominal_span_m=span)
    windows = plant.windows(budget["axes"], budget["windows"], nominal_span_m=span)
    retained = windows["orders"] == 2 if step >= 16 else slice(None)
    pattern = plant.patterns[2]
    groups = windows["needle_counts"][retained] / pattern.group_size
    length = (groups - 1) * pattern.spacing + max(
        3.3 * plant.needles[0].length, 0.27 * spray_width
    )
    width = spray_width * (0.88 + 0.12 * np.cos(windows["phases"][retained]))
    profile = np.array(
        [
            [0, -0.5],
            [0.35, -0.28],
            [0.49, -0.01],
            [0.28, 0.35],
            [0, 0.5],
            [-0.32, 0.26],
            [-0.47, -0.07],
            [-0.30, -0.34],
            [0, 0],
        ]
    )
    if step >= 16:
        # The side shoots are subpixel here. Represent them around their parent twig.
        width *= np.sqrt(sum(plant.needle_counts) / plant.needle_counts[2])
        profile = profile[[0, 2, 4, 6]]
        faces = np.array([[0, 1, 2], [0, 2, 3]])
    else:
        edge = np.arange(len(profile) - 1)
        faces = np.column_stack(
            (np.full_like(edge, len(edge)), edge, np.roll(edge, -1))
        )
    across = profile[:, 0] * width[:, None]
    along = profile[:, 1] * length[:, None]
    frames = windows["frames"][retained]
    centres = (
        windows["origins"][retained, None, :] + along[..., None] * frames[:, None, :, 1]
    )
    vertices = np.stack(
        [
            centres + across[..., None] * frames[:, None, :, 0],
            centres + cross_width * across[..., None] * frames[:, None, :, 2],
        ],
        axis=1,
    ).reshape(-1, 3)
    face_offsets = len(profile) * np.arange(len(centres) * 2)
    return vertices, (faces + face_offsets[:, None, None]).reshape(-1, 3)
