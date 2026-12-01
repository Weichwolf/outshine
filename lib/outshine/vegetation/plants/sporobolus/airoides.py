"""Tuft dimensions for Sporobolus airoides."""

from outshine.materials.plant import PlantMaterial

TAXON_ID = "outshine:taxon:wcvp:444008"
TUFT_FORM = (33, (1.65, 1.65, 1.66), 0.34, 0.26)

MATERIALS = {
    "alkali sacaton blades": PlantMaterial((0.159, 0.219, 0.079), 0.83, transmission=0.29),
    "alkali sacaton straw": PlantMaterial((0.344, 0.28, 0.149), 0.9, transmission=0.19),
}
