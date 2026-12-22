"""Resolve coherent lava relief on fitted natural terrain."""

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import index_triangles
from outshine.geometry.segment_crossings import segment_index
from outshine.materials.detail_coordinates import DetailFrame
from outshine.terrain.natural_relief import (
    GRADE_REACH_M,
    TARGET_ERROR_PIXELS,
    TerrainRelief,
    grade_difference,
    natural_surface_reliefs,
    relief_contacts,
)
from outshine.terrain.rock_fracture import cliff_marks
from outshine.terrain.surface_relief import (
    indexed_boundary_distance,
    refine_surface_reliefs,
)
from outshine.terrain.volcanic import (
    BASALT_BANK_FORM,
    BLOCK_LAVA_FORM,
    EXPOSED_VOLCANIC_COVER,
    coherent_lava_footprint,
)
from outshine.vegetation.landscape_cover import smooth_ramp
from outshine.vegetation.plant_sites import patch_density

BANK_REACH_M = 52.0
BANK_SPAN_M = 6.2
CONTACT_M = 0.12
MAX_RELIEF_M = 0.52
BANK_MATERIALS = ("ground", "bare rock", "grass", "meadow", "scrub", "scree")
BLOCK_LAVA_RELIEF = TerrainRelief(
    115.0, 2.2, (), 0.46, 0.13, 1.1, adaptive_levels=2, height_error_m=0.032,
)


def block_lava_field(source, xy, _grade, recipe, seed):
    lobes = patch_density(source, xy, seed ^ 0x5DD1, scale=0.62)
    plates = patch_density(source, xy, seed ^ 0x51E8, scale=0.25)
    clinker = patch_density(source, xy, seed ^ 0x6B6F, scale=0.12)
    # Broken flow fronts retain broad relief between individual loose clasts.
    broken = smooth_ramp(0.63 * lobes + 0.37 * plates, 0.36, 0.67)
    seams = 1 - smooth_ramp(abs(clinker - 0.48), 0.015, 0.16)
    relief = recipe.broad_m * (broken - 0.43) - recipe.narrow_m * seams
    detail = getattr(source, "terrain_detail", None)
    if (
        getattr(detail, "max_native_relief_m", None) is not None
        and max(getattr(detail, "spacing", (np.inf,))) <= 2
    ):
        relief *= 1 - source.raster_coverage(xy)
    return relief


def refine_block_lava(atlas, source, local, centre, focal, altitude_m, seed):
    if atlas is None or BLOCK_LAVA_FORM not in atlas.geology_forms:
        return {}
    recipe = BLOCK_LAVA_RELIEF
    habitat = coherent_lava_footprint(
        atlas, source, recipe.reach_m + np.max(abs(centre)), form=BLOCK_LAVA_FORM,
        land_classes=EXPOSED_VOLCANIC_COVER,
    )
    if habitat.is_empty:
        return {}
    meshes = {name: local[name] for name in BANK_MATERIALS if name in local}
    reserve, exclusion = relief_contacts(
        local, centre, recipe.reach_m, meshes, recipe.broad_m,
        exclusion=local.support.shore.protection.footprint,
    )
    refined = natural_surface_reliefs(
        meshes, source, centre, focal, altitude_m, seed, recipe,
        reserve=reserve, exclusion=exclusion, habitat=habitat, field=block_lava_field,
    )
    return {name: mesh for name, mesh in refined.items() if mesh is not meshes[name]}


def lava_ledge_relief(source, points, seed):
    """Redistribute the bank's vertical rise into irregular shelves and risers."""
    xy = points[:, :2]
    lobes = patch_density(source, xy, seed ^ 0x9C41, scale=0.54)
    joints = patch_density(source, xy, seed ^ 0xE33A, scale=0.23)
    elevation = points[:, 2] + source.datum + 0.59 * (lobes - 0.5) + 0.27 * (joints - 0.5)
    spacing = 1.06
    cell = np.floor(elevation / spacing).astype(np.int64)
    candidates = cell[:, None] + [-1, 0, 1, 2]
    sills = spacing * (candidates + 0.50 * (cliff_marks(candidates, seed ^ 0x7285) - 0.5))
    row = np.arange(len(elevation))
    bed = np.count_nonzero(sills <= elevation[:, None], axis=1) - 1
    low, high = sills[row, bed], sills[row, bed + 1]
    thickness = high - low
    phase = (elevation - low) / thickness
    middle = 0.48 + 0.17 * (cliff_marks(candidates[row, bed], seed ^ 0x1CB8) - 0.5)
    shelf = smooth_ramp(phase, middle - 0.17, middle + 0.17)
    # Keep broad flow lobes and offset the edges across joints and uneven weathering.
    strength = 0.73 + 0.25 * smooth_ramp(joints, 0.16, 0.73)
    relief = strength * thickness * (shelf - phase)
    return np.clip(relief, -MAX_RELIEF_M, MAX_RELIEF_M)


def basalt_bank_relief(atlas, source, local, centre, focal, altitude_m, seed):
    shore = local.support.shore
    if atlas is None or BASALT_BANK_FORM not in atlas.geology_forms or not shore.contacts:
        return {}
    contacts = tuple(
        (body, boundary)
        for body, boundary in zip(shore.bodies, shore.contacts, strict=True)
        if not boundary.is_empty and body.water_class not in ("ocean", "swimming_pool")
    )
    if not contacts:
        return {}
    radius = BANK_REACH_M + np.max(abs(centre))
    basalt = coherent_lava_footprint(atlas, source, radius, form=BASALT_BANK_FORM)
    bodies, boundaries = zip(*contacts, strict=True)
    habitat = basalt.intersection(shapely.union_all(boundaries).buffer(BANK_SPAN_M))
    window = shapely.box(*(centre - BANK_REACH_M), *(centre + BANK_REACH_M))
    if not habitat.intersects(window):
        return {}
    meshes = {name: local[name] for name in BANK_MATERIALS if name in local}
    reserve, exclusion = relief_contacts(
        local, centre, BANK_REACH_M + 2.0, meshes, MAX_RELIEF_M,
        exclusion=shore.protection.footprint,
    )
    coast, owners = segment_index(boundaries)
    habitat_distance = indexed_boundary_distance(habitat.boundary)

    def displacement(points, distance_to_boundary, sample):
        xy, height = points[:, :2], points[:, 2]
        edge = distance_to_boundary(xy, 2.0)
        grade = grade_difference(points, sample, distance_to_boundary, edge)
        slope = np.linalg.norm(grade, axis=1) / (2 * GRADE_REACH_M)
        contact = smooth_ramp(edge, CONTACT_M, 0.8)
        contact *= smooth_ramp(habitat_distance(xy, 1.4), 0.0, 1.4)
        amount = contact * smooth_ramp(slope, 0.44, 0.96)
        result = np.zeros(len(xy))
        hits, coast_distance = coast.query_nearest(
            shapely.points(xy[amount > 0]), max_distance=BANK_SPAN_M,
            all_matches=False, return_distance=True,
        )
        rows, segments = hits
        rows = np.flatnonzero(amount > 0)[rows]
        nearest = owners[segments]
        for owner in np.unique(nearest):
            use = nearest == owner
            site = rows[use]
            rise = height[site] - bodies[owner].heights(source, xy[site])
            wet = smooth_ramp(rise, 0.12, 0.60) * smooth_ramp(coast_distance[use], CONTACT_M, 0.8)
            relief = amount[site] * wet * lava_ledge_relief(source, points[site], seed)
            result[site] = np.maximum(relief, -np.maximum(rise - 0.06, 0.0))
        return result

    def taper(xy):
        return 1 - smooth_ramp(np.linalg.norm(xy - centre, axis=1), 35.0, BANK_REACH_M)

    refined = refine_surface_reliefs(
        meshes, centre, displacement, reach_m=BANK_REACH_M, step_m=0.98,
        clearance_m=CONTACT_M, reserve=reserve, exclusion=exclusion, habitat=habitat,
        frame=DetailFrame.from_source(source), taper=taper,
        adaptive_projection=(focal, altitude_m, TARGET_ERROR_PIXELS, 2), height_error_m=0.045,
    )
    return {name: index_triangles(*mesh) for name, mesh in refined.items() if mesh is not meshes[name]}
