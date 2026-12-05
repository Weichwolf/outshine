"""Loose submerged clasts and attached periphyton in mapped rocky habitat."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.terrain.granodiorite import (
    ROCK_MATERIAL,
    anchored_blocks,
    block_footprints,
)
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.woodland_sites import spaced_sites
from outshine.water.bed_outcrops import BedOutcrop
from outshine.water.shore_grade import smoothstep

ROCK_BED_MATERIAL = "submerged rock"
LAKESHORE_FILM_ROCK = "periphyton-covered granodiorite rock"
ROCK_REACH_M = 33.0


@dataclass(frozen=True, slots=True)
class RockyHabitat:
    lon_lat: tuple[tuple[float, float], ...]
    maximum_depth_m: float
    clasts_per_m2: float
    colonization: float
    outcrop: BedOutcrop | None = None

    def __post_init__(self):
        polygon = shapely.Polygon(self.lon_lat)
        if not polygon.is_valid or not polygon.area:
            raise ValueError("rocky bed requires a valid mapped habitat")
        if not (
            0 < self.maximum_depth_m < np.inf
            and 0 < self.clasts_per_m2 < np.inf
            and 0 <= self.colonization <= 1
        ):
            raise ValueError("invalid rock density, depth or colonization")

    def footprint(self, source):
        return shapely.Polygon(
            (np.asarray(self.lon_lat) - [source.lon, source.lat]) * source.metres
        )


@dataclass(frozen=True, slots=True)
class RockBed:
    vertices: np.ndarray
    faces: np.ndarray
    periphyton: np.ndarray
    footprint: shapely.Geometry


@dataclass(frozen=True, slots=True)
class LakeshorePeriphyton:
    colonization: float
    splash_height_m: float
    filament_length_m: float = 0.0

    def __post_init__(self):
        if not (
            0 <= self.colonization <= 1
            and 0 <= self.splash_height_m < np.inf
            and 0 <= self.filament_length_m < np.inf
        ):
            raise ValueError("invalid lakeshore colonization, splash height or filament length")


def lakeshore_periphyton_profiles(rows):
    return {
        str(row["source_id"]): LakeshorePeriphyton(
            float(row["colonization"]), float(row.get("splash_height_m", 0.0)),
            float(row.get("filament_length_m", 0.0)),
        )
        for row in rows
    }


def coat_lakeshore_rocks(field, source, body, profile, optics, seed):
    if profile is None or not profile.colonization:
        return field
    vertices, _ = field.mesh
    xy = vertices[:, :2]
    wet = shapely.intersects_xy(body.footprint, *xy.T)
    weight = np.zeros(len(vertices), dtype="f4")
    if wet.any():
        exposed = vertices[wet]
        depth = body.heights(source, exposed[:, :2]) - exposed[:, 2]
        splash = profile.splash_height_m
        margin = smoothstep(np.clip((depth + splash) / (0.15 + splash), 0, 1))
        weight[wet] = margin * periphyton_cover(
            source, body, exposed, seed, profile.colonization, optics.extinction[1],
        )
    return replace(field, blend=weight) if weight.any() else field


def lakeshore_rock_material(field):
    return LAKESHORE_FILM_ROCK if field.blend is not None else ROCK_MATERIAL


def rocky_habitats(rows):
    profiles = {}
    for row in rows:
        key = row["water_class"], str(row["source_id"])
        profiles.setdefault(key, []).append(
            RockyHabitat(
                tuple(map(tuple, row["lon_lat"])),
                float(row["maximum_depth_m"]),
                float(row["clasts_per_m2"]),
                float(row["colonization"]),
                BedOutcrop.from_recipe(row["outcrop"]) if "outcrop" in row else None,
            )
        )
    return profiles


def rock_beds(source, body, bed, exclusion, eye, seed, habitats, optics):
    if not habitats or not len(bed[1]):
        return
    clear = body.footprint.difference(exclusion)
    if clear.is_empty:
        return
    height_at = indexed_surface_elevations(bed)
    viewer = shapely.Point(eye)
    for habitat in habitats:
        footprint = clear.intersection(habitat.footprint(source))
        if footprint.is_empty or footprint.distance(viewer) >= ROCK_REACH_M:
            continue
        clear = clear.difference(footprint)
        field = build_field(source, body, footprint, eye, seed, height_at, habitat)
        if field is not None:
            vertices, faces, occupied = field
            cover = periphyton_cover(
                source, body, vertices, seed, habitat.colonization, optics.extinction[1]
            )
            yield RockBed(vertices, faces, cover, occupied)


def build_field(source, body, footprint, eye, seed, height_at, habitat):
    spacing = 0.75
    rows = list(
        tile_sites(
            source,
            eye,
            ROCK_REACH_M + spacing,
            seed,
            density=habitat.clasts_per_m2,
            cell_size=4,
        )
    )
    if not rows:
        return None
    xy, marks = (np.concatenate(items) for items in zip(*rows, strict=True))
    interior = shapely.contains_xy(footprint, *xy.T)
    xy, marks = xy[interior], marks[interior]
    if not len(xy):
        return None
    depth = body.heights(source, xy) - height_at(xy)
    patches = patch_density(source, xy, seed ^ 0x17BC, scale=1.5)
    edge = shapely.distance(shapely.points(xy), footprint.boundary)
    cover = smoothstep(np.clip((patches - 0.22) / 0.56, 0, 1))
    cover *= smoothstep(np.clip(edge / 2.8, 0, 1))
    keep = (depth > 0.16) & (depth < habitat.maximum_depth_m) & (marks[:, 2] < cover)
    xy, marks, depth = xy[keep], marks[keep], depth[keep]
    if not len(xy):
        return None
    keep = spaced_sites(xy, marks[:, 0], spacing)
    keep &= np.linalg.norm(xy - eye, axis=1) < ROCK_REACH_M
    vertices, triangles = [], []
    offset = 0
    for point, mark, water_depth in zip(
        xy[keep], marks[keep], depth[keep], strict=True
    ):
        mesh = fitted_clast(
            source, body, footprint, height_at, point, mark, water_depth, seed
        )
        if mesh is not None:
            v, f = mesh
            vertices.append(v)
            triangles.append(f + offset)
            offset += len(v)
    if vertices:
        occupied = block_footprints(zip(vertices, triangles, strict=True))
        return np.concatenate(vertices), np.concatenate(triangles), occupied
    return None


def fitted_clast(source, body, footprint, height_at, point, mark, depth, seed):
    rng = np.random.default_rng(seed ^ int(mark[1] * 2**32))
    size = 0.115 + 1.34 * rng.random() ** 1.82
    radii = size * rng.uniform([0.78, 0.52, 0.31], [1.07, 1.01, 0.83])
    radii[2] = min(radii[2], (depth - 0.035) * 0.57)
    anchored = anchored_blocks(
        point[None],
        radii[None],
        rng.uniform(0, np.pi),
        rng,
        height_at,
        footprint,
        divisions=6 if size > 0.42 else 4,
    )
    for mesh, _, _ in anchored:
        vertices = mesh[0]
        water = body.heights(source, vertices[:, :2])
        if np.any(vertices[:, 2] > water - 0.018):
            return None
        return mesh
    return None


def periphyton_cover(source, body, vertices, seed, colonization, extinction):
    if not colonization:
        return np.zeros(len(vertices), dtype="f4")
    xy = vertices[:, :2]
    z = vertices[:, 2] + source.datum
    # Two differently oriented fields keep variation along vertical faces as well.
    coarse = patch_density(
        source, xy + z[:, None] * [0.62, -0.48], seed ^ 0x82BC, scale=0.13
    )
    fine = patch_density(
        source, xy + z[:, None] * [-1.11, 0.82], seed ^ 0x33BF, scale=0.037
    )
    field = 0.77 * coarse + 0.23 * fine
    cover = smoothstep(np.clip((field + 0.77 * colonization - 0.68) / 0.45, 0, 1))
    depth = body.heights(source, xy) - vertices[:, 2]
    light = np.exp(-0.68 * extinction * np.maximum(0, depth))
    return np.asarray(cover * light, dtype="f4")
