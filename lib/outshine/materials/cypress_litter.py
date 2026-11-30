"""Procedural wet humus with shed cypress branchlets."""

import numpy as np

CYPRESS_LITTER = "cypress needle litter"
DAMP_TWIG = "damp twig wood"
WEATHERED_TWIG = "weathered twig wood"
CYPRESS_LITTER_SPAN_M = 1.24
CYPRESS_FLOOR_SURFACES = {
    name: f"{name} with cypress litter"
    for name in ("ground", "forest floor", "grass", "meadow", "scrub", "wetland")
}
CYPRESS_FLOOR_BLENDS = dict.fromkeys(CYPRESS_FLOOR_SURFACES.values(), CYPRESS_LITTER)


def deposit(tint, roughness, height, origin, direction, length, width, pigment, lift):
    """Lay a thin taper on the periodic packed material fields."""
    size = len(tint)
    radius = 0.5 * length + width + 1
    x, y = origin
    columns = np.arange(np.floor(x - radius), np.ceil(x + radius), dtype=int)
    rows = np.arange(np.floor(y - radius), np.ceil(y + radius), dtype=int)
    east = columns[None, :] + 0.5 - x
    north = rows[:, None] + 0.5 - y
    ca, sa = direction
    along = (east * ca + north * sa) / length
    across = east * -sa + north * ca
    taper = np.maximum(0.12, 1.0 - 1.68 * abs(along)) * (1 - 0.31 * along)
    edge = np.minimum(width * 0.5 * taper - abs(across), (0.5 - abs(along)) * length)
    coverage = np.clip(edge + 0.48, 0, 1)
    region = np.ix_(rows % size, columns % size)
    tint[region] += coverage * (pigment - tint[region])
    roughness[region] += coverage * (0.84 - roughness[region])
    height[region] += coverage * (np.maximum(lift, height[region]) - height[region])


def bake_cypress_litter(rng, fine, grain, humidity, drift):
    size = len(fine)
    pitch = CYPRESS_LITTER_SPAN_M / size
    damp = np.clip(0.49 + 0.27 * humidity + 0.09 * grain, 0, 1)
    tint = 0.92 - 0.30 * damp + 0.12 * grain + 0.14 * drift
    roughness = 0.96 - 0.12 * damp + 0.021 * fine
    height = 0.00032 * fine + 0.0013 * drift
    sites = rng.uniform(0, size, (round(CYPRESS_LITTER_SPAN_M**2 * 740), 2))
    x, y = sites.astype(int).T
    active = rng.random(len(sites)) < np.clip(0.59 + 0.28 * drift[y, x], 0.19, 0.95)
    for origin in sites[active]:
        direction = rng.uniform(0, 2 * np.pi)
        axis = np.array([np.cos(direction), np.sin(direction)])
        shoot = rng.uniform(0.021, 0.073) / pitch
        pigment = rng.uniform(0.94, 2.34)
        deposit(
            tint,
            roughness,
            height,
            origin,
            axis,
            shoot,
            0.0013 / pitch,
            pigment,
            0.0014,
        )
        count = rng.integers(3, 8)
        for index, station in enumerate(np.linspace(-0.35, 0.39, count)):
            bearing = direction + (-1) ** index * rng.uniform(0.53, 1.29)
            needle_axis = np.array([np.cos(bearing), np.sin(bearing)])
            length = rng.uniform(0.005, 0.017) / pitch
            centre = origin + (station * shoot) * axis + 0.34 * length * needle_axis
            deposit(
                tint,
                roughness,
                height,
                centre,
                needle_axis,
                length,
                0.0016 / pitch,
                pigment * rng.uniform(0.91, 1.14),
                rng.uniform(0.0011, 0.0024),
            )
    # Weathered fragments of larger leaves from the mixed understory.
    for origin in rng.uniform(0, size, (round(CYPRESS_LITTER_SPAN_M**2 * 110), 2)):
        azimuth = rng.uniform(0, 2 * np.pi)
        length = rng.uniform(0.012, 0.045)
        deposit(
            tint,
            roughness,
            height,
            origin,
            (np.cos(azimuth), np.sin(azimuth)),
            length / pitch,
            length * rng.uniform(0.20, 0.45) / pitch,
            rng.uniform(1.24, 2.56),
            rng.uniform(0.0012, 0.0038),
        )
    macro = np.clip(0.42 + 0.24 * drift - 0.12 * damp, 0, 1)
    return tint, roughness, height, macro
