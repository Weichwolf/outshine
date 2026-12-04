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
from outshine.terrain.volcanic import (
    BASALT_BANK,
    BASALT_BANK_FORM,
    BASALT_FORM,
    BLOCK_LAVA_FORM,
)
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.water.shore_grade import smoothstep

LAVA_BLOCK = "angular volcanic block"
BLOCK_REACH_M = 155.0
CHIP_REACH_M = 41.0
CLINKER_REACH_M = 26.0
BLOCK_HALO_M = 4.0
BANK_BLOCK_REACH_M = 124.0
BANK_BLOCK_HALO_M = 6.0
BANK_BLOCK_SHORE_M = 13.0


def lava_sites(atlas, source, eye, seed, reach, density, *, clinker=False):
    candidates = tile_sites(
        source, eye, reach + BLOCK_HALO_M, seed, density=density, cell_size=10
    )
    for xy, marks in candidates:
        lon, lat = (xy / source.metres + [source.lon, source.lat]).T
        geology = atlas.geology_cells(lat, lon)
        land, _ = atlas.land_cells(lat, lon)
        rough = np.isin(geology, atlas.geology_forms.get(BLOCK_LAVA_FORM, ()))
        exposure = np.where(land == 60, 1.0, 0.58 * np.isin(land, (20, 30)))
        exposed = rough & (exposure > 0)
        if not clinker:
            basalt = np.isin(geology, atlas.geology_forms.get(BASALT_FORM, ()))
            exposed |= basalt & (land == 60)
        xy, marks = xy[exposed], marks[exposed]
        if not len(xy):
            continue
        pockets = patch_density(source, xy, seed ^ 0xFAE5, scale=3.8)
        ripple = patch_density(source, xy, seed ^ 0xFAB7, scale=0.58)
        clusters = np.clip((0.76 * pockets + 0.24 * ripple - 0.25) * 1.58, 0, 1)
        if clinker:
            proportion = 0.30 + 0.58 * clusters**2
        else:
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
    bands = [
        (False, False, BLOCK_REACH_M, 0.19, 0x54C8),
        (True, False, CHIP_REACH_M, 0.49, 0xF9F2),
    ]
    if BLOCK_LAVA_FORM in atlas.geology_forms:
        bands.append((True, True, CLINKER_REACH_M, 4.7, 0x83E6))
    for chip, clinker, reach, density, salt in bands:
        for xy, mark, rough in lava_sites(
            atlas, source, eye, seed ^ salt, reach, density, clinker=clinker
        ):
            identifier = (int(mark[0] * 2**32) << 32) | int(mark[1] * 2**32)
            rng = np.random.default_rng(identifier ^ seed ^ salt)
            size = mark[1] ** 1.9
            radius = (0.075 + 0.21 * size) if chip else (0.23 + 1.15 * size)
            if clinker:
                radius = 0.065 + 0.19 * size
            elif not rough:
                radius = 0.075 + (0.13 if chip else 0.33) * size
            distance = np.linalg.norm(xy - eye)
            shown = min(reach, 11 + 60 * radius if clinker else 24 + 130 * radius)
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


def bank_block_sites(atlas, source, eye, seed, coast):
    reach = BANK_BLOCK_REACH_M + BANK_BLOCK_HALO_M
    basalt = atlas.geology_forms[BASALT_BANK_FORM]
    candidates = tile_sites(source, eye, reach, seed, density=1.65, cell_size=6)
    for xy, marks in candidates:
        match, distance = coast.query_nearest(
            shapely.points(xy),
            max_distance=BANK_BLOCK_SHORE_M,
            all_matches=False,
            return_distance=True,
        )
        xy, marks = xy[match[0]], marks[match[0]]
        lon, lat = (xy / source.metres + [source.lon, source.lat]).T
        mapped = np.isin(atlas.geology_cells(lat, (lon + 180) % 360 - 180), basalt)
        if mapped.any():
            yield xy[mapped], marks[mapped], distance[mapped]


def fit_bank_blocks(source, xy, marks, distance, seed, height_at, clearance):
    eligible = shapely.contains_xy(clearance, *xy.T)
    xy, marks, distance = xy[eligible], marks[eligible], distance[eligible]
    probes = xy[:, None] + np.array([[-0.42, 0], [0.42, 0], [0, -0.42], [0, 0.42]])
    heights = height_at(probes.reshape(-1, 2)).reshape(-1, 4)
    valid = np.isfinite(heights).all(axis=1)
    gradient = np.zeros_like(xy)
    gradient[valid] = (heights[valid, 1::2] - heights[valid, ::2]) / 0.84
    grade = np.linalg.norm(gradient, axis=1)
    steep = smoothstep(np.clip((grade - 0.19) / 0.66, 0, 1))
    bank = 1 - smoothstep(np.clip((distance - 3.0) / (BANK_BLOCK_SHORE_M - 3), 0, 1))
    pockets = patch_density(source, xy, seed ^ 0xD62E, scale=1.9)
    fissures = patch_density(source, xy, seed ^ 0x5CC6, scale=0.32)
    clustered = np.clip((0.75 * pockets + 0.25 * fissures - 0.22) * 1.68, 0, 1)
    selected = valid & (marks[:, 2] < steep * bank * (0.14 + 0.86 * clustered))
    for point, mark, slope in zip(
        xy[selected], marks[selected], gradient[selected], strict=True
    ):
        identifier = (int(mark[0] * 2**32) << 32) | int(mark[1] * 2**32)
        rng = np.random.default_rng(identifier ^ seed)
        span = 0.16 + 1.45 * mark[1] ** 2.45
        radii = span * rng.uniform((0.96, 0.46, 0.37), (1.05, 0.93, 0.68))
        bearing = np.arctan2(slope[1], slope[0]) + np.pi / 2 + rng.uniform(-1, 1)
        resting_slope = 0.51 * slope / max(1.0, np.linalg.norm(slope))
        fitted = fit_block(
            point,
            radii,
            bearing,
            rng,
            height_at,
            clearance,
            fragment=span < 0.48,
            irregular=True,
            weathered=True,
            slope=resting_slope,
            centre_lift=-0.19,
        )
        if fitted is not None:
            mesh, outline, centre = fitted
            yield mesh, outline, TalusBlock(identifier << 3, centre, tuple(radii))


def basalt_bank_field(atlas, source, surfaces, eye, seed, *, shore, exclusion=None):
    if atlas is None or BASALT_BANK_FORM not in atlas.geology_forms:
        return None
    if not shore.contacts:
        return None
    reach = BANK_BLOCK_REACH_M + BANK_BLOCK_HALO_M
    corners = (eye + np.array([[-reach], [reach]])) / source.metres
    bounds = tuple((corners + [source.lon, source.lat]).ravel())
    if not any(atlas.evidence_windows(bounds, "geology")):
        return None
    coast, _ = shore.coast_segments
    batches = list(bank_block_sites(atlas, source, eye, seed ^ 0xC0E7, coast))
    if not batches:
        return None
    wet = shapely.union_all([body.footprint for body in shore.bodies])
    blocked = shapely.union_all((wet, shore.protection.footprint, exclusion))
    support = rock_support(
        surfaces,
        eye,
        BANK_BLOCK_REACH_M + 2 * BANK_BLOCK_HALO_M,
        blocked,
        materials=SOIL_SUPPORT,
    )
    if support is None:
        return None
    height_at, clearance = support
    shapely.prepare(clearance)
    xy, marks, distance = (
        np.concatenate(parts) for parts in zip(*batches, strict=True)
    )
    fitted = list(
        fit_bank_blocks(source, xy, marks, distance, seed, height_at, clearance)
    )
    if not fitted:
        return None
    meshes, outlines, blocks = zip(*fitted, strict=True)
    selected = [
        i
        for i in unobstructed_blocks(outlines, blocks)
        if np.linalg.norm(np.asarray(blocks[i].centre[:2]) - eye) < BANK_BLOCK_REACH_M
    ]
    if not selected:
        return None
    field = rock_field_mesh(
        [meshes[i] for i in selected],
        shapely.union_all([outlines[i] for i in selected]),
    )
    return TalusField(field, tuple(blocks[i] for i in selected), BASALT_BANK)
