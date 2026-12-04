"""Calendar fallback for ordinary cool-season deciduous woodland."""

from calendar import isleap

from outshine.water.shore_grade import smoothstep

DECIDUOUS_WOODLAND_FORMS = frozenset(("oak", "beech", "chestnut"))
SEASONAL_WOODLAND_BIOMES = frozenset((4, 5, 6, 8))
LEAF_AREA_STEPS = 16


def deciduous_leaf_fraction(latitude, time, biome, *, elevation_m=0.0):
    """Estimate projected leaf area relative to the mature summer canopy."""
    # The ordinary oak and beech fallback is evidence for deciduous broadleaf
    # structure in cool northern woodland. Southern temperate broadleaf cover
    # also includes evergreen communities and needs a regional trait prior.
    if latitude < 32 or (biome is not None and biome not in SEASONAL_WOODLAND_BIOMES):
        return 1.0
    day = (time.timetuple().tm_yday - 1) * 365 / (365 + isleap(time.year))
    poleward = min(latitude, 70) - 40
    upland_km = min(max(elevation_m, 0.0), 2400.0) / 1000
    unfolding = 103 + 1.55 * poleward + 23 * upland_km
    senescence = 285 - 0.95 * poleward - 10 * upland_km
    spring = smoothstep(min(max((day - unfolding) / 27, 0.0), 1.0))
    autumn = smoothstep(min(max((senescence + 33 - day) / 33, 0.0), 1.0))
    # All distances and renderers share the same bounded template stages.
    return round(LEAF_AREA_STEPS * spring * autumn) / LEAF_AREA_STEPS
