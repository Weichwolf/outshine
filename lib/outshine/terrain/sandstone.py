"""Estimate mapped sedimentary bedrock exposure on the fitted terrain."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.materials.aeolian_sand import WADI_REGOLITH
from outshine.water.shore_grade import smoothstep

SANDSTONE_UNIT = "GA-1M:Lshe"
SERRA_SANDSTONE_UNIT = "GSV-50K:Skms1"
SERRA_OUTCROP = "serra-sandstone-outcrop"
SERRA_SANDSTONE_DETAIL = "Serra quartz sandstone"
WADI_SANDSTONE_UNIT = "JO-WR:EXPOSED_SANDSTONE"
KORBOUS_SANDSTONE_UNIT = "TN-KB:OLIGOCENE_SANDSTONE_PRIOR"
PARACAS_AMBO_UNIT = "INGEMMET-50K:Cm-a2"
PARACAS_YUMAQUE_UNIT = "INGEMMET-50K:Peo-yu3"
PENINSULA_SANDSTONE_UNIT = "CGS-1M:84"
TUMBLAGOODA_UNIT = "GA-1M:OSst"
TAMALA_UNIT = "GA-1M:Qit"
FRONT_RANGE_SANDSTONE_DETAIL = "Front Range red sandstone"
FRONT_RANGE_OUTCROP = "front-range-red-sandstone"
SANDSTONE_DETAIL = "bedded quartz sandstone"
PENINSULA_SANDSTONE_DETAIL = "Peninsula quartz sandstone"
WADI_SANDSTONE_DETAIL = "wadi ferruginous sandstone"
PARACAS_AMBO_DETAIL = "Ambo sandstone and shale"
PARACAS_YUMAQUE_DETAIL = "Yumaque laminated mudstone"
TUMBLAGOODA_DETAIL = "Tumblagooda redbed sandstone"
TAMALA_DETAIL = "Tamala calcreted limestone"
COASTAL_STRATA_UNITS = (TUMBLAGOODA_UNIT, TAMALA_UNIT)
SANDSTONE_BLOCK = "sandstone block"
WADI_SANDSTONE_BLOCK = "wadi sandstone block"
KORBOUS_SANDSTONE_BLOCK = "korbous sandstone block"
FRACTURED_SANDSTONE_DETAIL = "fractured sandstone"
WADI_FRACTURE_DETAIL = "iron-stained sandstone fractures"
KORBOUS_FRACTURE_DETAIL = "weathered Korbous sandstone"
BEDDED_SANDSTONE_DETAILS = (
    SANDSTONE_DETAIL,
    PENINSULA_SANDSTONE_DETAIL,
    WADI_SANDSTONE_DETAIL,
    FRACTURED_SANDSTONE_DETAIL,
    PARACAS_AMBO_DETAIL,
    PARACAS_YUMAQUE_DETAIL,
    TUMBLAGOODA_DETAIL,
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
SANDSTONE_RECIPES = {
    SANDSTONE_UNIT: (SANDSTONE_DETAIL, SANDSTONE_SURFACES),
    PENINSULA_SANDSTONE_UNIT: (
        PENINSULA_SANDSTONE_DETAIL,
        {name: f"{name} with Peninsula sandstone" for name in SANDSTONE_SURFACES},
    ),
    SERRA_SANDSTONE_UNIT: (
        SERRA_SANDSTONE_DETAIL,
        {
            name: f"{name} with Serra sandstone"
            for name in (*SANDSTONE_SURFACES, "unpaved path")
        },
    ),
    FRONT_RANGE_OUTCROP: (
        FRONT_RANGE_SANDSTONE_DETAIL,
        {name: f"{name} with Front Range sandstone" for name in SANDSTONE_SURFACES},
    ),
    WADI_SANDSTONE_UNIT: (WADI_SANDSTONE_DETAIL, WADI_SANDSTONE_SURFACES),
    **{
        unit: (
            detail,
            {
                name: f"{name} with {detail}"
                for name in ("ground", "regional soil", "sand", "bare rock", "scree")
            },
        )
        for unit, detail in (
            (PARACAS_AMBO_UNIT, PARACAS_AMBO_DETAIL),
            (PARACAS_YUMAQUE_UNIT, PARACAS_YUMAQUE_DETAIL),
        )
    },
    TUMBLAGOODA_UNIT: (
        TUMBLAGOODA_DETAIL, {name: f"{name} with {TUMBLAGOODA_DETAIL}" for name in SANDSTONE_SURFACES},
    ),
    TAMALA_UNIT: (
        TAMALA_DETAIL, {name: f"{name} with {TAMALA_DETAIL}" for name in SANDSTONE_SURFACES},
    ),
}
SANDSTONE_BLENDS = {
    mixed: detail
    for detail, surfaces in SANDSTONE_RECIPES.values()
    for mixed in surfaces.values()
}
SANDSTONE_SOURCES = {
    SANDSTONE_UNIT: "kakadu_geology",
    SERRA_SANDSTONE_UNIT: "gariwerd_geology",
    WADI_SANDSTONE_UNIT: "wadi_surface_interpretation",
    KORBOUS_SANDSTONE_UNIT: "korbous_sandstone_prior",
    PARACAS_AMBO_UNIT: "paracas_geology",
    PARACAS_YUMAQUE_UNIT: "paracas_geology",
    PENINSULA_SANDSTONE_UNIT: "peninsula_sandstone_geology",
    TUMBLAGOODA_UNIT: "kalbarri_geology",
    TAMALA_UNIT: "kalbarri_geology",
}
SANDSTONE_OUTCROP_FEATHER_M = {FRONT_RANGE_OUTCROP: 2.2}
SANDSTONE_OUTCROP_SURFACES = frozenset(
    surface for profile in SANDSTONE_OUTCROP_FEATHER_M
    for surface in SANDSTONE_RECIPES[profile][1].values()
)
SLOPE_PROBE_M = 4.0
GEOLOGY_PROBE_M = 12.0
EXPOSURE_REACH_M = 2500.0
BEDDING_ANGULAR = 2 * np.pi / np.array((17.73, 31.79))
BEDDING_AMPLITUDE_M = np.array((0.98, 1.17))
# INGEMMET structural stations 28K31445/28K31446 give local strike and dip.
BEDDING_STRIKE_DIP = {
    PARACAS_AMBO_DETAIL: (11, 25),
    PARACAS_YUMAQUE_DETAIL: (15, 15),
}


def bedding_phase(datum):
    return np.remainder(datum * BEDDING_ANGULAR, 2 * np.pi)


def bedding_projection(detail, origin, scale):
    strike, dip = np.radians(BEDDING_STRIKE_DIP.get(detail, (0, 0)))
    gradient = np.r_[np.tan(dip) * np.array((np.cos(strike), -np.sin(strike))), 1.0]
    return gradient * scale, np.dot(gradient, origin)


def mapped_sandstone(atlas, source, unit=SANDSTONE_UNIT):
    source_name = SANDSTONE_SOURCES.get(unit)
    if atlas is None or source_name is None or unit not in atlas.geology_indices:
        return False
    record = atlas.manifest["sources"].get(source_name)
    if record is None:
        return False
    bounds = record["bounds_wgs84"]
    origin = np.array((source.lon, source.lat))
    border = EXPOSURE_REACH_M / source.metres
    return np.all(origin + border >= bounds[:2]) and np.all(
        origin - border <= bounds[2:]
    )


@dataclass(frozen=True, slots=True)
class SandstoneOutcropExposure:
    footprint: shapely.Geometry
    boundary: shapely.Geometry
    feather_m: float

    def sample(self, xy):
        weights = np.zeros(len(xy), dtype="f4")
        inside = shapely.contains_xy(self.footprint, *xy.T)
        if inside.any():
            distance = shapely.distance(shapely.points(xy[inside]), self.boundary)
            weights[inside] = smoothstep(np.clip(distance / self.feather_m, 0, 1))
        return weights


def sandstone_outcrop_exposures(atlas, source):
    origin = np.array((source.lon, source.lat))
    offset = EXPOSURE_REACH_M / source.metres
    domain = shapely.box(*(origin - offset), *(origin + offset))
    result = {}
    for profile, area in atlas.rock_outcrops(domain):
        if profile not in SANDSTONE_OUTCROP_FEATHER_M:
            continue
        footprint = shapely.transform(area.intersection(domain), lambda xy: source.metric(*xy.T))
        if footprint.area:
            shapely.prepare(footprint)
            result[profile] = SandstoneOutcropExposure(
                footprint, footprint.boundary, SANDSTONE_OUTCROP_FEATHER_M[profile],
            )
    return result


def mapped_serra_outcrop(atlas, source):
    if not mapped_sandstone(atlas, source, SERRA_SANDSTONE_UNIT):
        return None
    origin = np.array([source.lon, source.lat])
    offset = EXPOSURE_REACH_M / source.metres
    domain = shapely.box(*(origin - offset), *(origin + offset))
    areas = [
        shapely.transform(area.intersection(domain), lambda xy: source.metric(*xy.T))
        for profile, area in atlas.rock_outcrops(domain)
        if profile == SERRA_OUTCROP
    ]
    return shapely.union_all(areas) if areas else None


def sandstone_weights(
    atlas, source, dem, vertices, unit=SANDSTONE_UNIT, *, outcrop=None, cliff_grade=None,
):
    xy = np.asarray(vertices)[:, :2]
    coordinates = xy / source.metres + [source.lon, source.lat]
    lon, lat = coordinates.T
    cover, _ = atlas.land_cells(lat, lon)
    # Leave water, wetlands, settlements and snow to their mapped surface materials.
    support = np.isin(cover, (10, 20, 30, 60))
    survey = shapely.contains_xy(outcrop, *xy.T)
    support |= survey & (cover == 0)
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
    if cliff_grade is not None:
        low, high = cliff_grade
        exposed_fraction = smoothstep(np.clip((grade - low) / (high - low), 0, 1))
    elif unit == PENINSULA_SANDSTONE_UNIT:
        steep = np.clip((grade - 0.62) / 0.71, 0, 1)
        exposed_fraction = np.maximum(steep, np.where(cover[exposed] == 60, 0.72, 0))
    elif unit in (PARACAS_AMBO_UNIT, PARACAS_YUMAQUE_UNIT):
        # WorldCover's sparse class also includes loose sand at this coast.
        exposed_fraction = np.clip((grade - 0.23) / 0.24, 0, 1)
    else:
        steep = np.clip((grade - 0.18) / 0.46, 0, 1)
        bare = np.where(cover[exposed] == 60, 0.88, 0.0)
        exposed_fraction = np.maximum(steep, bare)
    exposed_fraction[survey[exposed]] = 1.0
    weight[exposed] = confidence[confidence > 0] * exposed_fraction
    return weight
