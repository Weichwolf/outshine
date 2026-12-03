"""World-anchored mineral mixtures for documented sedimentary exposures."""

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import gaussian_filter

from outshine.terrain.clay_badland import contributing_area, drainage_guide
from outshine.terrain.exposure import TerrainExposure
from outshine.terrain.regional_incision import (
    RegionalIncision,
    bedding_recession,
    regional_channels,
)
from outshine.terrain.substrates.catalog import SUBSTRATES
from outshine.vegetation.landscape_cover import (
    LandscapeCover,
    geographic_cover_grid,
    smooth_ramp,
)
from outshine.vegetation.plant_sites import patch_density

EXPOSED_SURFACES = frozenset(
    (
        "ground",
        "regional soil",
        "bare rock",
        "scree",
        "grass",
        "meadow",
        "scrub",
        "distant terrain",
    )
)


@dataclass(frozen=True)
class SedimentaryCover(LandscapeCover):
    incision: TerrainExposure | None = None
    regional_incision: RegionalIncision | None = None


def section_stops(recipe):
    if "beds" not in recipe:
        legacy = np.asarray(recipe["reflectance_stops"], dtype=float)
        return np.column_stack(
            (legacy, np.full(len(legacy), 0.9), np.zeros(len(legacy)))
        )
    rows = []
    for elevation, name, *overrides in recipe["beds"]:
        substrate = SUBSTRATES[name]
        reflectance = overrides[0] if overrides else substrate.reflectance
        rows.append(
            (elevation, *reflectance, substrate.roughness, substrate.recession_m)
        )
    stops = np.asarray(rows)
    if len(stops) < 2 or np.any(np.diff(stops[:, 0]) <= 0):
        raise ValueError("sedimentary beds require increasing section heights")
    return stops


def sedimentary_cover(source, atlas, recipe, seed):
    lower, upper = np.asarray(recipe["bounds_wgs84"], dtype=float).reshape(2, 2)
    grid = geographic_cover_grid(source, lower, upper, recipe["cells_per_degree"])
    if grid is None or min(grid[0].shape[:2]) < 2:
        return None
    points, pitch, transform = grid
    xy = points.reshape(-1, 2)
    origin = np.array((source.lon, source.lat))
    lo, hi = (np.array((lower, upper)) - origin) * source.metres
    centre = (lo + hi) / 2
    height = source.covered_height(xy).reshape(points.shape[:2]) + source.datum
    valid = np.isfinite(height)
    if not valid.any():
        return None
    height = np.where(valid, height, np.nanmedian(height))
    dy, dx = np.gradient(height, pitch[1], pitch[0])
    grade = np.hypot(dx, dy).ravel()

    strike, dip = np.deg2rad(recipe["strike_dip_deg"])
    bedding_gradient = np.tan(dip) * np.array((np.cos(strike), -np.sin(strike)))
    broad = patch_density(source, xy, seed ^ 0x5E431, scale=4.0)
    fine = patch_density(source, xy, seed ^ 0x8CA52, scale=0.28)
    section = height.ravel() + (xy - centre) @ bedding_gradient
    section += recipe["interface_variation_m"] * (broad - 0.5)
    stops = section_stops(recipe)
    strata = np.column_stack(
        [np.interp(section, stops[:, 0], channel) for channel in stops[:, 1:].T]
    )

    # Loose sediment softens the contacts on gentle ground. Steep faces retain
    # the parent beds and finer tonal variation that follows the rock exposure.
    exposure = smooth_ramp(grade + 0.22 * (broad - 0.5), *recipe["exposure_grades"])
    debris = SUBSTRATES[recipe["talus"]] if "talus" in recipe else None
    talus = np.asarray(debris.reflectance if debris else recipe["talus_reflectance"])
    colour = talus + exposure[:, None] * (strata[:, :3] - talus)
    span = recipe["erosion_detail_m"]
    channel_depth = gaussian_filter(height, sigma=(span / pitch)[::-1]) - height
    gullies = exposure * smooth_ramp(channel_depth.ravel(), 0.06 * span, 0.7 * span)
    colour *= (0.86 + 0.16 * broad + 0.15 * fine - 0.30 * gullies)[:, None]

    distance = np.minimum(xy - lo, hi - xy)
    coverage = valid.ravel() * smooth_ramp(distance.min(axis=1), 0, recipe["feather_m"])
    opacity = coverage.copy()
    if atlas is not None:
        longitude, latitude = (origin + xy / source.metres).T
        land, _ = atlas.land_cells(latitude, longitude)
        opacity *= np.select(
            (land == 60, land == 30, land == 20),
            (0.89, 0.76, 0.55),
            default=np.maximum(0.42, 0.85 * exposure),
        )
        excluded = np.isin(land, (50, 70, 80, 90, 95))
        opacity[excluded] = 0
        # Treat forest and managed soil as more resistant to incision. The
        # mineral colour mixture and the erosion strength have different roles.
        coverage *= np.select(
            (excluded, land == 10, land == 40),
            (0.0, 0.30, 0.20),
            default=1.0,
        )
    pixels = np.column_stack((colour * opacity[:, None], opacity))
    packed = np.rint(np.clip(pixels, 0, 1) * 255).astype("u1")
    roughness = incision = regional_incision = None
    if debris is not None:
        rough = debris.roughness + exposure * (strata[:, 3] - debris.roughness)
        roughness = np.rint(255 * rough * opacity).astype("u1").reshape(height.shape)
        retreat = strata[:, 4] * (0.36 * gullies + 0.42 * exposure * fine**2)
        incision = TerrainExposure(
            (-retreat * coverage).reshape(height.shape),
            points[0, 0],
            pitch,
        )
        if regional := recipe.get("regional_incision"):
            guide = height + (broad.reshape(height.shape) - 0.5) * 2.5
            area = contributing_area(drainage_guide(guide), pitch)
            depth = regional_channels(area, pitch, regional)
            erodibility = np.minimum(strata[:, 4] / 0.75, 1)
            runoff_exposure = smooth_ramp(grade, *regional["exposure_grades"])
            strength = runoff_exposure * erodibility * coverage
            depth = depth.ravel() * strength
            if ledges := regional.get("bedding_ledge"):
                ledge = bedding_recession(section, stops[:, 0], stops[:, 4], **ledges)
                channel_depth_limit = regional["maximum_depth_m"]
                interfluve = 1 - smooth_ramp(
                    depth, 0.12 * channel_depth_limit, 0.42 * channel_depth_limit,
                )
                depth += ledge * runoff_exposure * coverage * interfluve
            field = TerrainExposure(
                -depth.reshape(height.shape),
                points[0, 0],
                pitch,
            )
            regional_incision = RegionalIncision(field, regional["contact_fade_m"])
    return SedimentaryCover(
        packed.reshape(*points.shape[:2], 4),
        transform,
        EXPOSED_SURFACES,
        roughness=roughness,
        incision=incision,
        regional_incision=regional_incision,
    )
