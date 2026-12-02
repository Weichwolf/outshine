"""Rock-attached giant kelp with buoyed fronds and a floating canopy."""

import numpy as np
import shapely

from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.macrocystis.pyrifera import (
    CANOPY_BLADE_REACH_M,
    KelpMeshes,
    WaterColumn,
    draw_canopy,
    draw_frond,
    draw_holdfast,
    draw_surface_frond,
)
from outshine.water.shore_grade import smoothstep

REACH_M = 32.0
MAX_SPREAD_M = 2.8


def kelp_contacts(source, body, bed, exclusion, eye, seed, survey):
    recipe = survey.recipe["kelp"]
    shallow, deep = map(float, recipe["depth_m"])
    density = float(recipe["holdfasts_per_m2"])
    if not (0 < shallow < deep < np.inf and 0 < density < np.inf):
        raise ValueError(
            "kelp requires ordered finite depths and positive finite density"
        )
    habitat = body.footprint.difference(exclusion).buffer(-MAX_SPREAD_M)
    sites = tuple(tile_sites(source, eye, REACH_M, seed, density=density, cell_size=4))
    if habitat.is_empty or not sites or not len(bed[1]):
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
    eligible = shapely.contains_xy(habitat, *xy.T) & survey.kelp_eligible(xy)
    xy, marks = xy[eligible], marks[eligible]
    if not len(xy):
        return
    bottom = indexed_surface_elevations(bed)
    floors = bottom(xy)
    levels = body.heights(source, xy)
    depths = levels - floors
    depth_band = (depths > shallow) & (depths < deep)
    xy, marks, floors, levels, depths = (
        values[depth_band] for values in (xy, marks, floors, levels, depths)
    )
    rock = survey.substrate.sample(source, xy, attachment=True)
    patch = patch_density(source, xy, seed ^ 0xB1D2, scale=0.70)
    margin = np.minimum(depths - shallow, deep - depths)
    cover = rock * (0.48 + 0.52 * patch) * smoothstep(np.clip(margin / 1.1, 0, 1))
    keep = marks[:, 2] < cover
    for root, floor, level, mark in zip(
        xy[keep], floors[keep], levels[keep], marks[keep], strict=True
    ):
        yield (
            root,
            floor,
            level,
            np.random.default_rng(seed ^ int(mark[1] * 2**32)),
            bottom,
        )


def kelp_meshes(
    source, body, bed, exclusion, eye, seed, survey, *, detail=None, canopy_detail=None
):
    above, below = KelpMeshes(), KelpMeshes()
    recipe = survey.recipe["kelp"]
    growth = recipe.get("growth")
    boundary = None
    surface_depth = None
    holdfast_diameter = None
    if growth is not None:
        few, typical, many = growth["surface_fronds"]
        shortest, longest = growth["longest_surface_frond_m"]
        if not (
            all(type(value) is int for value in (few, typical, many))
            and 1 <= few <= typical <= many
            and few < many <= 64
            and 0 < shortest < longest <= REACH_M / 2
        ):
            raise ValueError("kelp growth requires bounded frond counts and lengths")
        if "holdfast_diameter_m" in growth:
            holdfast_diameter = tuple(map(float, growth["holdfast_diameter_m"]))
            smallest, largest = holdfast_diameter
            if not 0 < smallest <= largest < np.inf:
                raise ValueError("kelp requires ordered positive finite holdfast diameters")
        surface_depth = growth.get("surface_depth")
        if surface_depth is not None:
            shallow, deep = map(float, recipe["depth_m"])
            fade_start, fade_end = map(float, surface_depth["fade_m"])
            deep_fraction = float(surface_depth["deep_fraction"])
            if not (
                0 < shallow <= fade_start < fade_end <= deep < np.inf
                and 0 <= deep_fraction <= 1
            ):
                raise ValueError("kelp surface depth fade must fit within the habitat depths")
        boundary = body.footprint.difference(exclusion).boundary
    else:
        detail = None
    water_column = None if detail is None else WaterColumn()

    for root, floor, level, rng, bottom in kelp_contacts(
        source, body, bed, exclusion, eye, seed, survey
    ):
        crown = draw_holdfast(
            below, root, floor, rng, bottom, diameter_m=holdfast_diameter
        )
        heading = rng.uniform(0, 2 * np.pi)
        if boundary is None:
            mature = 3
            count = rng.integers(3, 8)
        else:
            mature = round(rng.triangular(few, typical, many))
            count = mature + rng.integers(2, 7)
            longest_length = rng.uniform(shortest, longest)
            clearance = boundary.distance(shapely.Point(root))
            if surface_depth is not None:
                depth_fraction = np.clip(
                    (level - floor - fade_start) / (fade_end - fade_start), 0, 1
                )
                mature = round(
                    mature * (1 - (1 - deep_fraction) * smoothstep(depth_fraction))
                )
        for index in range(count):
            azimuth = heading + 2.39996 * index + rng.uniform(-0.48, 0.48)
            displacement = rng.uniform(0.016, 0.038)
            base = crown + displacement * np.array(
                [np.cos(azimuth), np.sin(azimuth), -0.25]
            )
            tip = draw_frond(
                below,
                base,
                level,
                azimuth,
                rng,
                mature=index < mature,
                water_column=water_column,
            )
            if index >= mature:
                continue
            if boundary is None:
                draw_canopy(above, below, tip, azimuth, level, rng, canopy_detail)
                continue
            fraction = 1 if index == 0 else rng.uniform(0.10, 0.88)
            span = clearance - np.linalg.norm(tip[:2] - root) - CANOPY_BLADE_REACH_M
            length = min(longest_length * fraction, span)
            direction = heading + rng.uniform(-0.92, 0.92)
            if length >= 0.25:
                draw_surface_frond(
                    above, below, tip, level, direction, length, rng, canopy_detail
                )
            else:
                draw_canopy(above, below, tip, direction, level, rng, canopy_detail)
    if water_column is not None:
        water_column.emit(below, detail)
    return above.assemble(), below.assemble()
