"""Sub-grid erosion on evidenced sandy scarps."""

import numpy as np
import shapely

from outshine.terrain.lattice import axes, terrain_height
from outshine.terrain.surface_relief import refine_surface_relief
from outshine.vegetation.plant_sites import patch_density
from outshine.world.road_terrain import metres_at


def transition(value, start, end):
    t = np.clip((value - start) / (end - start), 0, 1)
    return t * t * (3 - 2 * t)


def scarp_grade(source, xy, probe_offset):
    probes = np.concatenate((xy - probe_offset, xy + probe_offset))
    uphill, downhill = source.covered_height(probes).reshape(2, -1)
    grade = (uphill - downhill) / 16.0
    return np.where(np.isfinite(grade), grade, 0.0)


def scarp_habitat(source, area, probe_offset, grade_floor):
    if area.is_empty:
        return area
    lower, upper = np.asarray(area.bounds).reshape(2, 2)
    step = 14.0
    axes = (
        np.arange(np.floor(lo / step) * step, hi, step)
        for lo, hi in zip(lower, upper, strict=True)
    )
    xy = np.stack(np.meshgrid(*axes), axis=-1).reshape(-1, 2)
    grade = scarp_grade(source, xy, probe_offset)
    xy = xy[grade >= grade_floor + 0.02]
    cells = shapely.box(*(xy - step / 2).T, *(xy + step / 2).T)
    return area.intersection(shapely.union_all(cells).buffer(6.0, quad_segs=4))


def sand_scarp_relief(mesh, source, sand, extent, seed, recipe, reserve):
    origin = np.array([source.lon, source.lat])
    anchor = np.asarray(recipe.anchor_lonlat)
    downslope = np.array(
        [
            np.sin(np.deg2rad(recipe.downslope_deg)),
            np.cos(np.deg2rad(recipe.downslope_deg)),
        ]
    )
    cross_slope = np.array([-downslope[1], downslope[0]])
    across_scale = metres_at(anchor[1]) * cross_slope
    centre = np.array(extent.centroid.coords[0])
    reach = 0.5 * max(np.ptp(np.reshape(extent.bounds, (2, 2)), axis=0))
    sand_domain = sand.intersection(extent).buffer(-0.65, quad_segs=4)
    probe_offset = 8.0 * downslope
    habitat = scarp_habitat(source, sand_domain, probe_offset, recipe.min_grade)
    if habitat.is_empty:
        return mesh
    rim = habitat.boundary

    def displacement(points, distance_to_boundary, _):
        xy = points[:, :2]
        sites = shapely.points(xy)
        edge = np.minimum(
            shapely.distance(sites, rim), distance_to_boundary(xy, 5.0)
        )
        fade = transition(edge, 0.65, 5.0)
        active = fade > 0
        result = np.zeros(len(xy))
        if active.any():
            q = xy[active]
            grade = scarp_grade(source, q, probe_offset)
            influence = transition(grade, recipe.min_grade, recipe.min_grade + 0.07)
            lonlat = origin + q / source.metres
            result[active] = (
                fade[active]
                * influence
                * sand_incision(
                    source, q, (lonlat - anchor) @ across_scale, recipe, seed
                )
            )
        return result

    return refine_surface_relief(
        mesh,
        centre,
        displacement,
        reach_m=reach,
        step_m=1.4,
        clearance_m=0.65,
        reserve=reserve,
        habitat=habitat,
    )


def sand_incision(source, xy, across_m, recipe, seed):
    """Cut irregular gullies running with the dominant drainage direction."""
    spacing = recipe.channel_spacing_m
    warp = patch_density(source, xy, seed ^ 0xC9A1, scale=25) - 0.5
    bank = patch_density(source, xy, seed ^ 0x19DB, scale=8.5)
    cell = (across_m + 0.5 * spacing * warp) / spacing
    bands = np.floor(cell).astype(np.int64)[:, None] + [-1, 0, 1]
    marks = bands.astype(np.uint32) ^ np.uint32(seed & 0xFFFFFFFF)
    marks = (marks ^ (marks >> 16)) * np.uint32(0x7FEB352D)
    marks = (marks ^ (marks >> 15)) * np.uint32(0x846CA68B)
    marks = (marks ^ (marks >> 16)) / 2**32
    centres = bands + 0.11 + 0.78 * marks
    distance = spacing * np.abs(cell[:, None] - centres)
    widths = (0.155 + 0.12 * marks) * spacing * (0.58 + 0.71 * bank[:, None])
    bed = np.max(1 - transition(distance / widths, 0.08, 1), axis=1)
    erodible = patch_density(source, xy, seed ^ 0x75F1, scale=33)
    incision = (0.22 + 0.78 * transition(erodible, 0.23, 0.72)) * bed
    rubble = patch_density(source, xy, seed ^ 0x48BC, scale=3.6)
    return recipe.incision_m * (-incision + 0.25 * (rubble - 0.5))


def exposed_clay_weights(vertices, lattice, source, seed):
    xyz = np.asarray(vertices)
    result = np.zeros(len(xyz), dtype="f4")
    east, north = axes(lattice)
    xy = xyz[:, :2]
    inside = np.all(xy > (east[0], north[0]), axis=1) & np.all(
        xy < (east[-1], north[-1]), axis=1
    )
    q = xy[inside]
    cut = terrain_height(lattice, q) - xyz[inside, 2]
    cap = 0.20 + 0.31 * patch_density(source, q, seed ^ 0xE571, scale=21)
    result[inside] = 0.86 * transition(cut - cap, 0.0, 0.36)
    return result
