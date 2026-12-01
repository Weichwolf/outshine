"""Low multi-stem form of Yucca schidigera."""

import numpy as np

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.woody_axis import woody_axis

from ._rosettes import GOLDEN_ANGLE, rosette, unit

MOJAVE_YUCCA_TAXON = "outshine:taxon:wcvp:309930"


MOJAVE_YUCCA_PROFILE = "mojave-yucca-1"


YUCCA_BARK = "mojave yucca bark"

MATERIALS = {
    YUCCA_BARK: PlantMaterial((0.133, 0.109, 0.077), 0.91, detail="umbrella thorn bark"),
    "mojave yucca leaves": PlantMaterial((0.121, 0.156, 0.048), 0.75, transmission=0.16),
}


def mojave_yucca(meshes, rng, variant, detailed):
    rotation = rng.uniform(0, 2 * np.pi)
    for stem in range((1, 2, 3, 2)[variant]):
        heading = rotation + stem * GOLDEN_ANGLE
        radial = np.array([np.cos(heading), np.sin(heading), 0])
        length = rng.uniform(0.28, 0.94) * (1.0 if stem == 0 else 0.67)
        reach = rng.uniform(0.24, 0.49) * (0.49 if stem == 0 else 1.0)
        start = 0.084 * radial - [0, 0, 0.31]
        end = reach * radial + [0, 0, length]
        controls = (start, 0.23 * reach * radial, end - [0, 0, 0.23], end)
        base = rng.uniform(0.073, 0.118)
        stalk = woody_axis(
            meshes,
            controls,
            base,
            base * 0.68,
            rng,
            stations=10,
            sides=8,
            trunk=True,
            wander=0.028,
            material=YUCCA_BARK,
        )
        rosette(meshes, end, unit(stalk.derivative()(1)), rng, False, detailed)
