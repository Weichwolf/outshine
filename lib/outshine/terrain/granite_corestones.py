"""Rounded blocks fitted to registered granite exposures on land."""

from dataclasses import replace
from hashlib import blake2s

import numpy as np
import shapely

from outshine.geometry.geodesy import metres_at

from .granodiorite import coordinates, rounded_block
from .jointed_granite import granite_clearance
from .rock_support import rock_field_mesh, rock_support
from .sandstone_talus import SOIL_SUPPORT, TalusBlock

GRANITE_CORESTONES = "rounded-granite-blocks"
REACH_M = 180.0


def fit_corestone(outline, height_at, clearance, source, seed):
    coordinates_ll = shapely.to_wkb(shapely.normalize(outline), byte_order=1)
    identifier = int.from_bytes(blake2s(coordinates_ll, digest_size=8).digest(), "little")
    origin = np.array(outline.centroid.coords[0])
    centre = source.metric(*origin)[0]
    metres = metres_at(origin[1])
    local = shapely.transform(outline, lambda points: (points - origin) * metres)
    corners = np.asarray(local.minimum_rotated_rectangle.exterior.coords)
    edges = np.diff(corners, axis=0)[:2]
    lengths = np.linalg.norm(edges, axis=1)
    if lengths.min() < 0.35:
        return None
    major, minor = np.argsort(lengths)[::-1]
    along, across = lengths[[major, minor]] * 0.5
    east, north = edges[major]
    bearing = np.arctan2(north, east) % np.pi
    rng = np.random.default_rng(identifier ^ seed)
    rise = across * rng.uniform(0.89, 1.53)
    radii = np.array([along, across, rise * 0.5])
    vertices, faces = rounded_block(
        np.zeros(3), radii, bearing, rng,
        divisions=18 if along > 1.5 else 12, powers=(2.65, 3.55),
    )
    scale = source.metres / metres
    vertices[:, :2] = centre + vertices[:, :2] * scale
    footprint = shapely.MultiPoint(vertices[:, :2]).convex_hull
    if not clearance.covers(footprint):
        return None
    probes = np.array([[0, 0], [0.55, 0], [-0.55, 0], [0, 0.55], [0, -0.55]])
    c, s = np.cos(bearing), np.sin(bearing)
    probes = centre + ((probes * radii[:2]) @ [[c, s], [-s, c]]) * scale
    ground = height_at(probes)
    if not np.isfinite(ground).all():
        return None
    bottom = ground.min() - 0.20 * across
    top = ground[0] + rise
    z = vertices[:, 2]
    station = (z - z.min()) / np.ptp(z)
    vertices[:, 2] = bottom + (top - bottom) * station**1.45
    block = TalusBlock(
        identifier, (*centre, (bottom + top) * 0.5), (along, across, (top - bottom) * 0.5),
    )
    return (vertices, faces), footprint, block


def granite_corestones(atlas, source, surfaces, eye, seed, *, exclusion):
    if atlas is None:
        return None
    window = shapely.box(*(eye - REACH_M), *(eye + REACH_M))
    lon, lat = coordinates(source, np.asarray(window.bounds).reshape(2, 2))
    domain = shapely.box(lon[0], lat[0], lon[1], lat[1])
    outlines = [
        outline
        for profile, area in atlas.rock_outcrops(domain) if profile == GRANITE_CORESTONES
        for outline in shapely.get_parts(area)
        if domain.covers(outline.centroid)
    ]
    if not outlines:
        return None
    reserved = shapely.union_all((exclusion, granite_clearance(atlas, source, window)))
    support = rock_support(surfaces, eye, REACH_M + 10.0, reserved, materials=SOIL_SUPPORT)
    if support is None:
        return None
    height_at, clearance = support
    fitted = [
        fitted for outline in outlines
        if (fitted := fit_corestone(outline, height_at, clearance, source, seed)) is not None
    ]
    if not fitted:
        return None
    meshes, footprints, blocks = zip(*fitted, strict=True)
    return replace(rock_field_mesh(meshes, shapely.union_all(footprints)), blocks=blocks)
