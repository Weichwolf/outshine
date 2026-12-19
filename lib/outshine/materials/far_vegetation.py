"""Scene-linear material mixtures for unresolved natural vegetation."""

from functools import cache
from typing import NamedTuple

import numpy as np

from outshine.materials.canopy_material import toksvig_alpha_squared
from outshine.materials.ground_detail import ground_detail, surface_detail_tint
from outshine.materials.leaf_litter import LEAF_LITTER_DETAIL
from outshine.materials.palette import SURFACES
from outshine.vegetation.bryophytes import MOSS_MAT
from outshine.vegetation.canopy_light import grass_light_response
from outshine.vegetation.grass_season import STRAW_BLADES
from outshine.vegetation.plants.abies import kawakamii
from outshine.vegetation.plants.picea import abies, mariana
from outshine.vegetation.plants.pinus import banksiana, sylvestris

CROWN_BY_WOOD_SPECIES = {
    abies.SPECIES: abies.CROWN,
    sylvestris.SPECIES: sylvestris.CROWN,
    kawakamii.SPECIES: kawakamii.CROWN,
    banksiana.SPECIES: banksiana.CROWN,
    mariana.SPECIES: mariana.CROWN,
}
SPARSE_VEGETATION = "sparse vegetation"
SPARSE_COVER_LIMIT = 0.10  # ESA WorldCover 2021 class 60.

# Conditional cover, from the topmost visible layer to the substrate.
# Rows describe canopy, shrubs, herbs and grasses, and thin cover.
FAR_LAYER_COVER = {
    "wood": (0.71, 0.35, 0.86, 0.42),
    "scrub": (0.0, 0.58, 0.55, 0.23),
    "grass": (0.0, 0.0, 0.86, 0.20),
    "meadow": (0.0, 0.04, 0.94, 0.22),
    "wetland": (0.0, 0.14, 0.89, 0.52),
    "mangrove": (0.67, 0.27, 0.38, 0.26),
    "moss and lichen": (0.0, 0.0, 0.10, 0.78),
    SPARSE_VEGETATION: (0.0, 0.018, 0.058, 0.036),
}
BARE_BRANCH_AREA_RATIO = 0.12


class WoodlandOptics(NamedTuple):
    closure: float
    crown: np.ndarray
    ground: np.ndarray
    area_ratio: float

    def effective_closure(self, closure):
        return unresolved_canopy_cover(closure, self.area_ratio)


def visible_fractions(overlap):
    overlap = np.asarray(overlap)
    remaining = np.cumprod(np.r_[1.0, 1.0 - overlap])
    return np.r_[remaining[:-1] * overlap, remaining[-1]]


def vegetation_fractions(name, prior, *, wood_species=None):
    overlap = np.array(FAR_LAYER_COVER[name])
    if name == "wood" and wood_species == abies.SPECIES:
        # Closed spruce stand prior inside the mapped footprint.
        overlap[0] = 0.82
    overlap[2] *= prior.grass if name not in ("wetland", "mangrove") else 0.92
    if name == "wood":
        # Only stand closure survives at this scale. Use its gap fraction as
        # the first estimate of sky openness beneath the unresolved crowns.
        _, turf_light = grass_light_response(1 - overlap[0])
        overlap[2] *= turf_light
    overlap[3] *= 0.50 + prior.moss
    weight = visible_fractions(overlap)
    if name == SPARSE_VEGETATION:
        cover = weight[:-1].sum()
        if cover > SPARSE_COVER_LIMIT:
            weight[:-1] *= SPARSE_COVER_LIMIT / cover
            weight[-1] = 1 - SPARSE_COVER_LIMIT
    return weight


def needle_fraction(latitude, wood_species):
    if wood_species is None:
        return np.clip((abs(latitude) - 31) / 27, 0.1, 0.94)
    return float(wood_species == "evergreen conifer" or wood_species in CROWN_BY_WOOD_SPECIES)


def vegetation_layers(name, substrate, straw, latitude, wood_species):
    green, green_r = SURFACES["grass blades"]
    dry, dry_r = SURFACES[STRAW_BLADES]
    green = np.asarray(green)
    # Mix standing litter and herbaceous leaves while retaining the plant colours.
    forb, forb_r = SURFACES["shrub leaves"]
    grass = (0.82 * green + 0.18 * np.asarray(forb)) * (1 - straw) + straw * np.asarray(dry)
    grass_r = (0.82 * green_r**4 + 0.18 * forb_r**4) * (1 - straw) + straw * dry_r**4
    broadleaf, broadleaf_r = SURFACES["foliage"]
    conifer, conifer_r = SURFACES[abies.CROWN]
    needle = needle_fraction(latitude, wood_species) if name == "wood" or wood_species is not None else 0.0
    if wood_species is not None:
        crown_material = abies.CROWN if wood_species == "evergreen conifer" else CROWN_BY_WOOD_SPECIES.get(wood_species)
        if crown_material is not None:
            conifer, conifer_r = SURFACES[crown_material]
    crown = 0.56 * np.asarray(broadleaf) * (1 - needle) + needle * np.asarray(conifer)
    crown_r = (1 - needle) * broadleaf_r**4 + needle * conifer_r**4
    moss, moss_r = SURFACES[MOSS_MAT]
    colours = [crown, 0.70 * np.asarray(forb), grass, moss]
    roughness = [crown_r, forb_r**4, grass_r, moss_r**4]
    if substrate is not None:
        colours.append(substrate[0])
        roughness.append(substrate[1]**4)
    return np.column_stack((colours, roughness))


def filtered_vegetation_surface(name, substrate, prior, straw, latitude, *, wood_species=None):
    """Area-weight optics with the given substrate, or foliage alone if omitted."""
    weight = vegetation_fractions(name, prior, wood_species=wood_species)
    if substrate is None:
        weight = weight[:-1] / weight[:-1].sum()
    optical = weight @ vegetation_layers(name, substrate, straw, latitude, wood_species)
    return optical[:3], optical[3]**0.25


def woodland_optics(prior, straw, latitude, species, *, deciduous_leaf_area=1.0, crown_normal_lengths=None):
    weights = vegetation_fractions("wood", prior, wood_species=species)
    layers = vegetation_layers("wood", SURFACES["forest floor"], straw, latitude, species)
    ground = (weights[1:] @ layers[1:]) / (1 - weights[0])
    crown, area = layers[0], 1.0
    if deciduous_leaf_area != 1.0 and species in (None, "broadleaf", "oak", "beech"):
        needle = needle_fraction(latitude, species)
        wood = (1 - needle) * (1 - deciduous_leaf_area) * BARE_BRANCH_AREA_RATIO
        leaf = (1 - needle) * deciduous_leaf_area
        evergreen_rgb, evergreen_r = SURFACES[abies.CROWN]
        leaf_rgb, leaf_r = SURFACES["foliage"]
        bark_rgb, bark_r = SURFACES[f"{species} bark" if species in ("oak", "beech") else "shrub wood"]
        evergreen = np.array((*evergreen_rgb, evergreen_r**4))
        broadleaf = np.array((*np.multiply(leaf_rgb, 0.56), leaf_r**4))
        bark = np.array((*bark_rgb, bark_r**4))
        area = needle + leaf + wood
        crown = (needle * evergreen + leaf * broadleaf + wood * bark) / area
    if crown_normal_lengths is not None:
        needle = needle_fraction(latitude, species)
        broadleaf_length, needle_length = crown_normal_lengths
        mean_length = (1 - needle) * broadleaf_length + needle * needle_length
        crown[3] = toksvig_alpha_squared(crown[3], mean_length)
    return WoodlandOptics(weights[0], crown, ground, area)


@cache
def filtered_litter_optics():
    """Average the detailed litter tile's linear reflectance and squared alpha."""
    tile = ground_detail(LEAF_LITTER_DETAIL)
    colour = np.asarray(SURFACES["forest floor"][0])
    tint = np.asarray(surface_detail_tint(LEAF_LITTER_DETAIL, "forest floor"))
    pigment = tile[..., 0, None] * (1 + (tint - 1) * tile[..., 3, None])
    # The renderers sample fine pigment and broad mottling at different scales.
    broad_gain = 1.68 + 0.64 * tile[..., 3].mean()
    return np.r_[colour * pigment.mean(axis=(0, 1)) * broad_gain, (tile[..., 1]**4).mean()]


def woodland_floor_optics(sward, establishment, soil, moss_suitability, *, sampled_litter=False):
    channels = woodland_floor_channels(sward, establishment, soil, moss_suitability, sampled_litter=sampled_litter)
    return np.column_stack(tuple(channels))


def woodland_floor_channels(sward, establishment, soil, moss_suitability, *, sampled_litter=False):
    """Layer filtered shrubs, grass and herbs, moss and the graded substrate."""
    soil = np.asarray(soil)
    _, shrub_prior, _, moss_prior = FAR_LAYER_COVER["wood"]
    moss_rgb, moss_r = SURFACES[MOSS_MAT]
    moss = np.array((*moss_rgb, moss_r**4))
    moss_cover = establishment * moss_prior * (0.5 + moss_suitability)
    leaves, shrub_r = SURFACES["shrub leaves"]
    shrub = np.array((*np.multiply(leaves, 0.70), shrub_r**4))
    shrub_cover = establishment * shrub_prior
    litter_rgb, litter_r = SURFACES["forest floor"]
    litter = np.array((*litter_rgb, litter_r**4))
    gap = 1 - sward[:, 3]
    # The optional substrate channels are premultiplied by the sward gap.
    # Resolve one channel at a time so the caller can reduce it immediately.
    visible = gap > 1e-6 if sward.shape[1] == 8 else None
    full = visible is not None and sward.dtype == soil.dtype and visible.all()
    for i in range(4):
        if full:
            base = sward[:, 4 + i] / gap
        else:
            base = np.broadcast_to(soil[..., i], gap.shape).copy()
            if visible is not None:
                np.divide(sward[:, 4 + i], gap, out=base, where=visible)
        if i == 3:
            base **= 4
        if not sampled_litter:
            base = base + establishment * (litter[i] - base)
        base += moss_cover * (moss[i] - base)
        floor = base * gap
        floor += sward[:, i] if i < 3 else sward[:, 3] * SURFACES["grass blades"][1]**4
        yield floor + shrub_cover * (shrub[i] - floor)


def unresolved_canopy_cover(closure, unresolved):
    """Canopy area conditional on the sight line missing the retained crowns."""
    return 1 - np.power(1 - closure, unresolved)
