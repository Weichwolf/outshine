"""Place angular volcanic fragments on mapped block lava and exposed basalt."""

import numpy as np
import shapely

from outshine.terrain.rock_support import rock_field_mesh, rock_support
from outshine.terrain.sandstone_talus import (
    SOIL_SUPPORT,
    TalusBlock,
    TalusField,
    fit_block,
    unobstructed_blocks,
)
from outshine.terrain.volcanic import BASALT_FORM, BLOCK_LAVA_FORM
from outshine.vegetation.plant_sites import patch_density, tile_sites

LAVA_BLOCK = "angular volcanic block"
BLOCK_REACH_M = 155.0
CHIP_REACH_M = 41.0
BLOCK_HALO_M = 4.0


def lava_sites(atlas, source, eye, seed, reach, density):
    candidates = tile_sites(
        source, eye, reach + BLOCK_HALO_M, seed, density=density, cell_size=10
    )
    for xy, marks in candidates:
        lon, lat = (xy / source.metres + [source.lon, source.lat]).T
        geology = atlas.geology_cells(lat, lon)
        land, _ = atlas.land_cells(lat, lon)
        rough = np.isin(geology, atlas.geology_forms.get(BLOCK_LAVA_FORM, ()))
        basalt = np.isin(geology, atlas.geology_forms.get(BASALT_FORM, ()))
        exposure = np.where(land == 60, 1.0, 0.58 * np.isin(land, (20, 30)))
        exposed = (rough & (exposure > 0)) | (basalt & (land == 60))
        xy, marks = xy[exposed], marks[exposed]
        if not len(xy):
            continue
        pockets = patch_density(source, xy, seed ^ 0xFAE5, scale=3.8)
        ripple = patch_density(source, xy, seed ^ 0xFAB7, scale=0.58)
        clusters = np.clip((0.76 * pockets + 0.24 * ripple - 0.25) * 1.58, 0, 1)
        proportion = np.where(
            rough[exposed], 0.037 + 0.91 * clusters**2, 0.24 * clusters**1.45
        )
        keep = marks[:, 2] < exposure[exposed] * proportion
        yield from zip(xy[keep], marks[keep], rough[exposed][keep], strict=True)


def lava_block_field(atlas, source, surfaces, eye, seed, *, exclusion=None, sand=None):
    if atlas is None or not atlas.geology_forms.keys() & {BASALT_FORM, BLOCK_LAVA_FORM}:
        return None
    corner = (np.asarray(eye) + np.array([[-1], [1]]) * BLOCK_REACH_M) / source.metres
    bounds = tuple((corner + [source.lon, source.lat]).ravel())
    if not any(atlas.evidence_windows(bounds, "geology")):
        return None
    support = rock_support(
        surfaces,
        eye,
        BLOCK_REACH_M + 2 * BLOCK_HALO_M,
        exclusion,
        materials=SOIL_SUPPORT,
    )
    if support is None:
        return None
    height_at, clearance = support
    if sand is not None:
        # Let exposed blocks overlap the margin, leaving the mapped sand core open.
        clearance = clearance.difference(sand.buffer(-2.1, quad_segs=2))
    shapely.prepare(clearance)
    meshes, outlines, blocks, visible = [], [], [], []
    for chip, reach, density, salt in (
        (False, BLOCK_REACH_M, 0.19, 0x54C8),
        (True, CHIP_REACH_M, 0.49, 0xF9F2),
    ):
        for xy, mark, rough in lava_sites(
            atlas, source, eye, seed ^ salt, reach, density
        ):
            identifier = (int(mark[0] * 2**32) << 32) | int(mark[1] * 2**32)
            rng = np.random.default_rng(identifier ^ seed ^ salt)
            size = mark[1] ** 1.9
            radius = (0.075 + 0.21 * size) if chip else (0.23 + 1.15 * size)
            if not rough:
                radius = 0.075 + (0.13 if chip else 0.33) * size
            distance = np.linalg.norm(xy - eye)
            shown = min(reach, 24 + 130 * radius)
            if distance >= shown + BLOCK_HALO_M:
                continue
            thickness = rng.uniform(0.18, 0.53)
            if not chip and rng.random() < 0.15:
                thickness *= 1.34
            radii = radius * np.r_[1.0, rng.uniform(0.48, 0.99), thickness]
            fitted = fit_block(
                xy,
                radii,
                rng.uniform(0, np.pi),
                rng,
                height_at,
                clearance,
                fragment=chip or radius < 0.53,
                irregular=True,
            )
            if fitted is None:
                continue
            mesh, outline, centre = fitted
            meshes.append(mesh)
            outlines.append(outline)
            blocks.append(
                TalusBlock((identifier << 3) | int(chip), centre, tuple(radii))
            )
            visible.append(distance < shown)
    if not meshes:
        return None
    selected = [i for i in unobstructed_blocks(outlines, blocks) if visible[i]]
    if not selected:
        return None
    field = rock_field_mesh(
        [meshes[i] for i in selected],
        shapely.union_all([outlines[i] for i in selected]),
    )
    return TalusField(field, tuple(blocks[i] for i in selected), LAVA_BLOCK)
