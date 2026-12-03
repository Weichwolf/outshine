"""Size cohorts for moist Guinean forests, calibrated against Kakum plots."""

from dataclasses import replace

import numpy as np

from outshine.vegetation.borneo_trees import borneo_plan

GUINEAN_FORESTS = (11, 30)
GUINEAN_TREE = "guinean broadleaf"
BARK = f"{GUINEAN_TREE} bark"
HEIGHTS_M = (7.7, 13.4, 20.2, 25.8, 34.4)
CROWN_WIDTHS_M = (5.0, 7.3, 12.8, 15.4, 18.0)


def forest_evidence(cover, xy):
    lon, lat = cover.coordinates(xy)
    observed, region = cover.atlas.land_cells(lat, lon)
    return np.isin(region, GUINEAN_FORESTS) & (observed == 10)


def guinean_forms(family, canopy):
    return np.where(canopy, 2 + np.searchsorted((0.60, 0.94), family), family >= 0.60)


def guinean_plan(form):
    """Use shade cohorts, tall canopy trees and occasional stout emergents."""
    base = borneo_plan(form)
    stem, limbs, twigs, sprays = base.levels
    stem = replace(
        stem,
        length=HEIGHTS_M[form],
        base_radius=(0.069, 0.132, 0.198, 0.292, 0.46)[form],
        bend=(0.08, 0.19, 0.056, 0.11, 0.062)[form],
    )
    # Overlapping shade and canopy crowns close the stand beneath the emergents.
    limbs = replace(
        limbs,
        branches=(8, 10, 11, 12, 12)[form],
        first=(0.28, 0.30, 0.36, 0.43, 0.62)[form],
        length=(2.55, 4.20, 8.20, 8.80, 8.95)[form],
        angle=(0.90, 1.17, 1.05, 0.96, 1.19)[form],
        angle_variation=0.38,
        azimuth_variation=0.83,
    )
    twigs = replace(
        twigs,
        length=twigs.length * (1.10, 1.12, 1.12, 1.10, 1.0)[form],
        upward_bias=0.24,
        angle_variation=0.41,
    )
    sprays = replace(sprays, branches=10, leaf_internode=0.028, leaf_sky_alignment=0.68)
    leaves = tuple(
        replace(blade, length=1.18 * blade.length, width=1.27 * blade.width)
        for blade in base.blades
    )
    return replace(
        base, seed=74071 + 43 * form, levels=(stem, limbs, twigs, sprays), blades=leaves
    )
