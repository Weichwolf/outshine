"""Scene-linear material mixtures for unresolved natural vegetation."""

import numpy as np

from outshine.materials.palette import SURFACES
from outshine.vegetation.bryophytes import MOSS_MAT
from outshine.vegetation.grass_season import STRAW_BLADES
from outshine.vegetation.plants.picea import abies
from outshine.vegetation.plants.pinus import sylvestris

FOLIAGE_BY_WOOD_SPECIES = {
    abies.SPECIES: abies.FOLIAGE,
    sylvestris.SPECIES: f"{sylvestris.SPECIES} foliage",
}

# Conditional cover, from the topmost visible layer to the substrate.
# Rows describe canopy, shrubs, herbs and grasses, and thin cover.
FAR_LAYER_COVER = {
    "wood": (0.71, 0.35, 0.46, 0.42),
    "scrub": (0.0, 0.58, 0.55, 0.23),
    "grass": (0.0, 0.0, 0.86, 0.20),
    "meadow": (0.0, 0.04, 0.94, 0.22),
    "wetland": (0.0, 0.14, 0.89, 0.52),
    "mangrove": (0.67, 0.27, 0.38, 0.26),
    "moss and lichen": (0.0, 0.0, 0.10, 0.78),
    "sparse vegetation": (0.0, 0.09, 0.28, 0.14),
}


def visible_fractions(overlap):
    overlap = np.asarray(overlap)
    remaining = np.cumprod(np.r_[1.0, 1.0 - overlap])
    return np.r_[remaining[:-1] * overlap, remaining[-1]]


def filtered_vegetation_surface(name, substrate, prior, straw, latitude, *, wood_species=None):
    """Area-weight optical inputs after resolving overlap from crowns to ground."""
    overlap = np.array(FAR_LAYER_COVER[name])
    overlap[2] *= prior.grass if name not in ("wetland", "mangrove") else 0.92
    overlap[3] *= 0.50 + prior.moss
    weight = visible_fractions(overlap)
    green, green_r = SURFACES["grass blades"]
    dry, dry_r = SURFACES[STRAW_BLADES]
    green = np.asarray(green)
    # Mix standing litter and herbaceous leaves while retaining the plant colours.
    forb, forb_r = SURFACES["shrub leaves"]
    grass = (0.82 * green + 0.18 * np.asarray(forb)) * (1 - straw) + straw * np.asarray(dry)
    grass_r = (0.82 * green_r**4 + 0.18 * forb_r**4) * (1 - straw) + straw * dry_r**4
    broadleaf, broadleaf_r = SURFACES["foliage"]
    conifer, conifer_r = SURFACES[abies.FOLIAGE]
    needle = np.clip((abs(latitude) - 31) / 27, 0.1, 0.94) if name == "wood" else 0.0
    if wood_species is not None:
        foliage = FOLIAGE_BY_WOOD_SPECIES.get(wood_species)
        needle = float(foliage is not None)
        if foliage is not None:
            conifer, conifer_r = SURFACES[foliage]
    crown = 0.56 * np.asarray(broadleaf) * (1 - needle) + 0.72 * needle * np.asarray(conifer)
    crown_r = (1 - needle) * broadleaf_r**4 + needle * conifer_r**4
    moss, moss_r = SURFACES[MOSS_MAT]
    colours = [crown, 0.70 * np.asarray(forb), grass, moss, substrate[0]]
    roughness = [crown_r, forb_r**4, grass_r, moss_r**4, substrate[1]**4]
    return weight @ colours, (weight @ roughness)**0.25
