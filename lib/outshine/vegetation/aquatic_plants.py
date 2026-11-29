"""Place surveyed submerged growth forms on the rendered freshwater bed."""

from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely

from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.vegetation.aquatic_shoots import submerged_shoot
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.waterline_plants import WaterlineStand
from outshine.water.shore_grade import smoothstep

REACH_M = 27
SURFACE_GAP_M = 0.10
VARIANTS = 6
LAST_VISIBLE_TRANSMISSION = 0.012


@dataclass(frozen=True)
class AquaticForm:
    name: str
    depth: tuple[float, float]
    shoots_per_m2: float
    depth_fade_m: tuple[float, float] = (0.32, 0.75)

    def __post_init__(self):
        shallow, deep = self.depth
        near_fade, far_fade = self.depth_fade_m
        if not (
            0 <= shallow < deep < np.inf
            and 0 < min(near_fade, far_fade)
            and np.isfinite((near_fade, far_fade)).all()
        ):
            raise ValueError(
                "aquatic forms require ordered depths and positive finite fades"
            )

    @cached_property
    def variants(self):
        return tuple(submerged_shoot(self.name, i) for i in range(VARIANTS))

    @cached_property
    def distant_variants(self):
        return tuple(
            submerged_shoot(self.name, i, detailed=False) for i in range(VARIANTS)
        )


def underwater_reach(optics):
    extinction = min(optics.extinction)
    return (
        min(REACH_M, -np.log(LAST_VISIBLE_TRANSMISSION) / extinction)
        if extinction > 0
        else REACH_M
    )


@dataclass(frozen=True)
class CoverZone:
    lon_lat: tuple[tuple[float, float], ...]
    fraction: float
    transition_m: float

    def __post_init__(self):
        if not (0 <= self.fraction <= 1 and 0 < self.transition_m < np.inf):
            raise ValueError(
                "aquatic cover zones require a cover fraction and finite width"
            )

    def local_polygon(self, source):
        return shapely.Polygon(
            (np.asarray(self.lon_lat) - [source.lon, source.lat]) * source.metres
        )


@dataclass(frozen=True)
class AquaticProfile:
    forms: tuple[AquaticForm, ...]
    cover_zones: tuple[CoverZone, ...]
    waterline_stands: tuple[WaterlineStand, ...]


def aquatic_profiles(recipes):
    return {
        (row["water_class"], str(row["source_id"])): AquaticProfile(
            tuple(
                AquaticForm(
                    form["form"],
                    tuple(form["depth_m"]),
                    form["shoots_per_m2"],
                    tuple(form.get("depth_fade_m", (0.32, 0.75))),
                )
                for form in row.get("forms", ())
            ),
            tuple(
                CoverZone(
                    tuple(map(tuple, zone["lon_lat"])),
                    zone["fraction"],
                    zone["transition_m"],
                )
                for zone in row.get("cover_zones", ())
            ),
            tuple(
                WaterlineStand(
                    stand["form"],
                    tuple(map(tuple, stand["lon_lat"])),
                    tuple(stand["depth_m"]),
                    stand["shoots_per_m2"],
                )
                for stand in row.get("waterline_stands", ())
            ),
        )
        for row in recipes
    }


def aquatic_batches(
    source,
    body,
    mesh,
    exclusion,
    centre,
    seed,
    forms,
    optics,
    *,
    cover_zones=(),
    cover=None,
    reach_m=REACH_M,
):
    habitat = body.footprint.difference(exclusion)
    if habitat.is_empty or not forms or not len(mesh[1]):
        return
    eye = shapely.Point(centre)
    if habitat.distance(eye) >= reach_m:
        return
    sample_bed = indexed_surface_elevations(mesh)
    zones = tuple(
        (polygon, zone)
        for zone in cover_zones
        if (polygon := zone.local_polygon(source)).dwithin(
            eye, reach_m + zone.transition_m
        )
    )
    for i, form in enumerate(forms):
        yield from planted_form(
            source,
            body,
            sample_bed,
            habitat,
            centre,
            seed ^ (4357 * (i + 1)),
            form,
            optics,
            zones,
            reach_m,
            cover,
        )


def planted_form(
    source, body, sample_bed, habitat, centre, seed, form, optics, zones, reach_m, cover
):
    sites = list(
        tile_sites(
            source, centre, reach_m, seed, density=form.shoots_per_m2, cell_size=4
        )
    )
    if not sites:
        return
    xy = np.concatenate([points for points, _ in sites])
    marks = np.concatenate([values for _, values in sites])
    within = shapely.contains_xy(habitat, *xy.T)
    xy, marks = xy[within], marks[within]
    bed = sample_bed(xy)
    depth = body.heights(source, xy) - bed
    shallow, deep = form.depth
    band = (depth > shallow) & (depth < deep)
    xy, marks, bed, depth = xy[band], marks[band], bed[band], depth[band]
    if not len(xy):
        return
    shallow_fade, deep_fade = form.depth_fade_m
    depth_weight = smoothstep(np.clip((depth - shallow) / shallow_fade, 0, 1))
    depth_weight *= smoothstep(np.clip((deep - depth) / deep_fade, 0, 1))
    light = np.clip(np.exp(-optics.extinction[1] * depth) / 0.35, 0, 1)
    patch = 0.64 * patch_density(source, xy, seed, scale=0.63)
    patch += 0.36 * patch_density(source, xy, seed ^ 6647, scale=0.23)
    occupancy = smoothstep(np.clip((patch - 0.40) / 0.28, 0, 1))
    if cover is not None:
        occupancy = cover(xy) * (0.45 + 0.55 * occupancy)
    if zones:
        points = shapely.points(xy)
        for polygon, zone in zones:
            distance = shapely.distance(polygon, points)
            edge = smoothstep(np.clip(distance / zone.transition_m, 0, 1))
            occupancy *= zone.fraction + (1 - zone.fraction) * edge
    keep = marks[:, 2] < occupancy * depth_weight * light
    xy, marks, bed, depth = xy[keep], marks[keep], bed[keep], depth[keep]
    if not len(xy):
        return
    anchors = np.column_stack((xy, bed))
    clearance = shapely.distance(habitat.boundary, shapely.points(xy))
    angles = 2 * np.pi * marks[:, 0]
    variant_ids = (VARIANTS * marks[:, 1]).astype(int)
    size = 0.67 + 0.66 * ((VARIANTS * marks[:, 1]) % 1)
    far = (
        np.linalg.norm(xy - centre, axis=1) > 2.9 + 1.3 * size
        if form.name == "stonewort"
        else np.zeros(len(xy), dtype=bool)
    )
    for variant, geometry in enumerate(form.variants):
        v = np.concatenate([vertices for vertices, _ in geometry.values()])
        spread = np.linalg.norm(v[:, :2], axis=1).max()
        top = v[:, 2].max()
        scale = np.minimum(size, (depth - SURFACE_GAP_M) / top)
        use = (variant_ids == variant) & (scale >= 0.42) & (clearance > scale * spread)
        near = use & ~far
        if near.any():
            yield (
                f"{form.name} {variant + 1}",
                geometry,
                np.column_stack((anchors[near], angles[near], scale[near])),
            )
        distant = use & far
        if distant.any():
            yield (
                f"{form.name} {variant + 1} distant",
                form.distant_variants[variant],
                np.column_stack((anchors[distant], angles[distant], scale[distant])),
            )
