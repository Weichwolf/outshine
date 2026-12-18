"""World-anchored angular debris on inferred terrestrial scree."""

from typing import NamedTuple

import numpy as np
import shapely

from outshine.geometry.geodesy import ecef
from outshine.sources.tiles import covering_tiles
from outshine.terrain.mapped_scree import SCREE_CLAST
from outshine.terrain.rock_support import rock_field_mesh, rock_support
from outshine.terrain.sandstone_talus import (
    SOIL_SUPPORT,
    TalusBlock,
    TalusField,
    fit_block,
    unobstructed_blocks,
)
from outshine.vegetation.plant_sites import earth_pattern, tile_sites
from outshine.water.shore_grade import smoothstep

SCATTER_ZOOM = 14
HALO_M = 3.5
GRADE_OFFSETS = np.array(((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)))


class ClastBand(NamedTuple):
    reach_m: float
    density_m2: float
    cell_m: float
    radius_m: tuple[float, float]
    salt: int


CLAST_BANDS = (
    ClastBand(164., 0.067, 12., (0.24, 0.76), 0xB677),
    ClastBand(94., 0.54, 8., (0.075, 0.24), 0x5936),
    ClastBand(34., 3.2, 4., (0.025, 0.077), 0x12D9),
)


def inferred_clast_candidates(source, substrate, centre, seed, band):
    """Thin one stable set of sites by the inferred fraction of loose fragments."""
    reach = band.reach_m + HALO_M
    tiles = covering_tiles(source.lat, source.lon, reach + np.linalg.norm(centre), SCATTER_ZOOM)
    origin = np.array((source.lon, source.lat))
    for xy, marks in tile_sites(
        source, centre, reach, seed ^ band.salt,
        density=band.density_m2, cell_size=band.cell_m, tiles=tiles,
    ):
        lon, lat = (origin + xy / source.metres).T
        fragments = substrate.sample(lat, lon)[:, 1]
        earth = ecef(lat, (lon + 180) % 360 - 180, 0)
        patches = earth_pattern(earth, seed ^ 0xE01A, 11.0)
        coverage = smoothstep(np.clip((fragments - 0.035) / 0.52, 0, 1))
        keep = marks[:, 2] < coverage * (0.48 + 0.52 * patches)
        if keep.any():
            yield xy[keep], marks[keep]


def inferred_scree_field(substrate, source, surfaces, eye, focal, seed, *, exclusion=None):
    reach = CLAST_BANDS[0].reach_m + 2 * HALO_M
    # Thin the same geographic streams before dissolving any terrain.
    candidates = [
        list(inferred_clast_candidates(source, substrate, eye[:2], seed, band))
        for band in CLAST_BANDS
    ]
    sites = [xy for batches in candidates for xy, _ in batches]
    if not sites:
        return None
    support = rock_support(
        surfaces, eye[:2], reach, exclusion, materials=SOIL_SUPPORT,
        sites=np.concatenate(sites), site_radius_m=HALO_M,
    )
    if support is None:
        return None
    height_at, clearance = support
    shapely.prepare(clearance)
    meshes, outlines, blocks, fades, bands = [], [], [], [], []
    for index, band in enumerate(CLAST_BANDS):
        for xy, marks in candidates[index]:
            inside = shapely.contains_xy(clearance, *xy.T)
            if not inside.any():
                continue
            xy, marks = xy[inside], marks[inside]
            small, large = band.radius_m
            radius = small * (large / small) ** (marks[:, 1] ** 1.4)
            step = np.maximum(0.18, radius)
            probes = xy[:, None] + step[:, None, None] * GRADE_OFFSETS
            elevations = height_at(probes.reshape(-1, 2)).reshape(-1, 5)
            valid = np.isfinite(elevations).all(axis=1)
            heights = elevations[valid, 0]
            slope = (elevations[valid, 2::2] - elevations[valid, 1::2]) / (2 * step[valid, None])
            points = xy[valid]
            distance = np.linalg.norm(np.column_stack((points, heights)) - eye, axis=1)
            pixels = 2 * focal * radius[valid] / np.maximum(distance, 0.1)
            fade = smoothstep(np.clip((pixels - 1.1) / 1.8, 0, 1))
            fade *= smoothstep(np.clip((band.reach_m - distance) / (0.20 * band.reach_m), 0, 1))
            for pos, mark, major, incline, opacity in zip(
                points, marks[valid], radius[valid], slope, fade, strict=True,
            ):
                identifier = (int(mark[0] * 2**32) << 32) | int(mark[1] * 2**32)
                rng = np.random.default_rng(identifier ^ seed ^ band.salt)
                radii = major * np.array((1.0, rng.uniform(0.50, 0.94), rng.uniform(0.22, 0.56)))
                rock = fit_block(
                    pos, radii, rng.uniform(0, np.pi), rng, height_at, clearance,
                    fragment=index > 0 or major < 0.40, irregular=True, slope=0.84 * incline,
                )
                if rock is None:
                    continue
                mesh, outline, anchor = rock
                meshes.append(mesh)
                outlines.append(outline)
                blocks.append(TalusBlock((identifier << 3) | index, anchor, tuple(radii)))
                fades.append(opacity)
                bands.append(index)
    if not blocks:
        return None
    selected = unobstructed_blocks(outlines, blocks)
    visible = [i for i in selected if fades[i] > 0]
    if not visible:
        return None
    for i in visible:
        if fades[i] < 1:
            vertices, _ = meshes[i]
            surface = height_at(vertices[:, :2])
            rise = vertices[np.isfinite(surface), 2] - surface[np.isfinite(surface)]
            vertices[:, 2] -= (1 - fades[i]) * (max(0, rise.max(initial=0)) + 0.015)
    # Keep the larger clasts' plant clearances independent of the render fade.
    footprint = shapely.union_all([outlines[i] for i in selected if bands[i] < 2 or fades[i] > 0])
    field = rock_field_mesh([meshes[i] for i in visible], footprint)
    return TalusField(field, tuple(blocks[i] for i in visible), SCREE_CLAST)
