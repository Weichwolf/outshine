"""World-anchored height variation below the source terrain resolution."""

import numpy as np

from outshine.geometry.geodesy import ecef
from outshine.vegetation.plant_sites import earth_pattern, patch_density
from outshine.water.shore_grade import smoothstep

BROAD_M = 0.065
FINE_M = 0.018
MAX_MICRORELIEF_M = BROAD_M + FINE_M
FRACTURED_SURFACE_RISE_M = 0.12
BEDROCK_SURFACE_RISE_M = 0.28


def terrain_microrelief(source, xy):
    broad = 2 * patch_density(source, xy, 0x9F50, scale=1.3) - 1
    fine = 2 * patch_density(source, xy, 0x54B7, scale=0.48) - 1
    return BROAD_M * broad + FINE_M * fine


def fractured_terrain_relief(source, xy):
    """Shallow irregular shelves and recesses in a confirmed rough patch."""
    lobe = 0.67 * patch_density(source, xy, 0x8F6E, scale=0.55)
    lobe += 0.33 * patch_density(source, xy, 0x9BD1, scale=1.17)
    lip = smoothstep(np.clip((lobe - 0.32) / 0.32, 0, 1))
    joints = 1 - smoothstep(np.clip(np.abs(lobe - 0.41) / 0.12, 0, 1))
    pockets = patch_density(source, xy, 0x748D, scale=0.38)
    return FRACTURED_SURFACE_RISE_M * (2 * lip - 1) - 0.15 * joints * pockets


def exposed_bedrock_relief(source, xy):
    """Weathered benches and recesses resolved on a coarse exposed rock face."""
    lon, lat = (xy / source.metres + [source.lon, source.lat]).T
    earth = ecef(lat, (lon + 180) % 360 - 180, 0)
    face = 0.75 * earth_pattern(earth, 0xDAB5, 6.3) + 0.25 * earth_pattern(earth, 0x6A5B, 2.8)
    bench = smoothstep(np.clip((face - 0.28) / 0.46, 0, 1))
    recess = 1 - smoothstep(np.clip(abs(face - 0.38) / 0.12, 0, 1))
    persistence = earth_pattern(earth, 0xB532, 15.0)
    return BEDROCK_SURFACE_RISE_M * (2 * bench - 1) - 0.14 * recess * persistence
