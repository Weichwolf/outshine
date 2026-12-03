"""Fit moss cushions to exposed bank ledges and detached stone tops."""

import numpy as np
import shapely

from outshine.terrain.ground_surface import SOIL_MATERIALS, indexed_surface_elevations
from outshine.terrain.rock_support import rock_support
from outshine.terrain.volcanic import BASALT_BANK_FORM
from outshine.vegetation.bryophytes import MAT_REACH_M, fit_mats
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.water.shore_grade import smoothstep

BANK_MOSS_REACH_M = 8.0
SLOPE_PROBES = np.array(((1, 0), (-1, 0), (0, 1), (0, -1)))


def ramp(x, start, end):
    return smoothstep(np.clip((x - start) / (end - start), 0, 1))


def bank_moss_sites(atlas, source, xy, marks, radii, shore, seed):
    coast, owners = shore.coast_segments
    basalt = atlas.geology_forms[BASALT_BANK_FORM]
    hits, distance = coast.query_nearest(
        shapely.points(xy), max_distance=BANK_MOSS_REACH_M,
        all_matches=False, return_distance=True,
    )
    rows, edges = hits
    xy, marks, radii = xy[rows], marks[rows], radii[rows]
    lon, lat = (xy / source.metres + [source.lon, source.lat]).T
    eligible = np.isin(atlas.geology_cells(lat, (lon + 180) % 360 - 180), basalt)
    bodies = owners[edges]
    for number in np.unique(bodies[eligible]):
        body = shore.bodies[number]
        if body.water_class in ("ocean", "swimming_pool"):
            continue
        use = eligible & (bodies == number)
        points = xy[use]
        broad = patch_density(source, points, seed ^ 0xCBB2, scale=0.29)
        fine = patch_density(source, points, seed ^ 0x8A16, scale=0.082)
        colonies = ramp(0.75 * broad + 0.25 * fine, 0.27, 0.68)
        frequency = (0.12 + 0.84 * colonies) * (1 - ramp(distance[use], 3.0, BANK_MOSS_REACH_M))
        yield points, marks[use], radii[use], frequency, body.heights(source, points)


def fit_bank_mats(sites, height_at, clearance, centre, humidity):
    xy, marks, radii, frequency, water = sites
    contained = shapely.contains_xy(clearance, *xy.T) & (
        np.linalg.norm(xy - centre, axis=1) < MAT_REACH_M
    )
    if not contained.any():
        return None
    xy, marks, radii, frequency, water = (column[contained] for column in sites)
    setback = shapely.distance(shapely.points(xy), clearance.boundary)
    height = height_at(xy)
    rise = height - water
    moisture = humidity * ramp(rise, 0.09, 0.33) * (1 - ramp(rise, 2.7, 4.4))
    eligible = (setback >= radii + 0.012) & (marks[:, 2] < frequency * moisture)
    if not eligible.any():
        return None
    probability = (frequency * moisture)[eligible]
    xy, marks, radii = xy[eligible], marks[eligible], radii[eligible]
    offsets = radii[:, None, None] * SLOPE_PROBES
    probes = height_at((xy[:, None] + offsets).reshape(-1, 2)).reshape(-1, 4)
    valid = np.isfinite(probes).all(axis=1)
    delta = probes[valid] - height[eligible][valid, None]
    grade = np.max(np.abs(delta), axis=1) / radii[valid]
    ledge = 1 - ramp(grade, 0.51, 1.38)
    retention = 0.64 + 0.36 * ramp(np.maximum(delta.mean(axis=1), 0), 0.0, 0.04)
    keep = valid.copy()
    keep[valid] = marks[valid, 2] < probability[valid] * ledge * retention
    if not keep.any():
        return None
    return fit_mats(xy[keep], marks[keep], radii[keep], height_at, centre, height_scale=1.9)


def bank_moss_mats(atlas, source, surfaces, centre, seed, moisture, *, exclusion, blocks):
    shore = surfaces.support.shore
    humidity = float(ramp(moisture, 0.43, 0.73))
    if (
        humidity == 0 or atlas is None or BASALT_BANK_FORM not in atlas.geology_forms
        or not shore.contacts
    ):
        return
    batches = tuple(tile_sites(source, centre, MAT_REACH_M, seed ^ 0x74AE, density=7, cell_size=3))
    if not batches and blocks is None:
        return
    protected = shapely.union_all([
        shore.protection.footprint, *(body.footprint for body in shore.bodies),
        *(geometry for layer, geometry, _ in source.features if layer == "building"),
    ])
    support = rock_support(
        surfaces, centre, MAT_REACH_M + 1, protected, materials=(*SOIL_MATERIALS, "scrub", "bare rock"),
    )
    if support is None:
        return
    ground_at, clearance = support
    if blocks is not None:
        exclusion = shapely.union_all((exclusion, blocks.field.footprints))
    soil = clearance.difference(exclusion) if exclusion is not None else clearance
    if batches:
        xy, marks = (np.concatenate(columns) for columns in zip(*batches, strict=True))
        radii = 0.055 + 0.27 * marks[:, 1] ** 1.6
        for sites in bank_moss_sites(atlas, source, xy, marks, radii, shore, seed):
            if (mats := fit_bank_mats(sites, ground_at, soil, centre, humidity)) is not None:
                yield "bank ground", mats
    if blocks is None:
        return
    field = blocks.field
    vertices, faces = field.mesh
    for block, first, last in zip(blocks.blocks, field.face_offsets[:-1], field.face_offsets[1:], strict=True):
        if np.linalg.norm(np.asarray(block.centre[:2]) - centre) > MAT_REACH_M + max(block.radii[:2]):
            continue
        triangles = faces[first:last]
        outline = shapely.MultiPoint(vertices[np.unique(triangles), :2]).convex_hull
        reserved = outline.intersection(clearance)
        if reserved.is_empty:
            continue
        rock_at = indexed_surface_elevations((vertices, triangles))

        def exposed_cap(xy, rock_at=rock_at):
            height = rock_at(xy)
            return np.where(height > ground_at(xy) + 0.025, height, -np.inf)

        rng = np.random.default_rng(int(block.identifier) ^ seed ^ 0x5A29)
        width = np.asarray(block.radii[:2])
        count = min(56, 6 + int(34 * np.prod(width)))
        xy = np.asarray(block.centre[:2]) + width * rng.uniform(-0.78, 0.78, (count, 2))
        marks = rng.random((count, 3))
        radii = np.minimum(0.055 + 0.235 * marks[:, 1] ** 1.6, 0.03 + 0.39 * width.min())
        for sites in bank_moss_sites(atlas, source, xy, marks, radii, shore, seed):
            if (mats := fit_bank_mats(sites, exposed_cap, reserved, centre, humidity)) is not None:
                yield block.identifier, mats
