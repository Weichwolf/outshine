"""Roof finishes used for shading, shelter and overhead clearance."""

ROOF_SURFACES = {
    "roof": ((0.125, 0.129, 0.13), 0.86),
    "roof ballast": ((0.315, 0.295, 0.26), 0.87),
    "roof membrane": ((0.47, 0.49, 0.48), 0.68),
    "roof terrace": ((0.295, 0.28, 0.25), 0.80),
    "roof coping": ((0.21, 0.18, 0.14), 0.65),
    "fired clay": ((0.228, 0.082, 0.047), 0.77),
    "light clay": ((0.267, 0.105, 0.060), 0.79),
    "dark clay": ((0.175, 0.058, 0.032), 0.81),
    "roof glass": ((0.036, 0.042, 0.043), 0.12),
    "roof slate": ((0.066, 0.071, 0.083), 0.69),
    "roof sheet": ((0.221, 0.246, 0.253), 0.44),
    "roof copper": ((0.103, 0.190, 0.148), 0.60),
    "roof tile": ((0.235, 0.089, 0.052), 0.82),
}


# The continuous deck already covers decorative courses and ridge caps.
ROOF_COVER = ROOF_SURFACES.keys() - {"fired clay", "light clay", "dark clay"}
