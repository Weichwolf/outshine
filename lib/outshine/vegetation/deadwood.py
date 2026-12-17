"""Place fractured stumps within documented disturbance footprints."""

from datetime import date

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.polygons import mesh_footprint
from outshine.materials.deadwood import FRACTURE_WOOD, REMNANT_BARK, WEATHERED_WOOD
from outshine.terrain.ground_surface import (
    ROUTE_MATERIALS,
    SOIL_MATERIALS,
    indexed_surface_elevations,
)
from outshine.vegetation import AxisLevel, PlantPlan
from outshine.vegetation.fallen_wood import fitted_log
from outshine.vegetation.open_cover import planting_surface
from outshine.vegetation.plant_sites import tile_sites
from outshine.vegetation.woodland_sites import spaced_sites
from outshine.vegetation.woodland_stem import (
    InvalidTubeSurface,
    broken_tip,
    rooted_stem,
)

REACH_M = 220
ROOT_BURIAL_M = 0.045
STEM_SIDES = 48


def stump_meshes(meshes, domain, sample, position, radius, length, angle, seed):
    rng = np.random.default_rng(seed)
    bole = AxisLevel(1, length, radius, radius * rng.uniform(0.62, 0.83), bend=0.13)
    plan = PlantPlan(seed, (bole,), ())
    stem = rooted_stem(plan, domain, sample, position, angle, 1, oak=False)
    vertices = broken_tip(stem["vertices"], STEM_SIDES, 0.56 * bole.tip_radius, rng)
    exterior, fracture = stem["faces"][:-STEM_SIDES], stem["faces"][-STEM_SIDES:]
    rim = vertices[fracture[:, 2]]
    rim_angles = np.linspace(0, 2 * np.pi, STEM_SIDES, endpoint=False)
    ridges = np.maximum(np.cos(rim_angles[:, None] - rng.uniform(0, 2 * np.pi, 3)), 0)
    rim[:, 2] += radius * (ridges**18 @ np.array([1.56, 0.98, 0.64]))
    vertices[fracture[:, 2]] = rim
    # Expose jagged fibres around a recessed, darkened core.
    centre = vertices[-1].copy()
    centre[2] -= min(0.45 * radius, 0.18 * length)
    inner = 0.62 * rim + 0.38 * centre
    inner[:, 2] -= 0.38 * radius
    vertices[-1] = centre
    inner_ids = np.arange(len(vertices), len(vertices) + STEM_SIDES)
    vertices = np.vstack((vertices, inner))
    outer_a, outer_b = fracture[:, 2], fracture[:, 1]
    inner_a, inner_b = inner_ids, np.roll(inner_ids, -1)
    edge = np.stack((np.c_[inner_a, outer_b, outer_a], np.c_[inner_a, inner_b, outer_b]))
    fracture = np.c_[fracture[:, 0], inner_b, inner_a]
    centres = vertices[exterior].mean(axis=1) - position
    bearing = np.arctan2(centres[:, 1], centres[:, 0]) - angle
    height = centres[:, 2] / length
    remaining_bark = (
        height < 0.27 + 0.18 * np.cos(3 * bearing) + 0.11 * np.sin(7 * bearing)
    )
    for material, faces in (
        (WEATHERED_WOOD, np.vstack((exterior[~remaining_bark], edge.reshape(-1, 3)))),
        (REMNANT_BARK, exterior[remaining_bark]),
        (FRACTURE_WOOD, fracture),
    ):
        indices, remap = np.unique(faces, return_inverse=True)
        meshes.add(material, vertices[indices], remap.reshape(faces.shape))


def deadwood_batches(regions, source, surfaces, exclusion, utc, seed):
    meshes = MeshBuffers()
    log_meshes = MeshBuffers()
    occupied = shapely.GeometryCollection()
    origin = np.array((source.lon, source.lat))
    scene_bounds = shapely.box(-REACH_M, -REACH_M, REACH_M, REACH_M)
    for region in regions:
        if utc.date() < date.fromisoformat(region["disturbed_on"]):
            continue
        footprint = shapely.Polygon(region["footprint_lon_lat"])
        if footprint.is_empty or not footprint.is_valid:
            raise ValueError("deadwood requires a valid geographic footprint")
        domain = shapely.transform(footprint, lambda xy: (xy - origin) * source.metres)
        domain = domain.intersection(scene_bounds)
        if exclusion is not None:
            domain = domain.difference(exclusion)
        if domain.is_empty:
            continue
        lower, upper = np.array(domain.bounds).reshape(2, 2)
        centre = (upper + lower) / 2
        reach = np.linalg.norm(upper - lower) / 2 + 2
        routes = planting_surface(surfaces, centre, ROUTE_MATERIALS, reach=reach)
        if routes is not None:
            domain = domain.difference(mesh_footprint(routes))
        ground = planting_surface(surfaces, centre, SOIL_MATERIALS, reach=reach)
        if ground is None or domain.is_empty:
            continue
        sample = indexed_surface_elevations(ground)
        if "stumps_per_ha" in region:
            sites = disturbance_sites(source, domain, centre, reach, seed ^ 0x1478,
                                      region["stumps_per_ha"])
            if sites is not None:
                add_stumps(meshes, domain, sample, *sites, seed)
        if log_recipe := region.get("logs"):
            sites = disturbance_sites(source, domain, centre, reach, seed ^ 0xB157,
                                      log_recipe["logs_per_ha"])
            if sites is not None:
                occupied = add_logs(log_meshes, log_recipe, domain, sample, *sites, seed, occupied)
    if meshes:
        yield "fractured deadwood", None, meshes, np.array([[0, 0, 0, 0, 1]])
    if log_meshes:
        yield "fallen trunks", None, log_meshes, np.array([[0, 0, 0, 0, 1]])


def disturbance_sites(source, domain, centre, reach, seed, per_hectare):
    density = per_hectare / 10_000
    if not 0 < density <= 0.1:
        raise ValueError("deadwood requires a bounded density")
    candidates = list(tile_sites(
        source, centre, reach, seed, density=density, cell_size=16, footprint=domain,
    ))
    if candidates:
        return tuple(np.concatenate(rows) for rows in zip(*candidates, strict=True))
    return None


def add_stumps(meshes, domain, sample, xy, marks, seed):
    radius = 0.18 + 0.28 * marks[:, 0] ** 1.35
    length = 0.40 + 0.59 * marks[:, 2]
    height = sample(xy)
    clearance = shapely.distance(domain.boundary, shapely.points(xy))
    supported = np.flatnonzero(np.isfinite(height) & (clearance > 3.8 * radius))
    selected = supported[spaced_sites(xy[supported], marks[supported, 0], 2.6)]
    for row in selected:
        position = np.r_[xy[row], height[row] - ROOT_BURIAL_M]
        shape_seed = int(marks[row, 0] * 2**32) ^ seed
        try:
            stump_meshes(
                meshes, domain, sample, position, radius[row], length[row],
                2 * np.pi * marks[row, 1], shape_seed,
            )
        except InvalidTubeSurface:
            continue


def add_logs(meshes, recipe, domain, sample, xy, marks, seed, occupied):
    minimum, maximum = recipe["length_m"]
    bearing, spread = recipe["bearing_deg"], recipe["spread_deg"]
    if (not np.isfinite((minimum, maximum, bearing, spread)).all()
            or not 2 <= minimum <= maximum <= 22 or not 0 <= spread <= 90):
        raise ValueError("fallen trunk parameters must be finite and bounded")
    order = np.argsort(marks[:, 0], kind="stable")
    for row in order:
        rank, turn, age = marks[row]
        length = minimum + (maximum - minimum) * age
        angle = np.deg2rad(bearing + spread * (2 * turn - 1))
        radius = 0.17 + 0.034 * length * (0.42 + 0.65 * rank)
        fit = fitted_log(sample, domain, xy[row], angle, length, radius, int(rank * 2**32) ^ seed)
        if fit is None:
            continue
        footprint, vertices, surfaces = fit
        if occupied.intersects(footprint):
            continue
        occupied = occupied.union(footprint)
        for material, faces in surfaces:
            indices, remap = np.unique(faces, return_inverse=True)
            meshes.add(material, vertices[indices], remap.reshape(faces.shape))
    return occupied
