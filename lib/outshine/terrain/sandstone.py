"""Estimate exposed quartz sandstone on the fitted terrain."""

import numpy as np

from outshine.materials.aeolian_sand import WADI_REGOLITH

SANDSTONE_UNIT = "GA-1M:Lshe"
WADI_SANDSTONE_UNIT = "JO-WR:EXPOSED_SANDSTONE"
KORBOUS_SANDSTONE_UNIT = "TN-KB:OLIGOCENE_SANDSTONE_PRIOR"
SANDSTONE_DETAIL = "bedded quartz sandstone"
WADI_SANDSTONE_DETAIL = "wadi ferruginous sandstone"
SANDSTONE_BLOCK = "sandstone block"
WADI_SANDSTONE_BLOCK = "wadi sandstone block"
KORBOUS_SANDSTONE_BLOCK = "korbous sandstone block"
FRACTURED_SANDSTONE_DETAIL = "fractured sandstone"
WADI_FRACTURE_DETAIL = "iron-stained sandstone fractures"
KORBOUS_FRACTURE_DETAIL = "weathered Korbous sandstone"
BEDDED_SANDSTONE_DETAILS = (
    SANDSTONE_DETAIL,
    WADI_SANDSTONE_DETAIL,
    FRACTURED_SANDSTONE_DETAIL,
)
SANDSTONE_SURFACES = {
    name: f"{name} with sandstone"
    for name in (
        "ground",
        "regional soil",
        "forest floor",
        "grass",
        "regional wood",
        "scrub",
        "bare rock",
        "scree",
    )
}
WADI_SANDSTONE_SURFACES = {
    name: f"{name} with wadi sandstone"
    for name in ("ground", "regional soil", "sand", "bare rock", "scree", WADI_REGOLITH)
}
SANDSTONE_BLENDS = dict.fromkeys(SANDSTONE_SURFACES.values(), SANDSTONE_DETAIL) | (
    dict.fromkeys(WADI_SANDSTONE_SURFACES.values(), WADI_SANDSTONE_DETAIL)
)
SANDSTONE_SOURCES = {
    SANDSTONE_UNIT: "kakadu_geology",
    WADI_SANDSTONE_UNIT: "wadi_surface_interpretation",
    KORBOUS_SANDSTONE_UNIT: "korbous_sandstone_prior",
}
SLOPE_PROBE_M = 4.0
GEOLOGY_PROBE_M = 12.0
EXPOSURE_REACH_M = 2500.0
BEDDING_ANGULAR = 2 * np.pi / np.array((17.73, 31.79))
BEDDING_AMPLITUDE_M = np.array((0.98, 1.17))


def bedding_phase(datum):
    return np.remainder(datum * BEDDING_ANGULAR, 2 * np.pi)


def mapped_sandstone(atlas, source, unit=SANDSTONE_UNIT):
    if atlas is None or unit not in atlas.geology_indices:
        return False
    record = atlas.manifest["sources"].get(SANDSTONE_SOURCES[unit])
    if record is None:
        return False
    bounds = record["bounds_wgs84"]
    origin = np.array((source.lon, source.lat))
    border = EXPOSURE_REACH_M / source.metres
    return np.all(origin + border >= bounds[:2]) and np.all(
        origin - border <= bounds[2:]
    )


def sandstone_weights(atlas, source, dem, vertices, unit=SANDSTONE_UNIT):
    coordinates = np.asarray(vertices)[:, :2] / source.metres + [source.lon, source.lat]
    lon, lat = coordinates.T
    cover, _ = atlas.land_cells(lat, lon)
    # Leave water, wetlands, settlements and snow to their mapped surface materials.
    support = np.isin(cover, (10, 20, 30, 60))
    weight = np.zeros(len(vertices), dtype="f4")
    if not support.any():
        return weight
    offsets = np.array(((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)))
    lon, lat = (
        coordinates[support, None, :] + offsets * (GEOLOGY_PROBE_M / source.metres)
    ).transpose(2, 0, 1)
    footprint = atlas.geology_cells(lat, lon) == atlas.geology_indices[unit]
    confidence = (footprint[:, 0] * 2 + footprint[:, 1:].sum(axis=1)) / 6
    exposed = np.flatnonzero(support)[confidence > 0]
    if not len(exposed):
        return weight
    lon, lat = (
        coordinates[exposed, None, :] + offsets[1:] * (SLOPE_PROBE_M / source.metres)
    ).transpose(2, 0, 1)
    heights, _ = dem.sample_with_zoom(lat, lon, allow_missing=True)
    grade = np.hypot(heights[:, 1] - heights[:, 0], heights[:, 3] - heights[:, 2])
    grade = np.nan_to_num(grade) / (2 * SLOPE_PROBE_M)
    steep = np.clip((grade - 0.18) / 0.46, 0, 1)
    bare = np.where(cover[exposed] == 60, 0.88, 0.0)
    weight[exposed] = confidence[confidence > 0] * np.maximum(steep, bare)
    return weight
