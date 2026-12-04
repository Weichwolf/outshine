"""Small world-anchored height variation for unresolved natural ground."""

from outshine.vegetation.plant_sites import patch_density

BROAD_M = 0.065
FINE_M = 0.018
MAX_MICRORELIEF_M = BROAD_M + FINE_M


def terrain_microrelief(source, xy):
    broad = 2 * patch_density(source, xy, 0x9F50, scale=1.3) - 1
    fine = 2 * patch_density(source, xy, 0x54B7, scale=0.48) - 1
    return BROAD_M * broad + FINE_M * fine
