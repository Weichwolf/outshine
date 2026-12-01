"""Tuft dimensions for Bouteloua breviseta."""

from outshine.materials.plant import PlantMaterial

TAXON_ID = "outshine:taxon:wcvp:399410"
TUFT_FORM = (20, (1.3, 1.3, 0.83), 0.2, 0.13)

MATERIALS = {
    "gyp grama blades": PlantMaterial((0.146, 0.208, 0.065), 0.81, transmission=0.27),
    "gyp grama straw": PlantMaterial((0.301, 0.232, 0.11), 0.91, transmission=0.16),
}
