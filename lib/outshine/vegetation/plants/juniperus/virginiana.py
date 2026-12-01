"""Compact evergreen crowns of Juniperus virginiana."""

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import (
    AxisLevel,
    Needle,
    NeedledPlant,
    NeedlePattern,
    PlantPlan,
)
from outshine.vegetation.montane_trees import needle_sprays

REDCEDAR = "eastern redcedar"
REDCEDAR_HEIGHTS = (3.3, 5.4)
REDCEDAR_SPRAY_WIDTH_M = 0.148
REDCEDAR_TAXON = "outshine:taxon:wcvp:377287"

MATERIALS = {
    f"{REDCEDAR} bark": PlantMaterial(
        (0.132, 0.085, 0.064), 0.91,
        detail="redwood bark",
        relief=0.32,
    ),
    f"{REDCEDAR} foliage": PlantMaterial((0.063, 0.117, 0.032), 0.64, transmission=0.15),
    f"{REDCEDAR} crown": PlantMaterial((0.055, 0.088, 0.027), 0.84, detail="crown sprays"),
}


def redcedar_plan(form):
    stem = AxisLevel(
        1,
        REDCEDAR_HEIGHTS[form],
        (0.061, 0.106)[form],
        0.0052,
        bend=0.035,
        bend_variation=0.036,
    )
    branches = AxisLevel(
        (40, 52)[form],
        (1.04, 2.02)[form],
        (0.018, 0.033)[form],
        0.003,
        first=(0.085, 0.145)[form],
        last=0.98,
        length_shape="rounded" if form else "taper",
        tip_scale=(0.085, 0.31)[form],
        radius_parent_ratio=0.41,
        attachment_jitter=0.46,
        azimuth_variation=0.72,
        angle=(1.24, 1.47)[form],
        angle_tip=0.64,
        angle_variation=0.24,
        bend=-0.17,
        bend_variation=0.26,
    )
    branchlets = AxisLevel(
        (11, 13)[form],
        (0.36, 0.51)[form],
        0.004,
        0.00074,
        first=0.17,
        last=0.99,
        tip_scale=0.34,
        radius_parent_ratio=0.45,
        attachment_jitter=0.31,
        azimuth_variation=0.67,
        angle=1.07,
        angle_tip=0.63,
        bend=0.17,
        bend_variation=0.19,
    )
    sprays = AxisLevel(
        4,
        (0.143, 0.180)[form],
        0.0012,
        0.00028,
        first=0.21,
        last=0.94,
        tip_scale=0.37,
        radius_parent_ratio=0.41,
        attachment_jitter=0.33,
        azimuth_variation=0.65,
        angle=0.76,
        angle_tip=0.58,
        bend=0.23,
        bend_variation=0.16,
    )
    pattern = NeedlePattern(spacing=0.0064, group_size=4, pitch=0.43)
    wood = PlantPlan(19337 + form * 189, (stem, branches, branchlets, sprays), ())
    scale = Needle(length=0.0018, radius=0.00018, aspect=0.4)
    return NeedledPlant(wood, (None, None, pattern, pattern), (scale,))


def redcedar_sprays(plant, step):
    return needle_sprays(
        plant, step, spray_width=REDCEDAR_SPRAY_WIDTH_M, cross_width=0.64
    )
