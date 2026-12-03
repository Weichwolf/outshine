"""Low-forked and spreading forms of Sideroxylon spinosum."""

from functools import cache

from outshine.materials.plant import PlantMaterial
from outshine.vegetation import AxisLevel, Blade, PlantPlan

TAXON_ID = "outshine:taxon:wcvp:192150"
SPECIES = "argan"
FORM_COUNT = 3
# The branching plan samples leaf-bearing shoots. Grouped blades represent
# the area of the leaves between those samples.
LEAF_AREA_RATIO = 29.0
BARK = "argan bark"
LEAVES = "argan leaves"
MATERIALS = {
    BARK: PlantMaterial((0.12, 0.102, 0.081), 0.92, detail="oak bark", smooth=True),
    LEAVES: PlantMaterial(
        (0.090, 0.132, 0.044), 0.75, detail="leaf",
        transmission=0.09, backface=(0.228, 0.257, 0.138),
    ),
}


@cache
def plan(form):
    # Low forks and outward scaffolds support the broad crowns of managed argan.
    stem = AxisLevel(1, (1.85, 2.05, 1.68)[form], 0.25, 0.065, bend=0.24)
    scaffold = AxisLevel(
        (5, 6, 5)[form], (4.45, 4.65, 4.20)[form], 0.19, 0.013,
        first=0.22, last=0.89, attachment_jitter=0.42, azimuth_variation=0.48,
        radius_parent_ratio=0.80, angle=(1.13, 1.24, 1.03)[form], angle_tip=0.99,
        angle_variation=0.30, bend=0.26, bend_variation=0.28,
        upward_bias=0.24, tip_scale=0.79, length_shape="rounded",
    )
    branches = AxisLevel(
        13, 1.99, 0.038, 0.0035, first=0.15, last=0.97, attachment_jitter=0.36,
        radius_parent_ratio=0.65, angle=1.13, angle_tip=0.72, angle_variation=0.53,
        azimuth_variation=0.78, bend=0.33, bend_variation=0.25,
        upward_bias=0.35, tip_scale=0.61, length_shape="rounded",
    )
    twigs = AxisLevel(
        12, 0.78, 0.0072, 0.00073, first=0.24, last=0.99, attachment_jitter=0.44,
        radius_parent_ratio=0.60, angle=0.96, angle_tip=0.64, angle_variation=0.39,
        azimuth_variation=0.70, bend=0.36, upward_bias=0.31,
        tip_scale=0.68, leaf_internode=0.017, leaf_first=0.26, leaf_sky_alignment=0.64,
    )
    shoots = AxisLevel(
        4, 0.41, 0.0018, 0.0003, first=0.39, last=0.96, angle=1.13,
        angle_variation=0.47, bend=0.24, tip_scale=0.65, radius_parent_ratio=0.60,
        leaf_internode=0.016, leaf_sky_alignment=0.64,
    )
    blade = Blade(
        length=(0.023, 0.027, 0.024)[form], width=(0.006, 0.008, 0.0066)[form],
        widest=0.62, lobes=0, fold=0.12, bend=0.14, petiole=0.0023,
    )
    return PlantPlan(75031 + 283 * form, (stem, scaffold, branches, twigs, shoots), (blade,))
