"""Submerged Potamogeton illinoensis shoots with thin lanceolate leaves."""

from outshine.materials.plant import PlantMaterial
from outshine.vegetation.blade_surface import Blade
from outshine.vegetation.shoot_plan import Shoot

TAXON_ID = "outshine:taxon:wcvp:308594"
LEAF = "Illinois pondweed leaf"
STEM = "Illinois pondweed stem"
MATERIALS = {
    LEAF: PlantMaterial((0.128, 0.207, 0.038), 0.58, transmission=0.46, smooth=True),
    STEM: PlantMaterial((0.086, 0.128, 0.029), 0.69, transmission=0.23, smooth=True),
}


def shoot(rng, variant):
    blade = Blade(
        length=rng.uniform(0.115, 0.17),
        width=rng.uniform(0.027, 0.039),
        widest=0.49,
        lobes=0,
        base_fill=0.08,
        bend=rng.uniform(-0.42, -0.14),
        fold=0.09,
        twist=rng.uniform(-0.32, 0.32),
        petiole=rng.uniform(0.004, 0.012),
    )
    return Shoot(
        seed=variant,
        length=rng.uniform(0.39, 0.75),
        bend=rng.uniform(0.50, 1.13),
        internode=rng.uniform(0.043, 0.069),
        first=0.22,
        last=0.97,
        leaf_angle=rng.uniform(0.84, 1.14),
        blade=blade,
    )
