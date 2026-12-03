"""Select physical soil materials from regional evidence and season."""

from collections.abc import Mapping
from dataclasses import dataclass

from outshine.terrain.substrates.soil.mineral import OCHRE_CLAY_LOAM_SURFACE
from outshine.vegetation.open_cover import (
    ACACIA_COMMIPHORA_BUSHLANDS,
    MOJAVE_DESERT,
    SONORAN_DESERT,
    dry_savanna_season,
)
from outshine.vegetation.patagonian_shrub import PATAGONIAN_COMMUNITIES
from outshine.vegetation.sonoran import SONORAN_PATH, SONORAN_SOIL

SAVANNA_SURFACES = {
    "ground": "dry savanna soil",
    "grass": "dry savanna soil",
    "unpaved road": "savanna unpaved road",
}
PATAGONIAN_SURFACES = {
    "ground": "patagonian gravel soil",
    "grass": "patagonian gravel soil",
    "unpaved path": "patagonian footpath",
    "unpaved road": "patagonian unpaved road",
}
MOJAVE_SURFACES = {
    "ground": "mojave gravelly sand",
    "grass": "mojave gravelly sand",
    "unpaved path": "mojave footpath",
    "unpaved road": "mojave unpaved road",
}
SONORAN_SURFACES = {
    "ground": SONORAN_SOIL,
    "grass": SONORAN_SOIL,
    "scrub": SONORAN_SOIL,
    "unpaved path": SONORAN_PATH,
}
ACACIA_ARGANIA_WOODLAND = 796


@dataclass(frozen=True, slots=True)
class SoilPalette:
    surfaces: Mapping[str, str]
    mineral_trails: bool = False


def soil_palette(sample, time):
    if sample is None:
        return SoilPalette({})
    soil = sample.soil
    if soil is None or soil.sand_g_kg is None:
        return SoilPalette({})
    if (
        sample.ecoregion_id == ACACIA_ARGANIA_WOODLAND
        and soil.clay_g_kg is not None
        and soil.coarse_fragments_pct is not None
        and 340 <= soil.sand_g_kg <= 500
        and 230 <= soil.clay_g_kg <= 350
        and soil.coarse_fragments_pct >= 8
    ):
        return SoilPalette({"ground": OCHRE_CLAY_LOAM_SURFACE})
    if (
        sample.ecoregion_id == ACACIA_COMMIPHORA_BUSHLANDS
        and dry_savanna_season(time)
        and soil.clay_g_kg is not None
        and 450 <= soil.sand_g_kg <= 650
        and 200 <= soil.clay_g_kg <= 380
    ):
        return SoilPalette(SAVANNA_SURFACES)
    if (
        sample.potential_community in PATAGONIAN_COMMUNITIES
        and soil.coarse_fragments_pct is not None
        and 450 <= soil.sand_g_kg <= 750
        and soil.coarse_fragments_pct >= 5
    ):
        return SoilPalette(PATAGONIAN_SURFACES)
    if (
        sample.ecoregion_id == MOJAVE_DESERT
        and soil.sand_g_kg >= 490
        and soil.coarse_fragments_pct is not None
        and soil.coarse_fragments_pct >= 5
    ):
        return SoilPalette(MOJAVE_SURFACES, mineral_trails=True)
    if (
        sample.ecoregion_id == SONORAN_DESERT
        and 400 <= soil.sand_g_kg <= 800
        and soil.coarse_fragments_pct is not None
        and soil.coarse_fragments_pct >= 5
    ):
        return SoilPalette(SONORAN_SURFACES, mineral_trails=True)
    return SoilPalette({})
