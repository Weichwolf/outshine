"""Material weights and plant exclusions for mineral shore margins."""

from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely
from scipy.ndimage import gaussian_filter

from outshine.geometry.segment_crossings import segment_index
from outshine.materials.aeolian_sand import SAND_BED_MATERIALS, SAND_PROFILES
from outshine.materials.channel_bank import CHANNEL_BANK, SOIL_WET_ALBEDO_FACTOR
from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.terrain.substrates.sediment.carbonate import MICRITE_BED, MICRITE_SURFACE
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import ShoreProtection, smoothstep

MARGIN_REACH_M = 9.0
BARE_WIDTH_M = 7.0
SHORE_VIEW_M = 76.0
SHORE_TEXEL_M = 0.20
SOIL_DAMP_REACH_M = 3.0
SOIL_WET_ROUGHNESS_FACTOR = 0.72
MAPPED_SAND_CONTACT_M = 0.75
MINERAL_WET = ((0.024, 0.030, 0.029), 0.59)
MINERAL_CRUST = ((0.48, 0.46, 0.37), 0.94)
MINERAL_GRAVEL = ((0.049, 0.052, 0.047), 0.91)
CRUST_GRAIN = (13.0, -5.85)
SHORE_MATERIALS = frozenset(
    ("ground", "grass", "patagonian gravel soil", "regional soil")
)
DAMP_SOIL_MATERIALS = frozenset((
    *SOIL_MATERIALS, "scrub", "wetland", "scree", "bare rock", "sand",
)) - {CHANNEL_BANK}
MINERAL_BED_BLENDS = {MICRITE_BED: MICRITE_SURFACE}
MINERAL_BEDS = {"carbonate-mud": MICRITE_BED}
CONTACT_SAND_DEPTH_M = (0.15, 0.65)


@dataclass(frozen=True)
class BedDeposit:
    """A sediment footprint in the same metre frame as the fitted bed."""

    footprint: shapely.Polygon | shapely.MultiPolygon
    material: str
    transition_m: float
    shore_depth_m: tuple[float, float] | None = None

    def __post_init__(self):
        if not (
            self.footprint.is_valid
            and self.footprint.area > 0
            and 0 < self.transition_m < np.inf
        ):
            raise ValueError("valid bed deposit polygon and finite transition required")
        if self.shore_depth_m is not None:
            shallow, full = self.shore_depth_m
            if not 0 <= shallow < full < np.inf:
                raise ValueError("bed deposit depth fade requires ordered finite depths")

    @classmethod
    def from_lon_lat(cls, source, coordinates, material, transition_m, shore_depth_m=None):
        xy = (np.asarray(coordinates) - [source.lon, source.lat]) * source.metres
        return cls(shapely.Polygon(xy), material, transition_m, shore_depth_m)

    def blend(self, xy):
        points = shapely.points(xy)
        inside = shapely.contains(self.footprint, points)
        distance = shapely.distance(self.footprint.boundary, points[inside])
        blend = np.zeros(len(xy), dtype="f4")
        blend[inside] = smoothstep(np.clip(distance / self.transition_m, 0, 1))
        return blend

    def weights(self, source, body, vertices):
        blend = self.blend(vertices[:, :2])
        if self.shore_depth_m is not None:
            shallow, full = self.shore_depth_m
            active = blend > 0
            depth = body.heights(source, vertices[active, :2]) - vertices[active, 2]
            blend[active] *= smoothstep(np.clip((depth - shallow) / (full - shallow), 0, 1))
        return blend


def sandy_beds(source, rows):
    return {
        (row["water_class"], str(row["source_id"])): BedDeposit.from_lon_lat(
            source, row["lon_lat"],
            SAND_BED_MATERIALS[SAND_PROFILES[row["sand_profile"]].sand],
            float(row["transition_m"]),
        )
        for row in rows
    }


def mineral_bed_deposits(source, rows):
    return {
        (row["water_class"], str(row["source_id"])): BedDeposit.from_lon_lat(
            source, row["lon_lat"],
            MINERAL_BEDS[row["sediment"]],
            float(row["transition_m"]),
            tuple(row.get("shore_depth_m", (0.0, 0.45))),
        )
        for row in rows
    }


def observed_sandy_beds(grade, profile, footprint):
    if profile is None or profile.bed_transition_m is None or footprint is None:
        return {}
    area = footprint.difference(grade.protection.footprint)
    if area.is_empty:
        return {}
    bed = BedDeposit(area, SAND_BED_MATERIALS[profile.sand], profile.bed_transition_m)
    return {
        (body.water_class, body.source_id): bed
        for body in grade.bodies if body.footprint.intersection(area).area > 0
    }


@dataclass(frozen=True)
class ShoreAppearance:
    """RGBA wetness, crust or foam, gravel and free film weights."""

    pixels: np.ndarray
    transform: tuple[float, float, float, float]
    wet: tuple[tuple[float, float, float], float] = MINERAL_WET
    materials: frozenset[str] = SHORE_MATERIALS
    has_film: bool = False
    has_foam: bool = False
    relative_wet: bool = False


@dataclass(frozen=True)
class MineralShore:
    contact: shapely.Geometry
    protection: ShoreProtection
    wet_sand: tuple[tuple[float, float, float], float] | None = None
    sand_material: str | None = None
    wet_span_m: tuple[float, float] | None = None
    sand_treads: frozenset[str] = frozenset()
    soil_banks: tuple = ()

    @cached_property
    def bare(self):
        if self.wet_sand is not None or self.soil_banks:
            return shapely.Polygon()
        return self.contact.buffer(BARE_WIDTH_M, quad_segs=4)

    def submerged_sand(self, body, vertices, *, source=None, swash_contact=None):
        """Carry saturated sand into the adjacent shallow bed."""
        coastal = body.water_class == "ocean" and swash_contact is not None and source is not None
        if (
            self.wet_sand is None
            or (not coastal and body.water_class not in ("lake", "pond"))
            or body.profile is not None
            or body.control is not None
        ):
            return None
        contact = swash_contact if coastal else self.contact
        contact = contact.intersection(body.footprint.boundary.buffer(0.02))
        if contact.is_empty:
            return None
        vertices = np.asarray(vertices)
        xy = vertices[:, :2]
        points = shapely.points(xy)
        distance = shapely.distance(points, contact)
        weight = 1 - smoothstep(np.clip((distance - 3.0) / 7.0, 0, 1))
        if source is not None:
            shallow, deep = CONTACT_SAND_DEPTH_M
            depth = body.heights(source, xy) - vertices[:, 2]
            weight *= 1 - smoothstep(np.clip((depth - shallow) / (deep - shallow), 0, 1))
        weight *= self.protection.weight(points, xy, distance)
        return weight.astype("f4")

    def appearance(self, source, eye, seed, *, view_reach_m=SHORE_VIEW_M, swashes=(), height=None):
        texel_m = min(0.40, SHORE_TEXEL_M * view_reach_m / SHORE_VIEW_M)
        view = shapely.box(*(eye[:2] - view_reach_m), *(eye[:2] + view_reach_m))
        reach = self.wet_span_m[1] if self.wet_span_m else MARGIN_REACH_M
        if self.soil_banks:
            reach = SOIL_DAMP_REACH_M
        for swash in swashes:
            reach = max(reach, swash.profile.reach_m)
            if swash.profile.foam_fraction > 0:
                # Sample a thin advancing edge without forcing the ocean strip
                # or an aerial view onto the same grid.
                reference_pitch = max(0.08, swash.profile.reach_m / 40)
                texel_m = min(texel_m, reference_pitch * view_reach_m / SHORE_VIEW_M)
        extent = view.buffer(reach, quad_segs=2)
        contact = self.contact.intersection(extent)
        if contact.is_empty:
            return None
        strip = contact.buffer(reach, quad_segs=4).intersection(view)
        if strip.is_empty:
            return None
        first, stop = np.asarray(strip.bounds).reshape(2, 2) / texel_m
        first = np.floor(first).astype(int) - 1
        stop = np.ceil(stop).astype(int) + 1
        x, y = [
            (np.arange(a, b) + 0.5) * texel_m
            for a, b in zip(first, stop, strict=True)
        ]
        xx, yy = np.meshgrid(x, y)
        mask = shapely.contains_xy(strip, xx, yy)
        points = shapely.points(xx[mask], yy[mask])
        banks = (
            tuple(line.intersection(extent) for _, line in self.soil_banks)
            if self.soil_banks else (contact,)
        )
        index, owners = segment_index(banks)
        if not len(index):
            return None
        rows, distance = index.query_nearest(
            points, max_distance=reach, all_matches=False, return_distance=True
        )
        if not len(distance):
            return None
        chosen = rows[0]
        xy = shapely.get_coordinates(points[chosen])
        edge = view_reach_m - np.abs(xy - eye[:2]).max(axis=1)
        fade = smoothstep(np.clip(edge / 8, 0, 1))
        # Saturated sand extends through an unpaved tread while civil materials keep their own response.
        if self.wet_span_m is None:
            fade *= self.protection.weight(points[chosen], xy, distance)
        if self.soil_banks:
            water_level = np.empty(len(xy))
            nearest = owners[rows[1]]
            for owner in np.unique(nearest):
                active = nearest == owner
                water_level[active] = self.soil_banks[owner][0].heights(source, xy[active])
            weights = soil_shore_weights(source, xy, distance, height(xy) - water_level, seed)
        elif self.wet_sand is not None:
            weights = sand_shore_weights(source, xy, distance, seed, span_m=self.wet_span_m)
        else:
            weights = substrate_weights(source, xy, distance, seed)
        pixels = np.zeros((len(y), len(x), 4), dtype=np.uint8)
        indices = np.flatnonzero(mask)[chosen]
        has_film = False
        has_foam = False
        if swashes:
            film = np.zeros(len(xy))
            foam = np.zeros(len(xy))
            for swash in swashes:
                sheet, bubbles = swash.film_and_foam(
                    source, xy, indices, mask.shape, texel_m, seed,
                )
                np.maximum(film, sheet, out=film)
                np.maximum(foam, bubbles, out=foam)
            film_grid = np.zeros(mask.shape)
            film_grid.flat[indices] = film
            damp = gaussian_filter(film_grid, 0.38 / texel_m).ravel()[indices]
            # Wet grains remain visible beyond the edge of the reflective sheet.
            wet = np.maximum(weights[0], np.maximum(film, np.sqrt(damp)))
            weights = wet, foam, weights[2]
            pixels.reshape(-1, 4)[indices, 3] = np.rint(255 * fade * film)
            has_film = bool(pixels[..., 3].any())
            has_foam = bool(np.any(255 * fade * foam >= 0.5))
        else:
            pixels[..., 3] = 255
        packed = np.rint(255 * fade[:, None] * np.column_stack(weights))
        pixels.reshape(-1, 4)[indices, :3] = packed
        span = texel_m * (stop - first)
        transform = (*(first * texel_m), *(1 / span))
        if self.soil_banks:
            wet_soil = ((SOIL_WET_ALBEDO_FACTOR,) * 3, SOIL_WET_ROUGHNESS_FACTOR)
            return ShoreAppearance(pixels, transform, wet_soil, DAMP_SOIL_MATERIALS, relative_wet=True)
        if self.wet_sand is not None:
            return ShoreAppearance(
                pixels, transform, self.wet_sand, self.sand_treads | {self.sand_material},
                has_film, has_foam,
            )
        return ShoreAppearance(pixels, transform)


def substrate_weights(source, xy, distance, seed):
    deposit = patch_density(source, xy, seed ^ 0x697A, scale=0.19)
    grains = patch_density(source, xy, seed ^ 0x20E1, scale=0.045)
    splash = distance - 0.66 * (deposit - 0.5)
    wet = 1 - smoothstep(np.clip((splash - 0.36) / 1.48, 0, 1))
    inner = smoothstep(np.clip((distance - 0.78) / 1.26, 0, 1))
    outer = 1 - smoothstep(np.clip((distance - 4.1) / 4.5, 0, 1))
    crust = smoothstep(np.clip((0.64 * deposit + 0.36 * grains - 0.30) / 0.40, 0, 1))
    gravel = outer * (0.84 + 0.15 * deposit)
    return wet, inner * outer * (0.08 + 0.85 * crust), gravel


def sand_shore_weights(source, xy, distance, seed, *, span_m=None):
    soak = patch_density(source, xy, seed ^ 0x73B2, scale=0.23)
    if span_m is None:
        progress = (distance - 0.12) / (1.8 + 1.05 * soak)
    else:
        start, stop = span_m
        progress = (distance - start) / (stop - start) + 0.13 * (1 - soak)
    wet = 1 - smoothstep(np.clip(progress, 0, 1))
    dry = np.zeros_like(wet)
    return wet, dry, dry


def soil_shore_weights(source, xy, distance, rise, seed):
    soak = patch_density(source, xy, seed ^ 0x6C27, scale=0.42)
    width = 1.25 + 1.65 * soak
    saturated = 1 - smoothstep(np.clip((distance - 0.15) / width, 0, 1))
    low_ground = 1 - smoothstep(np.clip((rise - 0.025) / 0.28, 0, 1))
    dry = np.zeros_like(saturated)
    wet = np.where(np.isfinite(rise), saturated * low_ground, 0)
    return wet, dry, dry


def damp_soil_shore(grade):
    if not grade.contacts:
        return None
    return MineralShore(
        shapely.union_all(grade.contacts), grade.protection,
        soil_banks=tuple(zip(grade.bodies, grade.contacts, strict=True)),
    )


def mineral_shore(grade, substrates, *, sand=None, sand_area=None):
    substrates = substrates or {}
    chosen = [
        contact
        for body, contact in zip(grade.bodies, grade.contacts, strict=True)
        if substrates.get((body.water_class, body.source_id)) == "carbonate-gravel"
    ]
    if chosen:
        return MineralShore(shapely.union_all(chosen), grade.protection)
    if sand is None or sand.wet is None or sand_area is None or not grade.contacts:
        return None
    # Account for quantization on independently mapped sand and water boundaries.
    contact = shapely.union_all(grade.contacts).intersection(
        sand_area.buffer(MAPPED_SAND_CONTACT_M)
    )
    if contact.length == 0:
        return None
    treads = frozenset((sand.tread,)) if sand.wet_span_m else frozenset()
    return MineralShore(
        contact, grade.protection, (sand.wet, sand.wet_roughness), sand.sand,
        wet_span_m=sand.wet_span_m, sand_treads=treads,
    )
