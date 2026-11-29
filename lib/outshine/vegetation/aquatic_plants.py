"""Place surveyed submerged growth forms on the rendered freshwater bed."""

from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely

from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.vegetation.aquatic_shoots import submerged_shoot
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.water.shore_grade import smoothstep

REACH_M = 27
SURFACE_GAP_M = 0.10
VARIANTS = 6


@dataclass(frozen=True)
class AquaticForm:
    name: str
    depth: tuple[float, float]
    shoots_per_m2: float

    @cached_property
    def variants(self):
        return tuple(submerged_shoot(self.name, i) for i in range(VARIANTS))


def aquatic_profiles(recipes):
    return {
        (row["water_class"], str(row["source_id"])): tuple(
            AquaticForm(form["form"], tuple(form["depth_m"]), form["shoots_per_m2"])
            for form in row["forms"]
        )
        for row in recipes
    }


def aquatic_batches(source, body, mesh, exclusion, centre, seed, forms, optics):
    habitat = body.footprint.difference(exclusion)
    if habitat.is_empty or not forms or not len(mesh[1]):
        return
    if habitat.distance(shapely.Point(centre)) >= REACH_M:
        return
    sample_bed = indexed_surface_elevations(mesh)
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
        )


def planted_form(source, body, sample_bed, habitat, centre, seed, form, optics):
    sites = list(
        tile_sites(
            source, centre, REACH_M, seed, density=form.shoots_per_m2, cell_size=4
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
    depth_weight = smoothstep(np.clip((depth - shallow) / 0.32, 0, 1))
    depth_weight *= smoothstep(np.clip((deep - depth) / 0.75, 0, 1))
    light = np.clip(np.exp(-optics.extinction[1] * depth) / 0.35, 0, 1)
    patch = 0.64 * patch_density(source, xy, seed, scale=0.63)
    patch += 0.36 * patch_density(source, xy, seed ^ 6647, scale=0.23)
    occupancy = smoothstep(np.clip((patch - 0.40) / 0.28, 0, 1))
    keep = marks[:, 2] < occupancy * depth_weight * light
    xy, marks, bed, depth = xy[keep], marks[keep], bed[keep], depth[keep]
    if not len(xy):
        return
    anchors = np.column_stack((xy, bed))
    clearance = shapely.distance(habitat.boundary, shapely.points(xy))
    angles = 2 * np.pi * marks[:, 0]
    variant_ids = (VARIANTS * marks[:, 1]).astype(int)
    size = 0.67 + 0.66 * ((VARIANTS * marks[:, 1]) % 1)
    for variant, geometry in enumerate(form.variants):
        v = np.concatenate([vertices for vertices, _ in geometry.values()])
        spread = np.linalg.norm(v[:, :2], axis=1).max()
        top = v[:, 2].max()
        scale = np.minimum(size, (depth - SURFACE_GAP_M) / top)
        use = (variant_ids == variant) & (scale >= 0.42) & (clearance > scale * spread)
        if use.any():
            yield (
                f"{form.name} {variant + 1}",
                geometry,
                np.column_stack((anchors[use], angles[use], scale[use])),
            )
