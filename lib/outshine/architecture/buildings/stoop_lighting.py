"""Integrate a light into the lower handrail post at a public entrance."""

from dataclasses import dataclass

import numpy as np

from outshine.materials.palette import EXTERIOR_ENTRANCE_LIGHT_LENS

STOOP_LIGHT_INTENSITY_CD = 27.0
STOOP_LIGHT_BEAM_DEG = 125.0
STOOP_LIGHT_REACH_M = 3.2
STOOP_LIGHT_HEIGHT_M = 0.48


@dataclass(frozen=True, slots=True)
class StoopLuminaire:
    position: tuple[float, float, float]
    target: tuple[float, float, float]


def draw_stoop_luminaire(meshes, lower_post, transverse, outward, target):
    mounting = lower_post + [0, 0, STOOP_LIGHT_HEIGHT_M]
    lens = mounting - transverse * 0.0185
    across = np.r_[outward, 0.0] * 0.013
    vertical = np.array([0.0, 0.0, 0.024])
    pane = np.array(
        [
            lens - across - vertical,
            lens + across - vertical,
            lens + across + vertical,
            lens - across + vertical,
        ]
    )
    meshes.add(EXTERIOR_ENTRANCE_LIGHT_LENS, pane, [(0, 1, 2), (0, 2, 3)])
    return StoopLuminaire(tuple(mounting - transverse * 0.03), tuple(target))
