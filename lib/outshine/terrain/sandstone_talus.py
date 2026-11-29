"""Detached sandstone blocks and smaller fragments below steep source slopes."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.terrain.rock_support import RockField, rock_field_mesh, rock_support
from outshine.terrain.sandstone import SANDSTONE_UNIT, mapped_sandstone
from outshine.vegetation.plant_sites import tile_sites
from outshine.vegetation.woodland_sites import spaced_sites

TALUS_REACH_M = 207.0
SITE_SPACING_M = 5.0
SOIL_SUPPORT = (*SOIL_MATERIALS, "bare rock", "scree", "scrub")
BLOCK_RIM_VERTICES = 16
FRAGMENT_RIM_VERTICES = 8


@dataclass(frozen=True, slots=True)
class TalusBlock:
    identifier: int
    centre: tuple[float, float, float]
    radii: tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class TalusField:
    field: RockField
    blocks: tuple[TalusBlock, ...]


def footslope(source, xy):
    """Return an uphill unit vector and the grade gain into the source slope."""
    offsets = np.array(((-4, 0), (4, 0), (0, -4), (0, 4)))
    probes = xy[:, None] + offsets
    height = source.covered_height(probes.reshape(-1, 2)).reshape(-1, 4)
    gradient = (height[:, 1::2] - height[:, ::2]) / 8
    grade = np.linalg.norm(gradient, axis=1)
    uphill = np.divide(
        gradient,
        grade[:, None],
        out=np.zeros_like(gradient),
        where=np.isfinite(grade[:, None]) & (grade[:, None] > 1e-9),
    )
    probes = xy[:, None] + uphill[:, None] * np.array((4, 10, 17))[None, :, None]
    above = source.covered_height(probes.reshape(-1, 2)).reshape(-1, 3)
    scarp = np.max(np.diff(above, axis=1) / (6, 7), axis=1)
    eligible = (grade > 0.08) & (grade < 0.46) & (scarp > 0.37) & (scarp - grade > 0.12)
    return uphill, eligible


def talus_sites(atlas, source, eye, seed):
    halo = TALUS_REACH_M + SITE_SPACING_M
    candidates = list(tile_sites(source, eye, halo, seed, density=0.029, cell_size=12))
    if not candidates:
        return
    xy, marks = (np.concatenate(items) for items in zip(*candidates, strict=True))
    lon, lat = (np.array((source.lon, source.lat)) + xy / source.metres).T
    land, _ = atlas.land_cells(lat, lon)
    selected = atlas.geology_cells(lat, lon) == atlas.geology_indices[SANDSTONE_UNIT]
    selected &= np.isin(land, (10, 20, 30, 60))
    xy, marks = xy[selected], marks[selected]
    uphill, selected = footslope(source, xy)
    xy, marks, uphill = xy[selected], marks[selected], uphill[selected]
    if not len(xy):
        return
    active = spaced_sites(xy, marks[:, 0], SITE_SPACING_M)
    active &= np.linalg.norm(xy - eye, axis=1) < TALUS_REACH_M
    yield from zip(xy[active], marks[active], uphill[active], strict=True)


def fracture_slab(radii, bearing, rng, *, fragment=False):
    # Cut the four corners of an angular joint-bounded slab at different depths.
    a, b, c, d, e, f, g, h = rng.uniform(0.48, 0.90, 8)
    trace = np.array(
        ((-a, -1), (b, -1), (1, -c), (1, d), (e, 1), (-f, 1), (-1, g), (-1, -h))
    )
    trace *= rng.uniform(0.90, 1.12, (8, 1))
    bevel = np.array((0.87, 0.99, 1.0, 0.96, 0.89))
    levels = np.array((-1.0, -0.57, -0.07, 0.51, 1.0))
    if fragment:
        bevel, levels = bevel[[0, 2, 4]], levels[[0, 2, 4]]
    else:
        midpoint = (trace + np.roll(trace, -1, axis=0)) * 0.5
        midpoint *= rng.uniform(0.88, 1.09, (len(trace), 1))
        trace = np.stack((trace, midpoint), axis=1).reshape(BLOCK_RIM_VERTICES, 2)
    rim = len(trace)
    profile = bevel[:, None] + rng.uniform(-0.085, 0.09, (len(levels), rim))
    rings = trace[None] * profile[..., None]
    rings = (
        rings * radii[:2] + rng.uniform(-0.065, 0.065, (len(levels), 1, 2)) * radii[:2]
    )
    c, s = np.cos(bearing), np.sin(bearing)
    xy = rings @ [[c, s], [-s, c]]
    z = radii[2] * (levels[:, None] + rng.uniform(-0.16, 0.16, xy.shape[:2]))
    z += xy @ rng.uniform(-0.095, 0.095, 2)
    vertices = np.column_stack((xy.reshape(-1, 2), z.ravel()))
    lower = np.arange(rim * (len(levels) - 1))
    right = lower - lower % rim + (lower + 1) % rim
    faces = np.column_stack(
        (lower, right, right + rim, lower, right + rim, lower + rim)
    )
    bottom, top = vertices[:rim].mean(axis=0), vertices[-rim:].mean(axis=0)
    # The two caps use interior vertices, so inward chips in the rim remain exposed.
    top[2] += radii[2] * rng.uniform(-0.13, 0.085)
    rim_ids = np.arange(rim)
    clockwise = (rim_ids + 1) % rim
    bottom_cap = np.column_stack((np.full(rim, len(vertices)), clockwise, rim_ids))
    top_offset = rim * (len(levels) - 1)
    top_cap = np.column_stack(
        (np.full(rim, len(vertices) + 1), top_offset + rim_ids, top_offset + clockwise)
    )
    return np.vstack((vertices, bottom, top)), np.vstack(
        (faces.reshape(-1, 3), bottom_cap, top_cap)
    )


def fit_block(xy, radii, bearing, rng, height_at, clearance, *, fragment=False):
    vertices, faces = fracture_slab(radii, bearing, rng, fragment=fragment)
    vertices[:, :2] += xy
    outline = shapely.MultiPoint(vertices[:, :2]).convex_hull
    if not clearance.covers(outline):
        return None
    foot = vertices[: FRAGMENT_RIM_VERTICES if fragment else BLOCK_RIM_VERTICES]
    midpoints = (foot + np.roll(foot, 1, axis=0)) * 0.5
    underside = np.vstack((foot, midpoints, vertices[-2], np.r_[xy, foot[:, 2].mean()]))
    elevations = height_at(underside[:, :2])
    if not np.isfinite(elevations).all():
        return None
    centre_z = min(
        elevations[-1] + 0.32 * radii[2],
        np.min(elevations - underside[:, 2]) - min(0.04, 0.18 * radii[2]),
    )
    if centre_z + vertices[:, 2].max() - elevations[-1] < 0.44 * radii[2]:
        return None
    vertices[:, 2] += centre_z
    return (vertices, faces), outline, (float(xy[0]), float(xy[1]), float(centre_z))


def daughter_fragments(centre, uphill, radii, rng):
    side = np.array((-uphill[1], uphill[0]))
    for _ in range(int(rng.integers(2, 6))):
        distance = radii[0] + rng.uniform(0.16, 1.55)
        point = centre - distance * uphill + rng.uniform(-1.3, 1.3) * side
        size = (0.075 + 0.27 * rng.random() ** 1.8) * (1.0 + 0.13 * radii[0])
        yield point, size * rng.uniform((0.90, 0.51, 0.22), (1.17, 0.91, 0.55))


def unobstructed_blocks(outlines, blocks):
    order = sorted(
        range(len(blocks)),
        key=lambda i: (
            bool(blocks[i].identifier & 7),
            -outlines[i].area,
            blocks[i].identifier,
        ),
    )
    rank = np.empty(len(order), dtype=int)
    rank[order] = np.arange(len(order))
    owner, neighbour = shapely.STRtree(outlines).query(outlines, predicate="intersects")
    selected = np.ones(len(blocks), dtype=bool)
    selected[owner[rank[neighbour] < rank[owner]]] = False
    return np.flatnonzero(selected)


def sandstone_talus(atlas, source, surfaces, eye, seed, *, exclusion=None):
    if not mapped_sandstone(atlas, source):
        return None
    sites = list(talus_sites(atlas, source, eye, seed ^ 0x5CF4))
    if not sites:
        return None
    support = rock_support(
        surfaces, eye, TALUS_REACH_M + 5, exclusion, materials=SOIL_SUPPORT
    )
    if support is None:
        return None
    height_at, clearance = support
    meshes, outlines, blocks = [], [], []
    for xy, mark, uphill in sites:
        identifier = int(mark[0] * 2**32) << 32 | int(mark[1] * 2**32)
        rng = np.random.default_rng(identifier ^ seed)
        length = 0.28 + 1.89 * mark[1] ** 1.65
        radii = length * np.r_[1.0, rng.uniform(0.46, 0.88), rng.uniform(0.22, 0.47)]
        bearing = np.arctan2(uphill[1], uphill[0]) + np.pi / 2 + rng.uniform(-1.2, 1.2)
        parent = fit_block(xy, radii, bearing, rng, height_at, clearance)
        if parent is None:
            continue
        mesh, outline, centre = parent
        meshes.append(mesh)
        outlines.append(outline)
        blocks.append(TalusBlock(identifier << 3, centre, tuple(map(float, radii))))
        for index, (point, size) in enumerate(
            daughter_fragments(xy, uphill, radii, rng), 1
        ):
            rock = fit_block(
                point,
                size,
                bearing + rng.uniform(-1, 1),
                rng,
                height_at,
                clearance,
                fragment=True,
            )
            if rock is None or not outline.disjoint(rock[1]):
                continue
            mesh, footprint, centre = rock
            meshes.append(mesh)
            outlines.append(footprint)
            blocks.append(
                TalusBlock((identifier << 3) | index, centre, tuple(map(float, size)))
            )
    if not meshes:
        return None
    selected = unobstructed_blocks(outlines, blocks)
    field = rock_field_mesh(
        [meshes[i] for i in selected],
        shapely.union_all([outlines[i] for i in selected]),
    )
    return TalusField(field, tuple(blocks[i] for i in selected))
