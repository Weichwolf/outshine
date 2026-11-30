"""Limestone exposure and woody exclusions in mapped annual grass glades."""

import numpy as np

from outshine.vegetation.plant_sites import patch_density

GLADE_UNITS = ("STRI-VMI:4340", "STRI-VMI:5131")
LIMESTONE_GLADES = "weathered glade limestone"
GLADE_SURFACES = {
    name: f"{name} with glade limestone"
    for name in (
        "ground",
        "regional soil",
        "forest floor",
        "regional wood",
        "grass",
        "meadow",
        "scrub",
        "bare rock",
    )
}
GLADE_BLENDS = dict.fromkeys(GLADE_SURFACES.values(), LIMESTONE_GLADES)


def mapped_cedar_glades(atlas, source):
    if atlas is None or not any(
        code in atlas.observation_indices for code in GLADE_UNITS
    ):
        return False
    record = atlas.manifest["sources"].get("stones_river_observed_vegetation")
    if record is None:
        return False
    boundary = np.asarray(record["bounds_wgs84"])
    xy = np.array((source.lon, source.lat))
    padding = 2500.0 / source.metres
    return np.all(xy + padding >= boundary[:2]) and np.all(xy - padding <= boundary[2:])


def open_glade_mask(atlas, source, xy):
    lon, lat = (xy / source.metres + [source.lon, source.lat]).T
    observed, _ = atlas.observed_cells(lat, lon)
    return atlas.observation_mask(observed, GLADE_UNITS)


def glade_exposure_weights(atlas, source, points, seed):
    xy = points.reshape(-1, 2)
    mask = open_glade_mask(atlas, source, xy)
    weights = np.zeros(len(xy), dtype="f4")
    if mask.any():
        patches = patch_density(source, xy[mask], seed ^ 0xE715, scale=2.0)
        weights[mask] = 0.16 + 0.79 * patches**1.4
    return weights.reshape(points.shape[:-1])
