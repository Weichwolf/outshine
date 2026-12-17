"""Weathered granite blocks fitted to observed coastal and lake shores."""

from dataclasses import dataclass, replace
from hashlib import blake2s

import numpy as np
import shapely

from outshine.geometry.polygons import mesh_footprint
from outshine.terrain.concretions import carved_concretion
from outshine.terrain.granodiorite import cube_surface
from outshine.terrain.ground_surface import (
    ROUTE_MATERIALS,
    indexed_surface_elevations,
    terrain_triangles,
)
from outshine.terrain.rock_support import rock_field_mesh
from outshine.terrain.sandstone_talus import SOIL_SUPPORT
from outshine.vegetation.atlas import CoastalBoulder
from outshine.vegetation.open_cover import planting_surface
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.woodland_sites import spaced_sites, stem_reservations
from outshine.water.shore_grade import smoothstep
from outshine.water.water_bed import bed_contact_height, body_draft_strips, draft_strips
from outshine.water.water_surface import WaterBody

COASTAL_GRANITE = "weathered coastal granite rock"
SHEETED_GRANITE = "sheet-jointed coastal granite"
GRANITE_LICHEN = "orange coastal granite lichen"
TIDAL_GRANITE = "wave-washed coastal granite"
COASTAL_GRANITE_SURFACES = {
    base: f"{base} with coastal granite" for base in ("ground", "regional soil", "bare rock")
}
COASTAL_GRANITE_BASES = {mixed: base for base, mixed in COASTAL_GRANITE_SURFACES.items()}
COASTAL_GRANITE_FEATHER_M = 3.0
PLATFORM_LICHEN_FRACTION = 0.42
REACH_M = 205.0
SHORE_REACH_M = 26.0
VIC_GRANITE_SHORE = "vic-evc-986"
MAPPED_BLOCK_REACH_M = 1500.0
MAPPED_INTERTIDAL_REACH_M = 2.8
ROOT_SAMPLES = np.array([[0, 0], [1, 0], [-1, 0], [0, 1], [0, -1]])
SUPPORT_MATERIALS = (*SOIL_SUPPORT, "sand", "wetland")


def bearing_axes(bearing_deg):
    angle = np.deg2rad(bearing_deg)
    sine, cosine = np.sin(angle), np.cos(angle)
    return np.array([[sine, cosine], [-cosine, sine]])


def carved_block(record, seed, *, divisions=None, sheeted=False):
    """Return the closed block in local XY with height normalized to [0, 1]."""
    radii = np.array([record.radius_along_m, record.radius_across_m])
    cube, faces = cube_surface(divisions or (24 if radii.max() > 2 else 14))
    rng = np.random.default_rng(seed ^ record.identifier)
    power = 4.8 - 2.4 * record.roundness
    if sheeted:
        power += 0.52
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
    if sheeted:
        plane = height + direction[:, :2] @ rng.uniform(-0.19, 0.19, 2)
        seams = np.exp(-((plane[:, None] - [0.32, 0.56, 0.81]) / 0.036) ** 2)
        scale *= 1 - (seams @ [0.046, 0.065, 0.052]) * groove_envelope
    profile = direction[:, :2] * scale[:, None]
    profile += rng.uniform(-0.24, 0.24, 2) * (height - 0.52)[:, None]
    if sheeted:
        angle = rng.uniform(0, 2 * np.pi)
        normal = np.array([np.cos(angle), np.sin(angle)])
        fracture = rng.uniform(0.59, 0.81) + rng.uniform(-0.32, 0.32) * (height - 0.43)
        overhang = np.maximum(profile @ normal - fracture, 0)
        profile -= (0.92 * overhang)[:, None] * normal
    height += height**1.6 * (direction[:, :2] @ rng.uniform(-0.13, 0.13, 2))
    height /= height.max()
    xy = (profile * radii) @ bearing_axes(record.bearing_deg)
    return xy, height, faces


def fit_boulder(
    record, xy, ground_at, bed_at, source, coast, reserved, seed, *, divisions=None, sheeted=False,
):
    joint = None
    septarian = record.profile == "septarian"
    if septarian:
        offset, station, faces, joint = carved_concretion(record, seed)
        offset = offset @ bearing_axes(record.bearing_deg)
    else:
        offset, station, faces = carved_block(record, seed, divisions=divisions, sheeted=sheeted)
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
        if record.lake_source_id is None:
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


@dataclass(frozen=True, slots=True)
class CoastalRockSites:
    records: tuple
    xy: np.ndarray
    reserved: shapely.Geometry
    coasts: tuple[WaterBody, ...] = ()

    def rooted(self, products, bounds, source, eye, focal, seed, *, local_radius=None, surveyed=None):
        low, high = np.asarray(bounds).reshape(2, 2)
        inside = np.all((self.xy >= low) & (self.xy < high), axis=1)
        if local_radius is not None:
            inside &= np.any((self.xy < -local_radius) | (self.xy >= local_radius), axis=1)
        owners = np.flatnonzero(inside)
        if not len(owners):
            return None
        points = self.xy[owners]
        # Restrict the support index to faces near the selected blocks.
        minimum, maximum = points.min(axis=0) - 12, points.max(axis=0) + 12
        support = []
        for name, vertices, faces in products:
            if name not in (*SUPPORT_MATERIALS, "regional soil", "regional wood") or not len(faces):
                continue
            vertices, faces = np.asarray(vertices), np.asarray(faces)
            triangles = terrain_triangles(faces) if faces.shape[1] == 4 else faces
            xy = vertices[triangles, :2]
            keep = np.all((xy.max(axis=1) >= minimum) & (xy.min(axis=1) <= maximum), axis=1)
            if keep.any():
                support.append(indexed_surface_elevations((vertices, triangles[keep])))
        if not support and not self.coasts:
            return None

        def ground_at(xy):
            return (
                np.maximum.reduce([sample(xy) for sample in support])
                if support else np.full(len(xy), -np.inf)
            )

        bed_at = bed_contact_height(
            source, self.coasts,
            shapely.box(*minimum, *maximum), ground_at, seed=seed, surveyed=surveyed,
        )
        owners_at_shore = (
            shapely.STRtree([coast.footprint for coast in self.coasts]).nearest(
                shapely.points(points)
            )
            if self.coasts else np.full(len(points), -1)
        )
        blocks, outlines, records = [], [], []
        for index, point, coast_index in zip(owners, points, owners_at_shore, strict=True):
            record = self.records[index]
            projected = focal * record.radius_along_m / max(np.linalg.norm(point - eye), 1)
            if projected < 0.75:
                continue
            divisions = 20 if projected > 35 else 12 if projected > 8 else 8
            placed = fit_boulder(
                record, point, ground_at, bed_at, source,
                self.coasts[coast_index] if coast_index >= 0 else None, self.reserved, seed,
                divisions=divisions, sheeted=True,
            )
            if placed is not None:
                mesh, footprint, _ = placed
                blocks.append(mesh)
                outlines.append(footprint)
                records.append(record)
        if not blocks:
            return None
        return replace(
            rock_field_mesh(blocks, shapely.union_all(outlines)), blocks=tuple(records),
        )


def mapped_granite_sites(source, area, eye, seed, *, receipts, features, exclusion, coasts):
    if area is None or area.is_empty:
        return None
    domain = area.intersection(shapely.Point(eye).buffer(MAPPED_BLOCK_REACH_M + 15))
    built = (feature for feature in features if feature[0] != "water")
    extent = domain.buffer(10)
    ocean = shapely.union_all([coast.footprint for coast in coasts])
    deep_water = ocean.intersection(extent).buffer(-MAPPED_INTERTIDAL_REACH_M)
    reserved = shapely.union_all((stem_reservations(built, extent, margin=0.55), exclusion, deep_water))
    planting = domain.difference(reserved)
    stamps = list(tile_sites(
        source, eye, MAPPED_BLOCK_REACH_M + 15, seed ^ 0xED60,
        density=0.022, cell_size=12, receipts=receipts, footprint=planting,
    ))
    if not stamps:
        return None
    xy, marks = (np.concatenate(parts) for parts in zip(*stamps, strict=True))
    patch = patch_density(source, xy, seed ^ 0x266B, scale=2.6)
    radii = 0.66 + 5.9 * marks[:, 2] ** 2.65
    points = shapely.points(xy)
    available = np.inf if reserved.is_empty else shapely.distance(points, reserved)
    exposed = shapely.distance(points, area.boundary)
    keep = (marks[:, 0] < 0.21 + 0.72 * patch) & (available > 1.12 * radii)
    keep &= exposed > 0.60 * radii
    xy, marks, radii = xy[keep], marks[keep], radii[keep]
    spaced = spaced_sites(xy, -radii + 0.08 * marks[:, 1], 1.72 * radii)
    xy, marks, radii = xy[spaced], marks[spaced], radii[spaced]
    lonlat = np.array([source.lon, source.lat]) + xy / source.metres
    records = []
    for (lon, lat), radius, (cluster, turn, cohort) in zip(lonlat, radii, marks, strict=True):
        token = f"{lon:.8f},{lat:.8f}".encode("ascii")
        identifier = int.from_bytes(blake2s(token, digest_size=8).digest(), "little") or 1
        records.append(CoastalBoulder(
            identifier, lon, lat, radius, radius * (0.55 + 0.37 * turn),
            radius * (0.44 + 0.68 * cohort), 32 + 94 * turn,
            0.38 + 0.55 * cohort, 0.19 + 0.38 * cluster, True,
        ))
    return CoastalRockSites(tuple(records), xy, reserved, coasts)


def observed_coastal_rocks(
    atlas, source, surfaces, eye, water_bodies, seed, *, profile, lagoons=None,
    sediment=None, surveyed=None, lake=None,
):
    if atlas is None:
        return None
    observations = []
    lake_id = lake.source_id if lake is not None else None
    for record in atlas.coastal_boulders:
        if record.profile != profile or record.lake_source_id != lake_id:
            continue
        xy = source.metric(record.longitude, record.latitude)[0]
        if np.linalg.norm(xy - eye) < REACH_M:
            observations.append((record, xy))
    if not observations:
        return None
    reach = REACH_M + max(max(row.radius_along_m, row.radius_across_m) for row, _ in observations)
    ground = planting_surface(surfaces, eye, SUPPORT_MATERIALS, reach=reach)
    if ground is None and lake is None:
        return None
    ground_elevation = indexed_surface_elevations(ground) if ground is not None else None

    def ground_at(xy):
        if ground_elevation is None:
            return np.full(len(xy), np.nan)
        heights = ground_elevation(xy)
        return np.where(np.isfinite(heights), heights, np.nan)

    route = planting_surface(surfaces, eye, ROUTE_MATERIALS, reach=reach)
    reservations = [mesh_footprint(route).buffer(0.28)] if route is not None else []
    reservations.extend(geometry for layer, geometry, _ in source.features if layer == "building")
    coast = lake if lake is not None else next(
        (body for body in water_bodies if body.water_class == "ocean"), None,
    )
    extent = shapely.MultiPoint([xy for _, xy in observations]).convex_hull
    bed_bodies = water_bodies if sediment is not None else (coast,) if coast else ()
    bed_ground = ground_at
    if lake is not None:
        radius = max(max(row.radius_along_m, row.radius_across_m) for row, _ in observations)
        extent = extent.buffer(radius)
        reservations.append(surfaces.support.shore.protection.footprint)
        reservations.extend(area for area, _ in body_draft_strips(
            lake, draft_strips(source, extent), extent,
        ))
        bed_bodies = (lake,)

        def bed_ground(xy):
            # The fitted lake bed owns elevation inside its wetted footprint.
            return np.full(len(xy), np.nan)

    reserved = shapely.union_all(reservations)
    bed_at = bed_contact_height(
        source, bed_bodies, extent, bed_ground, lagoons=lagoons, sediment=sediment, seed=seed,
        surveyed=surveyed,
    )
    blocks, outlines, records, joints = [], [], [], []
    for record, xy in observations:
        divisions = None if lake is None else min(
            20, 10 + 2 * int(max(record.radius_along_m, record.radius_across_m)),
        )
        placed = fit_boulder(
            record, xy, ground_at, bed_at, source, coast, reserved, seed, divisions=divisions,
        )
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
    return tidal_wash(vertices[:, 2] - coast.heights(source, xy), to_shore)


def tidal_wash(above, to_shore):
    wash = smoothstep(np.clip((above + 0.85) / 0.9, 0, 1))
    spray = 1 - smoothstep(np.clip((above - 0.6) / 1.55, 0, 1))
    reach = 1 - smoothstep(np.clip((to_shore - 2.7) / 9.0, 0, 1))
    return (0.87 * wash * spray * reach).astype("f4")


def sheeted_granite_blend(source, vertices, water_bodies, seed):
    """Keep orange crust above the recurring wash zone in irregular colonies."""
    channels = np.zeros((len(vertices), 2), dtype="f4")
    coasts = [body for body in water_bodies if body.water_class == "ocean"]
    if not coasts:
        return channels
    xy = vertices[:, :2]
    points = shapely.points(xy)
    footprints = [body.footprint for body in coasts]
    owners = shapely.STRtree(footprints).nearest(points)
    above = vertices[:, 2].copy()
    for owner in np.unique(owners):
        selected = owners == owner
        above[selected] -= coasts[owner].heights(source, xy[selected])
    shoreline = shapely.distance(points, shapely.union_all(footprints).boundary)
    channels[:, 0] = tidal_wash(above, shoreline)
    colony = 0.66 * patch_density(source, xy, seed ^ 0xABC5, scale=0.88)
    colony += 0.34 * patch_density(source, xy, seed ^ 0x717A, scale=0.24)
    channels[:, 1] = (
        0.93
        * smoothstep(np.clip((above - 0.73) / 1.27, 0, 1))
        * (1 - smoothstep(np.clip((shoreline - 26) / 54, 0, 1)))
        * smoothstep(np.clip((colony - 0.27) / 0.40, 0, 1))
    )
    return channels
