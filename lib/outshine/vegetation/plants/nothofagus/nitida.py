"""Evergreen Coihue de Chiloé cohorts in the Valdivian coastal rainforest."""

from functools import cache

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan

TAXON_ID = "outshine:taxon:wcvp:135781"
SPECIES = "Nothofagus nitida"
BARK = f"{SPECIES} bark"
ROOT = f"{SPECIES} exposed root"
FOLIAGE = f"{SPECIES} foliage"
CONAF_UNITS = ("CONAF-R14:0402011205", "CONAF-R14:0402021205", "CONAF-R14:0402031205")
HEIGHTS_M = (8.2, 14.3, 20.2, 27.5)
CROWN_WIDTHS_M = (3.2, 4.6, 5.5, 7.0)


def _bake_bark(noise, fine, grain, patches):
    plate = np.tanh(0.71 * noise((10, 6)) + 0.32 * patches)
    seams = noise((19, 4)) + 0.33 * noise((6, 2.8)) + 0.29 * plate
    breaks = np.clip(0.53 + 0.52 * noise((24, 10)), 0, 1)
    fissures = np.exp(-((seams / 0.18) ** 2)) * breaks
    shoulders = np.tanh(3.2 * seams) * (0.29 + 0.71 * breaks)
    lenticels = np.clip(
        0.77 * noise((1.1, 5.8)) + 0.38 * noise((2.4, 16)) - 1.23,
        0,
        1,
    ) * (1 - fissures)
    patina = np.tanh(0.68 * noise((32, 13)) + 0.26 * patches)
    tint = (
        0.92 + 0.18 * plate + 0.23 * patina + 0.09 * shoulders
        - 0.46 * fissures + 0.58 * lenticels
    )
    roughness = 0.88 + 0.047 * fissures + 0.034 * patina - 0.035 * lenticels
    height = (
        0.0031 * plate + 0.00165 * shoulders - 0.0063 * fissures
        + 0.00062 * grain + 0.00029 * lenticels
    )
    macro = 0.48 + 0.23 * patina
    return tint, roughness, height, macro


MATERIALS = {
    BARK: PlantMaterial(
        (0.151, 0.139, 0.129), 0.89,
        detail=BARK,
        detail_scale=(1.58, 7.8, 0.022),
        bake_detail=_bake_bark,
    ),
    ROOT: PlantMaterial(
        (0.15, 0.104, 0.071), 0.94,
        detail=BARK,
        relief=0.62,
    ),
    FOLIAGE: PlantMaterial(
        (0.052, 0.143, 0.04), 0.66,
        transmission=0.23,
        backface=(0.134, 0.225, 0.095),
    ),
}


def has_stand_window(cover, centre, reach):
    lon, lat = cover.coordinates(np.array([centre - reach, centre + reach]))
    return cover.atlas.contains_observations(
        (lon[0], lat[0], lon[1], lat[1]), CONAF_UNITS
    )


def native_stand(cover, xy):
    longitude, latitude = cover.coordinates(xy)
    indices, _ = cover.atlas.observed_cells(latitude, longitude)
    present = cover.atlas.observation_mask(indices, CONAF_UNITS)
    native = cover.atlas.native_mask(latitude, longitude, TAXON_ID)
    return present & native


def stand_evidence(cover, xy, rank):
    """Place a dominant cohort in inventory types supported by the native range."""
    # The stand class names a dominant species. The source gives no stem shares.
    return native_stand(cover, xy) & (np.mod(17 * rank, 1) < 0.72)


def cohort(family, canopy):
    return np.where(canopy, 1 + np.searchsorted((0.49, 0.88), family), 0)


def site_scale(scale):
    """Keep within-cohort variation smaller than the difference between ages."""
    return 0.92 + 0.24 * (scale - 1)


@cache
def plan(form):
    """An irregular, ascending scaffold with small leathery serrate blades."""
    stem = AxisLevel(
        branches=1,
        length=HEIGHTS_M[form],
        base_radius=(0.087, 0.151, 0.238, 0.337)[form],
        tip_radius=(0.011, 0.017, 0.023, 0.029)[form],
        bend=(0.23, 0.16, 0.12, 0.095)[form],
        bend_variation=0.05,
    )
    limbs = AxisLevel(
        branches=(8, 10, 12, 13)[form],
        length=(2.16, 3.08, 4.25, 5.70)[form],
        base_radius=(0.056, 0.089, 0.125, 0.161)[form],
        tip_radius=0.004,
        radius_parent_ratio=0.70,
        first=(0.26, 0.31, 0.39, 0.44)[form],
        last=0.97,
        angle=1.15,
        angle_tip=0.79,
        angle_variation=0.37,
        azimuth_variation=1.07,
        attachment_jitter=0.48,
        bend=0.26,
        bend_variation=0.33,
        upward_bias=0.20,
        length_shape="rounded",
        tip_scale=0.47,
    )
    twigs = AxisLevel(
        branches=(10, 12, 13, 15)[form],
        length=(0.89, 1.13, 1.40, 1.62)[form],
        base_radius=0.018,
        tip_radius=0.0016,
        radius_parent_ratio=0.46,
        first=0.23,
        last=0.98,
        angle=1.02,
        angle_tip=0.75,
        angle_variation=0.34,
        azimuth_variation=0.96,
        attachment_jitter=0.43,
        bend=0.26,
        bend_variation=0.25,
        upward_bias=0.19,
        tip_scale=0.44,
    )
    sprays = AxisLevel(
        branches=11,
        length=0.49 if form < 2 else 0.59,
        base_radius=0.0018,
        tip_radius=0.00035,
        radius_parent_ratio=0.60,
        first=0.21,
        last=0.98,
        angle=0.98,
        angle_tip=0.69,
        angle_variation=0.32,
        azimuth_variation=0.76,
        attachment_jitter=0.41,
        bend=0.19,
        bend_variation=0.17,
        upward_bias=0.23,
        leaf_first=0.22,
        leaf_internode=0.012,
        leaf_sky_alignment=0.57,
        arrangement="distichous",
    )
    blades = tuple(
        Blade(
            length=length,
            width=width,
            widest=0.39,
            lobes=9,
            lobe_depth=0.085,
            base_fill=0.06,
            bend=-0.17,
            fold=0.18,
            twist=0.12,
            petiole=0.004,
        )
        for length, width in ((0.025, 0.016), (0.032, 0.020), (0.039, 0.023))
    )
    return PlantPlan(60421 + form * 47, (stem, limbs, twigs, sprays), blades)
