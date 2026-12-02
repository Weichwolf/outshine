"""Weathered granite blocks fitted to observed coastal formations."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.terrain.concretions import carved_concretion
from outshine.terrain.granodiorite import cube_surface
from outshine.terrain.ground_surface import ROUTE_MATERIALS, indexed_surface_elevations
from outshine.terrain.rock_support import rock_field_mesh
from outshine.terrain.sandstone_talus import SOIL_SUPPORT
from outshine.vegetation.open_cover import mesh_footprint, planting_surface
from outshine.water.shore_grade import smoothstep
from outshine.water.water_bed import bed_contact_height

COASTAL_GRANITE = "weathered coastal granite rock"
TIDAL_GRANITE = "wave-washed coastal granite"
REACH_M = 205.0
SHORE_REACH_M = 26.0
ROOT_SAMPLES = np.array([[0, 0], [1, 0], [-1, 0], [0, 1], [0, -1]])
SUPPORT_MATERIALS = (*SOIL_SUPPORT, "sand", "wetland")


def bearing_axes(bearing_deg):
    angle = np.deg2rad(bearing_deg)
    sine, cosine = np.sin(angle), np.cos(angle)
    return np.array([[sine, cosine], [-cosine, sine]])


def carved_block(record, seed):
    """Return the closed block in local XY with height normalized to [0, 1]."""
    radii = np.array([record.radius_along_m, record.radius_across_m])
    cube, faces = cube_surface(24 if radii.max() > 2 else 14)
    rng = np.random.default_rng(seed ^ record.identifier)
    power = 4.8 - 2.4 * record.roundness
    direction = cube / np.sum(abs(cube) ** power, axis=1, keepdims=True) ** (1 / power)
    azimuth = np.arctan2(direction[:, 1], direction[:, 0])
    height = (direction[:, 2] + 1) * 0.5
    angle = azimuth + 0.15 * height + 0.11 * np.sin(4 * height)
    count = rng.integers(7, 12)
    waves = np.arange(count) * (2 * np.pi / count)
    waves += rng.uniform(-0.23, 0.23, count)
    phase = rng.uniform(0, 2 * np.pi)
    cuts = np.exp((np.cos(angle[:, None] + phase - waves) - 1) / 0.008)
    groove_envelope = np.sin(np.pi * height) ** 0.65
    grooves = (cuts @ rng.uniform(0.35, 1.0, count)) * groove_envelope
    lobes = np.sin(3 * azimuth + phase + 6 * height)
    lobes += 0.68 * np.sin(direction @ [4.6, -3.9, 4.8] - phase)
    relief = 0.074 * lobes * groove_envelope
    scale = (1 + relief) * (1 - 0.12 * record.fluting * grooves)
    profile = direction[:, :2] * scale[:, None]
    profile += rng.uniform(-0.24, 0.24, 2) * (height - 0.52)[:, None]
    height += height**1.6 * (direction[:, :2] @ rng.uniform(-0.13, 0.13, 2))
    height /= height.max()
    xy = (profile * radii) @ bearing_axes(record.bearing_deg)
    return xy, height, faces


def fit_boulder(record, xy, ground_at, bed_at, source, coast, reserved, seed):
    joint = None
    septarian = record.profile == "septarian"
    if septarian:
        offset, station, faces, joint = carved_concretion(record, seed)
        offset = offset @ bearing_axes(record.bearing_deg)
    else:
        offset, station, faces = carved_block(record, seed)
    points = xy + offset
    footprint = shapely.MultiPoint(points).convex_hull
    if footprint.intersects(reserved):
        return None
    radii = np.array([record.radius_along_m, record.radius_across_m])
    samples = xy + (0.60 * ROOT_SAMPLES * radii) @ bearing_axes(record.bearing_deg)
    levels = ground_at(samples)
    water_level = -np.inf
    if coast is not None and coast.footprint.intersects(footprint):
        wet = shapely.intersects_xy(coast.footprint, *samples.T)
        if not record.intertidal or coast.footprint.boundary.distance(footprint) > SHORE_REACH_M:
            return None
        levels[wet] = bed_at(samples[wet])
        water_level = coast.heights(source, xy[None, :])[0]
    if not np.isfinite(levels[0]):
        return None
    lowest = levels[np.isfinite(levels)].min()
    if septarian:
        # Use the exposed height above sediment so a rise in water can submerge it.
        top = levels[0] + record.height_m
        bottom = min(lowest - 0.10 * radii.min(), top - 1.85 * radii.min())
    else:
        bottom = lowest - min(1.20, 0.28 + 0.13 * record.height_m)
        top = max(levels[0], water_level) + record.height_m
        # Flatten the lower curve so the broadest part meets the terrain.
        station = station**1.90
    vertices = np.column_stack((points, bottom + (top - bottom) * station))
    return (vertices, faces), footprint, joint


def observed_coastal_rocks(
    atlas, source, surfaces, eye, water_bodies, seed, *, profile, lagoons=None,
    sediment=None, surveyed=None,
):
    if atlas is None:
        return None
    observations = []
    for record in atlas.coastal_boulders:
        if record.profile != profile:
            continue
        xy = source.metric(record.longitude, record.latitude)[0]
        if np.linalg.norm(xy - eye) < REACH_M:
            observations.append((record, xy))
    if not observations:
        return None
    reach = REACH_M + max(max(row.radius_along_m, row.radius_across_m) for row, _ in observations)
    ground = planting_surface(surfaces, eye, SUPPORT_MATERIALS, reach=reach)
    if ground is None:
        return None
    ground_elevation = indexed_surface_elevations(ground)

    def ground_at(xy):
        heights = ground_elevation(xy)
        return np.where(np.isfinite(heights), heights, np.nan)

    route = planting_surface(surfaces, eye, ROUTE_MATERIALS, reach=reach)
    reservations = [mesh_footprint(route).buffer(0.28)] if route is not None else []
    reservations.extend(geometry for layer, geometry, _ in source.features if layer == "building")
    reserved = shapely.union_all(reservations)
    coast = next((body for body in water_bodies if body.water_class == "ocean"), None)
    extent = shapely.MultiPoint([xy for _, xy in observations]).convex_hull
    bed_bodies = water_bodies if sediment is not None else (coast,) if coast else ()
    bed_at = bed_contact_height(
        source, bed_bodies, extent, ground_at, lagoons=lagoons, sediment=sediment, seed=seed,
        surveyed=surveyed,
    )
    blocks, outlines, records, joints = [], [], [], []
    for record, xy in observations:
        placed = fit_boulder(record, xy, ground_at, bed_at, source, coast, reserved, seed)
        if placed is not None:
            mesh, footprint, joint = placed
            blocks.append(mesh)
            outlines.append(footprint)
            records.append(record)
            if joint is not None:
                joints.append(joint)
    if not blocks:
        return None
    field = rock_field_mesh(blocks, shapely.union_all(outlines))
    return replace(field, blocks=tuple(records), blend=np.concatenate(joints) if joints else None)


def tidal_weathering(source, vertices, water_bodies):
    """Blend pale washed stone around recurring water contact and splash."""
    coast = next((body for body in water_bodies if body.water_class == "ocean"), None)
    if coast is None:
        return None
    xy = vertices[:, :2]
    to_shore = shapely.distance(shapely.points(xy), coast.footprint.boundary)
    contact = coast.heights(source, xy)
    above = vertices[:, 2] - contact
    wash = smoothstep(np.clip((above + 0.85) / 0.9, 0, 1))
    spray = 1 - smoothstep(np.clip((above - 0.6) / 1.55, 0, 1))
    reach = 1 - smoothstep(np.clip((to_shore - 2.7) / 9.0, 0, 1))
    return (0.87 * wash * spray * reach).astype("f4")
