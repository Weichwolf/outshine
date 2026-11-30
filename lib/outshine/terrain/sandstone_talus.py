"""Detached sandstone blocks and smaller fragments below steep source slopes."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.terrain.rock_support import RockField, rock_field_mesh, rock_support
from outshine.terrain.sandstone import (
    KORBOUS_SANDSTONE_BLOCK,
    KORBOUS_SANDSTONE_UNIT,
    SANDSTONE_BLOCK,
    SANDSTONE_UNIT,
    WADI_SANDSTONE_BLOCK,
    WADI_SANDSTONE_UNIT,
    mapped_sandstone,
)
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.woodland_sites import spaced_sites

TALUS_REACH_M = 207.0
WADI_TALUS_REACH_M = 232.0
KORBOUS_TALUS_REACH_M = 190.0
SITE_SPACING_M = 5.0
KORBOUS_SPACING_M = 3.7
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
    material: str = SANDSTONE_BLOCK


def uphill_grade(source, xy):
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
    return uphill, grade


def footslope(source, xy):
    """Return an uphill unit vector and the grade gain into the source slope."""
    uphill, grade = uphill_grade(source, xy)
    probes = xy[:, None] + uphill[:, None] * np.array((4, 10, 17))[None, :, None]
    above = source.covered_height(probes.reshape(-1, 2)).reshape(-1, 3)
    scarp = np.max(np.diff(above, axis=1) / (6, 7), axis=1)
    eligible = (grade > 0.08) & (grade < 0.46) & (scarp > 0.37) & (scarp - grade > 0.12)
    return uphill, eligible


def wadi_footslope(atlas, source, xy):
    """Look uphill over several DEM samples for a rocky slope above a shallower apron."""
    headings = np.arange(16) * (2 * np.pi / 16)
    directions = np.column_stack((np.sin(headings), np.cos(headings)))
    floor = source.covered_height(xy)
    near = xy[:, None] + 18 * directions
    far = xy[:, None] + 65 * directions
    above = source.covered_height(near.reshape(-1, 2)).reshape(near.shape[:2])
    crest = source.covered_height(far.reshape(-1, 2)).reshape(far.shape[:2])
    lon, lat = (far / source.metres + [source.lon, source.lat]).transpose(2, 0, 1)
    rock = atlas.geology_cells(lat, lon) == atlas.geology_indices[WADI_SANDSTONE_UNIT]
    rise = above - floor[:, None]
    grade = (crest - above) / 47
    eligible = rock & (rise > 2.5) & (rise < 9) & (grade > 0.25)
    eligible &= grade > rise / 18 + 0.09
    best = np.argmax(np.where(eligible, grade, -np.inf), axis=1)
    return directions[best], eligible.any(axis=1)


def korbous_footslope(atlas, source, xy):
    """Find a slope bench or apron supplied by steeper ground uphill."""
    uphill, grade = uphill_grade(source, xy)
    distances = np.array((0, 12, 34, 52, 98))
    probes = xy[:, None] + uphill[:, None] * distances[None, :, None]
    elevations = source.covered_height(probes.reshape(-1, 2)).reshape(-1, 5)
    base, near, bench, middle, crest = elevations.T
    lon, lat = (probes[:, (2, 4)] / source.metres + [source.lon, source.lat]).transpose(
        2, 0, 1
    )
    source_unit = (
        atlas.geology_cells(lat, lon) == atlas.geology_indices[KORBOUS_SANDSTONE_UNIT]
    )
    nearby_grade = (bench - near) / 22
    far_grade = (crest - middle) / 46
    ledge = source_unit[:, 0] & (nearby_grade > np.maximum(0.36, grade + 0.06))
    apron = source_unit[:, 1] & (far_grade > np.maximum(0.39, grade + 0.035))
    apron &= crest - base > 25
    return uphill, (grade > 0.09) & (grade < 0.56) & (ledge | apron)


def talus_sites(atlas, source, eye, seed, unit=SANDSTONE_UNIT, reach=TALUS_REACH_M):
    korbous = unit == KORBOUS_SANDSTONE_UNIT
    spacing = KORBOUS_SPACING_M if korbous else SITE_SPACING_M
    halo = reach + spacing
    candidates = list(
        tile_sites(
            source, eye, halo, seed, density=0.046 if korbous else 0.029, cell_size=12
        )
    )
    if not candidates:
        return
    xy, marks = (np.concatenate(items) for items in zip(*candidates, strict=True))
    lon, lat = (np.array((source.lon, source.lat)) + xy / source.metres).T
    land, _ = atlas.land_cells(lat, lon)
    selected = np.isin(land, (10, 20, 30, 60))
    if unit != WADI_SANDSTONE_UNIT:
        selected &= atlas.geology_cells(lat, lon) == atlas.geology_indices[unit]
    xy, marks = xy[selected], marks[selected]
    if not len(xy):
        return
    if unit == WADI_SANDSTONE_UNIT:
        uphill, selected = wadi_footslope(atlas, source, xy)
    elif korbous:
        uphill, selected = korbous_footslope(atlas, source, xy)
        patch = patch_density(source, xy, seed ^ 0x8BA7, scale=2.8)
        selected &= marks[:, 2] < np.clip((patch - 0.22) * 1.6, 0.06, 0.93)
    else:
        uphill, selected = footslope(source, xy)
    xy, marks, uphill = xy[selected], marks[selected], uphill[selected]
    if not len(xy):
        return
    active = spaced_sites(xy, marks[:, 0], spacing)
    active &= np.linalg.norm(xy - eye, axis=1) < reach
    yield from zip(xy[active], marks[active], uphill[active], strict=True)


def fracture_slab(
    radii, bearing, rng, *, fragment=False, irregular=False, weathered=False
):
    # Cut the four corners of an angular joint-bounded slab at different depths.
    a, b, c, d, e, f, g, h = rng.uniform(0.48, 0.90, 8)
    trace = np.array(
        ((-a, -1), (b, -1), (1, -c), (1, d), (e, 1), (-f, 1), (-1, g), (-1, -h))
    )
    trace *= rng.uniform(0.90, 1.12, (8, 1))
    bevel = np.array((0.87, 0.99, 1.0, 0.96, 0.89))
    levels = np.array((-1.0, -0.57, -0.07, 0.51, 1.0))
    if irregular:
        angles = np.arange(8) * (2 * np.pi / 8) + rng.uniform(-0.24, 0.24, 8)
        trace = rng.uniform(0.72, 1.15, (8, 1)) * np.c_[np.cos(angles), np.sin(angles)]
        bevel = rng.uniform((0.60, 0.81, 1.0, 0.70, 0.40), (0.85, 0.97, 1.0, 1.0, 0.80))
    if weathered and not fragment:
        bevel[3:] *= rng.uniform((0.83, 0.60), (1.0, 0.88))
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
    if weathered and not fragment:
        rings += np.square((levels + 1) / 2)[:, None, None] * (
            rng.uniform(-0.28, 0.28, 2) * radii[:2]
        )
    c, s = np.cos(bearing), np.sin(bearing)
    xy = rings @ [[c, s], [-s, c]]
    z = radii[2] * (levels[:, None] + rng.uniform(-0.16, 0.16, xy.shape[:2]))
    tilt = 0.25 if irregular else 0.095
    z += xy @ rng.uniform(-tilt, tilt, 2)
    vertices = np.column_stack((xy.reshape(-1, 2), z.ravel()))
    lower = np.arange(rim * (len(levels) - 1))
    right = lower - lower % rim + (lower + 1) % rim
    faces = np.column_stack(
        (lower, right, right + rim, lower, right + rim, lower + rim)
    )
    bottom, top = vertices[:rim].mean(axis=0), vertices[-rim:].mean(axis=0)
    # The two caps use interior vertices, so inward chips in the rim remain exposed.
    cap = (0.02, 0.17) if weathered and not fragment else (-0.13, 0.085)
    top[2] += radii[2] * rng.uniform(*cap)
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


def fit_block(
    xy,
    radii,
    bearing,
    rng,
    height_at,
    clearance,
    *,
    fragment=False,
    irregular=False,
    weathered=False,
    slope=None,
    centre_lift=0.32,
):
    vertices, faces = fracture_slab(
        radii, bearing, rng, fragment=fragment, irregular=irregular, weathered=weathered
    )
    if slope is not None:
        vertices[:, 2] += vertices[:, :2] @ slope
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
        elevations[-1] + centre_lift * radii[2],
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
    profiles = (
        (SANDSTONE_UNIT, TALUS_REACH_M, SANDSTONE_BLOCK),
        (WADI_SANDSTONE_UNIT, WADI_TALUS_REACH_M, WADI_SANDSTONE_BLOCK),
        (KORBOUS_SANDSTONE_UNIT, KORBOUS_TALUS_REACH_M, KORBOUS_SANDSTONE_BLOCK),
    )
    profile = next(
        (row for row in profiles if mapped_sandstone(atlas, source, row[0])), None
    )
    if profile is None:
        return None
    unit, reach, material = profile
    sites = list(talus_sites(atlas, source, eye, seed ^ 0x5CF4, unit, reach))
    if not sites:
        return None
    support = rock_support(surfaces, eye, reach + 5, exclusion, materials=SOIL_SUPPORT)
    if support is None:
        return None
    height_at, clearance = support
    irregular = unit != SANDSTONE_UNIT
    weathered = unit == KORBOUS_SANDSTONE_UNIT
    meshes, outlines, blocks = [], [], []
    for xy, mark, uphill in sites:
        identifier = int(mark[0] * 2**32) << 32 | int(mark[1] * 2**32)
        rng = np.random.default_rng(identifier ^ seed)
        if weathered:
            length = 0.22 + 1.59 * mark[1] ** 2.15
            thickness = (0.43, 0.76)
        else:
            length = 0.28 + 1.89 * mark[1] ** 1.65
            thickness = (0.27, 0.67) if irregular else (0.22, 0.47)
        radii = length * np.r_[1.0, rng.uniform(0.46, 0.88), rng.uniform(*thickness)]
        bearing = np.arctan2(uphill[1], uphill[0]) + np.pi / 2 + rng.uniform(-1.2, 1.2)
        parent = fit_block(
            xy,
            radii,
            bearing,
            rng,
            height_at,
            clearance,
            irregular=irregular,
            weathered=weathered,
        )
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
                irregular=irregular,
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
    return TalusField(field, tuple(blocks[i] for i in selected), material)
