"""Place submerged growth forms on the rendered bed."""

from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely

from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.vegetation.aquatic_shoots import (
    DISTANT_SUBMERGED_FORMS,
    ROCK_ALGAE,
    submerged_shoot,
)
from outshine.vegetation.floating_plants import FloatingMat
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.waterline_plants import WaterlineStand
from outshine.water.shore_grade import smoothstep

REACH_M = 27
SURFACE_GAP_M = 0.10
VARIANTS = 6
LAST_VISIBLE_TRANSMISSION = 0.012
SEAGRASS_DETAIL_M = 0.0016
SEAGRASS_DETAIL_PIXELS = 0.55
ROCK_ALGAE_DETAIL_PIXELS = 0.48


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

    @property
    def rock_attached(self):
        return self.name in ROCK_ALGAE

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


def rock_algae_projected_detail(distance, water_distance, focal, scale, optics, error_m):
    through = np.exp(-min(optics.extinction) * water_distance)
    return scale * focal * error_m * through / np.maximum(distance, 0.05)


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
    habitat: CoverZone | None = None
    floating_mats: tuple[FloatingMat, ...] = ()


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
                    stand.get("depth_fade_m", 0.23),
                    emergent_height_m=tuple(heights)
                    if (heights := stand.get("emergent_height_m")) is not None
                    else None,
                    senescent_fraction=stand.get("senescent_fraction", 0.0),
                )
                for stand in row.get("waterline_stands", ())
            ),
            CoverZone(tuple(map(tuple, habitat["lon_lat"])), 1.0, habitat["transition_m"])
            if (habitat := row.get("rooted_habitat")) is not None
            else None,
            tuple(
                FloatingMat(mat["taxon_id"], mat["plants_per_m2"])
                for mat in row.get("floating_mats", ())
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
    rock_cover=None,
    rooted_habitat=None,
    reach_m=REACH_M,
    view_projection=None,
):
    habitat = body.footprint.difference(exclusion)
    boundary = None
    if rooted_habitat is not None:
        envelope = rooted_habitat.local_polygon(source)
        if not envelope.is_valid or envelope.is_empty:
            raise ValueError("valid geographic polygon required for rooted aquatic habitat")
        habitat = habitat.intersection(envelope)
        boundary = envelope.boundary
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
    def within_habitat(base_cover):
        if boundary is None:
            return base_cover

        def habitat_cover(xy):
            points = shapely.points(xy)
            edge = ~shapely.contains(inner, points)
            weights = np.ones(len(xy))
            dist = shapely.distance(boundary, points[edge])
            weights[edge] = smoothstep(np.clip(dist / rooted_habitat.transition_m, 0, 1))
            return weights if base_cover is None else weights * base_cover(xy)

        return habitat_cover

    if boundary is not None:
        inner = shapely.buffer(envelope, -rooted_habitat.transition_m)
        shapely.prepare(inner)
    for i, form in enumerate(forms):
        if form.rock_attached and rock_cover is None:
            continue
        form_cover = within_habitat(rock_cover if form.rock_attached else cover)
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
            form_cover,
            footprint=habitat if boundary is not None else None,
            view_projection=view_projection,
        )


def planted_form(
    source, body, sample_bed, habitat, centre, seed, form, optics, zones, reach_m, cover,
    *, footprint=None, view_projection=None,
):
    sites = list(
        tile_sites(
            source, centre, reach_m, seed, density=form.shoots_per_m2, cell_size=4,
            footprint=footprint,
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
        if form.rock_attached:
            occupancy *= cover(xy)
        else:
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
    far = np.zeros(len(xy), dtype=bool)
    if form.name in DISTANT_SUBMERGED_FORMS and view_projection is not None:
        eye_z, focal = view_projection
        distance = np.linalg.norm(anchors - [*centre, eye_z], axis=1)
        if not form.rock_attached:
            far = distance * SEAGRASS_DETAIL_PIXELS > size * focal * SEAGRASS_DETAIL_M
    elif form.name == "stonewort" or form.name in DISTANT_SUBMERGED_FORMS:
        far = np.linalg.norm(xy - centre, axis=1) > 2.9 + 1.3 * size
    for variant, geometry in enumerate(form.variants):
        v = np.concatenate([vertices for vertices, _ in geometry.values()])
        spread = np.linalg.norm(v[:, :2], axis=1).max()
        top = v[:, 2].max()
        scale = np.minimum(size, (depth - SURFACE_GAP_M) / top)
        use = (variant_ids == variant) & (scale >= 0.42) & (clearance > scale * spread)
        if form.rock_attached and view_projection is not None:
            nearest = np.maximum(distance - scale * np.hypot(spread, top), 0.0)
            # From above, the vertical depth of the highest blade bounds the
            # submerged part of the ray. The air path does not attenuate it.
            water_path = np.where(
                eye_z <= bed + depth, nearest, np.maximum(depth - scale * top, 0.0)
            )
            signal = rock_algae_projected_detail(
                nearest, water_path, focal, scale, optics, ROCK_ALGAE[form.name].OVERVIEW_ERROR_M
            )
            far = signal < ROCK_ALGAE_DETAIL_PIXELS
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
