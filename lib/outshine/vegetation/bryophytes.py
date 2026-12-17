"""Fit low bryophyte mats over solved soil while preserving bare litter gaps."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.polygons import mesh_footprint
from outshine.terrain.rock_support import rock_support
from outshine.vegetation.open_cover import planting_surface
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.trunk_climbers import bole_contact
from outshine.vegetation.woodland_sites import spaced_sites
from outshine.water.shore_grade import smoothstep

MOSS_MAT = "terrestrial bryophyte mat"
BARK_MOSS = "bark bryophyte mat"
BANK_MOSS = "rock bank bryophyte mat"
BOREAL_MOSS_FLOOR = "forest floor with boreal moss"
MAT_REACH_M = 22.0
MAT_SPACING_M = 0.63
MAX_RADIUS_M = 0.31
RIM_EMBED_M = 0.011
RING_STATIONS = np.array([0.27, 0.52, 0.73, 0.88, 1.0])
RING_CORNERS = 18


def stone_moss_cover(source, xy, upward, shelter, moisture, seed):
    """Return attached mat cover on sheltered, persistent stone surfaces."""
    broad = patch_density(source, xy, seed ^ 0xAC06, scale=0.58)
    fringe = patch_density(source, xy, seed ^ 0x4D29, scale=0.16)
    patch = smoothstep(np.clip((0.76 * broad + 0.24 * fringe - 0.32) / 0.35, 0, 1))
    humid = smoothstep(np.clip((moisture - 0.49) / 0.31, 0, 1))
    stable = smoothstep(np.clip((upward - 0.19) / 0.66, 0, 1))
    return (humid * stable * shelter * patch).astype("f4")


@dataclass(frozen=True)
class MossMats:
    vertices: np.ndarray
    faces: np.ndarray
    litter: np.ndarray
    anchors: np.ndarray


def mat_topology():
    vertex = np.arange(RING_CORNERS)
    following = (vertex + 1) % RING_CORNERS
    triangles = [np.column_stack((np.zeros(RING_CORNERS), 1 + vertex, 1 + following))]
    for ring in range(len(RING_STATIONS) - 1):
        inner = 1 + ring * RING_CORNERS
        outer = inner + RING_CORNERS
        triangles.extend(
            (
                np.column_stack((inner + vertex, outer + vertex, outer + following)),
                np.column_stack((inner + vertex, outer + following, inner + following)),
            )
        )
    return np.concatenate(triangles).astype("i4")


def fit_mats(xy, marks, radii, height_at, centre, *, height_scale=1.0):
    direction = marks[:, 0, None, None] * (2 * np.pi)
    phase = np.remainder(7 * marks[:, 1] + 13 * marks[:, 2], 1)[:, None, None]
    phase *= 2 * np.pi
    ring = RING_STATIONS[None, :, None]
    theta = np.arange(RING_CORNERS)[None, None, :] * (2 * np.pi / RING_CORNERS)
    # Keep all lobes inside the reserved footprint used by the site sampler.
    lobes = np.cos(2 * theta + phase)
    branching = np.sin(3 * theta - 2 * phase)
    tips = np.cos(5 * theta + direction)
    outline = 0.78 + 0.125 * lobes + 0.07 * branching + 0.025 * tips
    radius = radii[:, None, None] * ring * outline
    width = 0.56 + 0.44 * np.remainder(11 * marks[:, 1] + 5 * marks[:, 2], 1) ** 0.57
    x = radius * np.cos(theta) * width[:, None, None]
    y = radius * np.sin(theta)
    cos, sin = np.cos(direction), np.sin(direction)
    offsets = np.stack((cos * x - sin * y, sin * x + cos * y), axis=-1)
    offsets = offsets.reshape(len(xy), -1, 2)
    plane = xy[:, None, :] + np.concatenate(
        (np.zeros((len(xy), 1, 2)), offsets), axis=1
    )
    ground = height_at(plane.reshape(-1, 2)).reshape(plane.shape[:2])
    retained = np.isfinite(ground).all(axis=1)
    if not retained.any():
        return None

    distance = np.linalg.norm(xy - centre, axis=1)
    fade = smoothstep(np.clip((MAT_REACH_M - distance) / 5.0, 0, 1))
    height = height_scale * (0.016 + 0.017 * marks[:, 1])
    # Let the living fringe extend unevenly over the supporting soil or bark.
    fringe_end = 0.81 + 0.10 * lobes + 0.06 * branching + 0.022 * tips
    fringe_width = 0.27 + 0.08 * np.sin(theta + phase + direction)
    cover = smoothstep(np.clip((fringe_end - ring) / fringe_width, 0, 1))
    shoots = 0.87 + 0.16 * np.cos(3 * theta + phase + 3.5 * ring)
    relief = height[:, None, None] * (1 - 0.44 * ring) * shoots * cover
    relief = np.column_stack((height, relief.reshape(len(xy), -1)))
    cover = np.column_stack((np.ones(len(xy)), cover.reshape(len(xy), -1)))
    # Embed the rim and let thinning distant mats meet the litter at ground level.
    ground += fade[:, None] * (relief + RIM_EMBED_M * cover) - RIM_EMBED_M
    litter = 1 - fade[:, None] * cover
    points = np.dstack((plane[retained], ground[retained]))
    starts = points.shape[1] * np.arange(len(points), dtype="i4")
    faces = mat_topology()[None, :, :] + starts[:, None, None]
    return MossMats(
        points.reshape(-1, 3),
        faces.reshape(-1, 3),
        litter[retained].astype("f4").ravel(),
        xy[retained],
    )


def bole_moss(rings, domain, soil_height, distance, seed):
    """Fit individual moss colonies to the solved lower bole and root collar."""
    fade = smoothstep(np.clip((MAT_REACH_M - distance) / 5.0, 0, 1))
    if fade == 0:
        return
    rng = np.random.default_rng(seed ^ 0x76D1)
    axis = rings.mean(axis=1)
    heights = np.maximum.accumulate(axis[:, 2])
    radius = np.mean(np.linalg.norm(rings[0, :, :2] - axis[0, :2], axis=1))
    # Broad, vertically staggered islands with gaps between the occupied flanks.
    count = rng.integers(11, 19)
    sector = rng.integers(0, 3, count)
    phase = rng.uniform(0, 2 * np.pi)
    bearings = phase + (2 * np.pi / 3) * sector + rng.uniform(-0.47, 0.47, count)
    collar, _ = bole_contact(rings, np.zeros(count), bearings)
    ground = soil_height(collar[:, :2])
    size = rng.uniform(0.061, 0.188, count)
    height = rng.beta(1.05, 2.9, count) * (0.54 + min(1.80 * radius, 0.59))
    centre_z = ground + 0.04 + height - heights[0]
    keep = np.isfinite(ground) & (centre_z > -0.09)
    xy = np.column_stack((radius * bearings, np.maximum(centre_z, size * 1.38)))
    if not keep.any():
        return
    mats = fit_mats(
        xy[keep],
        rng.random((count, 3))[keep],
        size[keep],
        lambda xy: np.zeros(len(xy)),
        np.zeros(2),
    )
    points_per_colony = 1 + len(RING_STATIONS) * RING_CORNERS
    faces = mat_topology()[:, ::-1]
    for recipe in mats.vertices.reshape(-1, points_per_colony, 3):
        arc, z, relief = recipe.T
        level = np.interp(z + heights[0], heights, np.arange(len(heights)))
        contact, radial = bole_contact(rings, level, arc / radius)
        # The outside ring sinks into the same bark triangles.
        outward = fade * (0.77 * relief + 0.009) - 0.009
        points = contact + radial * outward[:, None]
        if domain.covers(shapely.MultiPoint(points[:, :2])):
            yield points, faces


def woodland_mats(source, surfaces, centre, seed, habitat, *, exclusion=None, radius_scale=None):
    halo = MAT_REACH_M + MAT_SPACING_M
    blocked = exclusion
    reserve = planting_surface(surfaces, centre, ("foundation", "water"), reach=halo)
    if reserve is not None:
        protected = mesh_footprint(reserve)
        blocked = protected if blocked is None else blocked.union(protected)
    support = rock_support(surfaces, centre, halo, blocked, materials=("forest floor",))
    if support is None:
        return None
    height_at, soil = support
    sites = list(
        tile_sites(source, centre, halo, seed ^ 0x2ACE, density=7.2, cell_size=3)
    )
    if not sites:
        return None
    xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
    keep = shapely.contains_xy(soil, *xy.T)
    xy, marks = xy[keep], marks[keep]
    if not len(xy):
        return None
    suitable = habitat(xy)
    patches = patch_density(source, xy, seed ^ 0xEDA5, scale=0.54)
    microsites = patch_density(source, xy, seed ^ 0xB8F3, scale=0.11)
    frequency = suitable * (0.08 + 0.75 * patches**1.75) * (0.48 + 0.52 * microsites)
    radii = 0.085 + (MAX_RADIUS_M - 0.085) * marks[:, 1] ** 0.84
    if radius_scale is not None:
        radii *= radius_scale(xy)
    setback = shapely.distance(shapely.points(xy), soil.boundary)
    chosen = (marks[:, 2] < frequency) & (setback > radii + 0.01)
    xy, marks, radii = xy[chosen], marks[chosen], radii[chosen]
    if not len(xy):
        return None
    keep = spaced_sites(xy, marks[:, 0], MAT_SPACING_M) & (
        np.linalg.norm(xy - centre, axis=1) < MAT_REACH_M
    )
    if not keep.any():
        return None
    return fit_mats(xy[keep], marks[keep], radii[keep], height_at, centre)
