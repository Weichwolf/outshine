"""Resolve bedrock ledges where the regional geology and fitted slope agree."""

from dataclasses import dataclass

import numpy as np
import shapely
from scipy.ndimage import distance_transform_edt, maximum_filter

from outshine.geometry.mesh_buffers import index_triangles
from outshine.materials.aeolian_sand import WADI_REGOLITH
from outshine.materials.detail_coordinates import DetailFrame
from outshine.terrain.exposure import TerrainExposure
from outshine.terrain.ground_surface import terrain_triangles
from outshine.terrain.sandstone import (
    COASTAL_STRATA_UNITS,
    PENINSULA_SANDSTONE_UNIT,
    SANDSTONE_SURFACES,
    WADI_SANDSTONE_SURFACES,
    WADI_SANDSTONE_UNIT,
    mapped_sandstone,
    sandstone_weights,
)
from outshine.terrain.surface_relief import (
    refine_surface_relief,
    refine_surface_reliefs,
)
from outshine.vegetation.atlas import CELLS_PER_DEGREE
from outshine.vegetation.landscape_cover import geographic_cover_grid, smooth_ramp
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import SHORE_REACH_M, smoothstep

PENINSULA_RELIEF_REACH_M = 214.0
EXPOSURE_STEP_M = 9.0
LEDGE_STEP_M = 1.85
CONTACT_M = 1.10
MIN_EXPOSURE = 0.28
CLIFF_REACH_M = 1550.0
CLIFF_LIMIT_M = 10.0
CLIFF_CONTACT_M = 6.0
CLIFF_MATERIALS = frozenset(WADI_SANDSTONE_SURFACES) - {WADI_REGOLITH}
COASTAL_CLIFF_REACH_M = 850.0
COASTAL_CLIFF_WIDTH_M = 90.0
COASTAL_PROFILE_LIMIT_M = 9.0
COASTAL_BLUFF_LIMIT_M = 55.0
BLUFF_TOE_M = 0.65


def bedding_relief(points, source, seed):
    xy = points[:, :2]
    broad = patch_density(source, xy, seed ^ 0x12D8, scale=5.9)
    joints = patch_density(source, xy, seed ^ 0xC4A1, scale=1.2)
    sill = points[:, 2] + source.datum + 0.85 * (broad - 0.5)
    principal = np.remainder(sill / 5.08, 1)
    secondary = np.remainder((sill + 0.35 * (joints - 0.5)) / 3.17, 1)
    ledge = smoothstep(np.clip((principal - 0.50) / 0.40, 0, 1)) - principal
    seam = smoothstep(np.clip((secondary - 0.48) / 0.48, 0, 1)) - secondary
    return (1.97 + 0.85 * broad) * ledge + (0.11 + 0.39 * joints) * seam


def peninsula_sandstone_relief(mesh, atlas, source, dem, centre, seed, *, reserve):
    reach = PENINSULA_RELIEF_REACH_M
    low = np.floor((centre - reach) / EXPOSURE_STEP_M) * EXPOSURE_STEP_M
    high = centre + reach + 2 * EXPOSURE_STEP_M
    x, y = (np.arange(a, b, EXPOSURE_STEP_M) for a, b in zip(low, high, strict=True))
    points = np.stack(np.meshgrid(x, y), axis=-1)
    xy = points.reshape(-1, 2)
    exposure = sandstone_weights(
        atlas, source, dem, np.c_[xy, np.zeros(len(xy))], PENINSULA_SANDSTONE_UNIT
    ).reshape(points.shape[:2])
    selected = points[exposure > MIN_EXPOSURE]
    if not len(selected):
        return mesh
    half_step = EXPOSURE_STEP_M / 2
    cells = shapely.box(*(selected - half_step).T, *(selected + half_step).T)
    habitat = shapely.union_all(cells).buffer(4.0, quad_segs=2)
    prior = TerrainExposure(exposure, low, np.full(2, EXPOSURE_STEP_M))

    def displacement(vertices, distance_to_boundary, _):
        xy = vertices[:, :2]
        distance = np.max(np.abs(xy - centre), axis=1)
        range_weight = smoothstep(np.clip((reach - distance) / 28, 0, 1))
        sites = shapely.points(xy)
        setback = np.minimum(
            shapely.distance(sites, habitat.boundary),
            distance_to_boundary(xy, CONTACT_M + 5.4),
        )
        edge = smoothstep(np.clip((setback - CONTACT_M) / 5.4, 0, 1))
        amount = smoothstep(np.clip((prior.sample(xy) - MIN_EXPOSURE) / 0.59, 0, 1))
        return edge * amount * range_weight * bedding_relief(vertices, source, seed)

    return refine_surface_relief(
        mesh, centre, displacement, reach_m=reach, step_m=LEDGE_STEP_M,
        clearance_m=CONTACT_M, reserve=reserve, habitat=habitat,
    )


def cliff_marks(stations, seed):
    code = stations.astype(np.uint32) ^ np.uint32(seed & 0xFFFFFFFF)
    code = (code ^ (code >> 16)) * np.uint32(0x7FEB352D)
    return (code ^ (code >> 15)) / 2**32


def bed_recess(elevation, lateral_wear, spacing, depth_ratio, seed):
    cell = np.floor(elevation / spacing).astype(np.int64)
    planes = cell[:, None] + [-1, 0, 1, 2]
    heights = spacing * (planes + 0.62 * (cliff_marks(planes, seed) - 0.5))
    interval = np.count_nonzero(heights <= elevation[:, None], axis=1) - 1
    lo = np.take_along_axis(heights, interval[:, None], axis=1)[:, 0]
    hi = np.take_along_axis(heights, interval[:, None] + 1, axis=1)[:, 0]
    bed = cell + interval - 1
    thickness = hi - lo
    phase = (elevation - lo) / thickness
    mark = cliff_marks(bed, seed ^ 0x1547)
    centre = 0.27 + 0.44 * cliff_marks(bed, seed ^ 0xA053)
    width = 0.13 + 0.11 * mark
    inside = 0.22 * width
    recess = 1 - smooth_ramp(abs(phase - centre), inside, width)
    wear = smooth_ramp(lateral_wear + 0.18 * (mark - 0.5), 0.43, 0.79)
    # Scale the cut with the width of its sloping sides. Its maximum vertical
    # derivative is 1.5 times depth_ratio, even in the thinnest bed.
    return -depth_ratio * thickness * (width - inside) * wear * recess


def cliff_displacement(points, source, frame, seed):
    """Model metre-scale bedding and joint recesses."""
    xy = points[:, :2]
    broad = patch_density(source, xy, seed ^ 0x6F13, scale=11.7)
    fine = patch_density(source, xy, seed ^ 0x27A1, scale=4.3)
    elevation = points[:, 2] + source.datum
    bed = elevation + 4.8 * (broad - 0.5) + 4.1 * (fine - 0.5)
    bedding = bed_recess(bed, 0.46 * broad + 0.54 * fine, 22.4, 0.30, seed ^ 0x4B6D)
    bedding += bed_recess(bed + 0.7 * fine, fine, 7.1, 0.12, seed ^ 0x5E26)

    east, north = (frame.origin[:2] + xy * frame.scale[:2]).T
    # Keep the main joints near-planar and vary spacing, width and depth by fracture.
    spacing = 56.0
    across = 0.927 * east + 0.375 * north + 6.5 * broad + 4.8 * fine + 0.027 * elevation
    cell = np.floor(across / spacing).astype(np.int64)
    joint = spacing * (cell + 0.17 + 0.66 * cliff_marks(cell, seed ^ 0x152E))
    width = 3.8 + 4.6 * cliff_marks(cell, seed ^ 0x73D2)
    distance = abs(across - joint)
    cut = 1 - smooth_ramp(distance, 0.35 * width, width)
    strength = smooth_ramp(0.57 * broad + 0.43 * cliff_marks(cell, seed ^ 0x97C4), 0.22, 0.75)
    depth = (4.8 + 5.7 * strength) * (0.38 + 0.62 * broad)
    return np.maximum(bedding - depth * cut, -CLIFF_LIMIT_M)


def coastal_cliff_displacement(points, source, frame, seed):
    xy = points[:, :2]
    broad = patch_density(source, xy, seed ^ 0xA74, scale=6.8)
    fine = patch_density(source, xy, seed ^ 0xBC0, scale=2.5)
    elevation = points[:, 2] + source.datum
    bed = elevation + 0.64 * (broad - 0.5)
    recess = bed_recess(bed, 0.35 + 0.65 * broad, 5.8, 0.48, seed ^ 0x897)
    recess += bed_recess(bed + 0.23 * fine, fine, 2.9, 0.18, seed ^ 0x8E6)
    east, north = (frame.origin[:2] + xy * frame.scale[:2]).T
    across = 0.421 * east + 0.907 * north + 4.3 * broad + 0.036 * elevation
    spacing = 23.5
    cell = np.floor(across / spacing).astype(np.int64)
    joint = spacing * (cell + 0.26 + 0.48 * cliff_marks(cell, seed ^ 0xF29))
    width = 0.77 + 1.61 * cliff_marks(cell, seed ^ 0xA95)
    split = 1 - smooth_ramp(abs(across - joint), 0.18 * width, width)
    joint_depth = 2.6 * smooth_ramp(0.53 * broad + 0.47 * cliff_marks(cell, seed ^ 0x73D2), 0.31, 0.79)
    return recess - joint_depth * split


def coastal_bluff_rise(source, shore, ground, fitted, evidence, seed):
    """Retain measured land elevations closer to the wave-cut toe."""
    adjustment = np.zeros(len(ground))
    xy = ground[:, :2]
    index, owners = shore.coast_segments
    (rows, segments), distance = index.query_nearest(
        shapely.points(xy), max_distance=SHORE_REACH_M, all_matches=False, return_distance=True,
    )
    bodies = owners[segments]
    for i in np.unique(bodies):
        body = shore.bodies[i]
        if body.water_class != "ocean":
            continue
        uses = bodies == i
        selected = rows[uses]
        sites = xy[selected]
        inland = distance[uses]
        level = body.heights(source, sites)
        rise = ground[selected, 2] - level
        variation = patch_density(source, sites, seed ^ 0xB9A7, scale=5.4)
        width = 4.3 + 3.4 * variation
        face = level + rise * smoothstep(np.clip((inland - BLUFF_TOE_M) / width, 0, 1))
        exposed = smooth_ramp(rise, 14.0, 37.0) * smooth_ramp(evidence[selected], 0.035, 0.24)
        natural = shore.protection.weight(shapely.points(sites), sites, inland)
        adjustment[selected] = exposed * natural * np.clip(
            face - fitted[selected], 0, COASTAL_BLUFF_LIMIT_M,
        )
    return adjustment


def coastal_strata(atlas, source, dem, water_plan):
    """Expose mapped coastal rock on the land side of the fitted shoreline."""
    if not any(mapped_sandstone(atlas, source, unit) for unit in COASTAL_STRATA_UNITS):
        return {}
    window = shapely.box(*([-COASTAL_CLIFF_REACH_M] * 2), *([COASTAL_CLIFF_REACH_M] * 2))
    ocean_bodies = tuple(body for body in water_plan if body.water_class == "ocean")
    ocean = shapely.union_all([body.footprint for body in ocean_bodies]).intersection(window)
    if ocean.is_empty:
        return {}
    origin = np.array([source.lon, source.lat])
    reach = COASTAL_CLIFF_REACH_M / source.metres
    points, pitch, _ = geographic_cover_grid(source, origin - reach, origin + reach, 32400)
    lon, lat = np.moveaxis(origin + points / source.metres, -1, 0)
    wet = shapely.intersects_xy(ocean, points[..., 0], points[..., 1])
    if not wet.any():
        return {}
    distance = distance_transform_edt(~wet, sampling=pitch[::-1])
    indices = [atlas.geology_indices.get(unit, -1) for unit in COASTAL_STRATA_UNITS]
    mapped = atlas.geology_cells(lat, lon)
    # The 1:1M contacts and the fitted shore have different horizontal resolutions.
    known = np.isin(mapped, indices)
    if not known.any():
        return {}
    map_distance, nearest = distance_transform_edt(~known, sampling=pitch[::-1], return_indices=True)
    mapped = mapped[tuple(nearest)]
    height, _ = dem.sample_with_zoom(lat, lon, allow_missing=True)
    valid = np.isfinite(height)
    elevation = np.where(valid, height, -1e4)
    gy, gx = np.gradient(height, *pitch[::-1])
    grade = np.hypot(gx, gy)
    near_rock = ~wet & valid & np.isfinite(grade) & (map_distance <= 26)
    slope = smooth_ramp(grade, 0.43, 1.13) * (1 - smooth_ramp(distance, 40, COASTAL_CLIFF_WIDTH_M))
    # A coast cell can already be high above the water even when the DEM
    # smooths its grade into the headland. Keep rock exposed on the rebuilt toe.
    sea_level = source.datum + max(body.level for body in ocean_bodies)
    toe = 0.86 * smooth_ramp(elevation - sea_level, 17, 39)
    toe *= smooth_ramp(grade, 0.40, 0.67) * (1 - smooth_ramp(distance, 8, 22))
    exposure = np.where(
        near_rock,
        np.maximum(slope, toe),
        0,
    )
    # A mapped Tamala surface is a cap over the older cliff beds. The crest
    # proxy and cap thickness are local priors for the unsurveyed contact.
    below_crest = maximum_filter(np.where(wet, -1e4, elevation), size=19) - elevation
    cap = (mapped == indices[1]) * (1 - smooth_ramp(below_crest, 4, 11))
    return {
        unit: TerrainExposure(weights.astype("f4"), points[0, 0], pitch)
        for unit, weights in zip(COASTAL_STRATA_UNITS, (exposure * (1 - cap), exposure * cap), strict=True)
        if weights.any()
    }


@dataclass(frozen=True, slots=True)
class SandstoneCliffs:
    source: object
    exposure: TerrainExposure
    habitat: shapely.Geometry
    seed: int
    coastal: bool = False
    coastal_dem: object = None

    @property
    def materials(self):
        return SANDSTONE_SURFACES if self.coastal else CLIFF_MATERIALS

    @property
    def maximum_rise(self):
        return COASTAL_BLUFF_LIMIT_M + COASTAL_PROFILE_LIMIT_M if self.coastal else CLIFF_LIMIT_M

    @classmethod
    def from_scene(cls, atlas, source, dem, seed, *, strata=None):
        if strata:
            raster = next(iter(strata.values()))
            weights = sum(exposure.weights for exposure in strata.values())
            row, col = np.nonzero(weights > 0.045)
            if not len(row):
                return None
            centres = raster.centre + np.column_stack((col, row)) * raster.pitch
            boxes = shapely.box(*(centres - raster.pitch / 2).T, *(centres + raster.pitch / 2).T)
            footprint = shapely.union_all(boxes, grid_size=1e-4).buffer(5, quad_segs=2)
            exposure = TerrainExposure(weights, raster.centre, raster.pitch)
            return cls(source, exposure, footprint, seed, coastal=True, coastal_dem=dem)
        if not mapped_sandstone(atlas, source, WADI_SANDSTONE_UNIT):
            return None
        origin = np.array([source.lon, source.lat])
        reach = CLIFF_REACH_M / source.metres
        points, pitch, _ = geographic_cover_grid(
            source, origin - reach, origin + reach, CELLS_PER_DEGREE,
        )
        weights = sandstone_weights(
            atlas, source, dem, points.reshape(-1, 2), WADI_SANDSTONE_UNIT,
            cliff_grade=(0.22, 0.52),
        ).reshape(points.shape[:2])
        active = points[weights > 0.045]
        if not len(active):
            return None
        half = pitch / 2
        cells = shapely.box(*(active - half).T, *(active + half).T)
        habitat = shapely.union_all(cells, grid_size=1e-4).buffer(1.5 * pitch.max(), quad_segs=2)
        return cls(source, TerrainExposure(weights, points[0, 0], pitch), habitat, seed)

    def refine(self, meshes, domain, *, reserve=None, exclusion=None, shore=None):
        habitat = self.habitat.intersection(domain)
        if not meshes or habitat.is_empty:
            return meshes
        lo, hi = np.asarray(habitat.bounds).reshape(2, 2)
        centre = (lo + hi) / 2
        frame = DetailFrame.from_source(self.source)
        reach_m = COASTAL_CLIFF_REACH_M if self.coastal else CLIFF_REACH_M
        relief = coastal_cliff_displacement if self.coastal else cliff_displacement

        def displacement(points, distance_to_boundary, _):
            xy = points[:, :2]
            reach = np.max(abs(xy), axis=1)
            fade = 1 - smooth_ramp(reach, reach_m - 180.0, reach_m)
            clearance = distance_to_boundary(xy, CLIFF_CONTACT_M)
            contact = smooth_ramp(clearance, 0.25, CLIFF_CONTACT_M)
            exposure = self.exposure.sample(xy)
            rock = smooth_ramp(exposure, 0.045, 0.74)
            weight = fade * contact * rock
            correction = np.zeros(len(points))
            profile = fade * smooth_ramp(clearance, 0.20, 2.25)
            active = (profile > 0) & (exposure > 0.035)
            if self.coastal_dem is not None and shore is not None and active.any():
                # Re-evaluate the fitted bank between the parent DEM vertices.
                # This retains the waterline while resolving the nonlinear bank profile.
                near = xy[active]
                lon, lat = (near / self.source.metres + [self.source.lon, self.source.lat]).T
                raw, _ = self.coastal_dem.sample_with_zoom(lat, lon, allow_missing=True)
                valid = np.isfinite(raw)
                sites = near[valid]
                sea_relative = raw[valid] - self.source.datum - np.sum(sites * sites, axis=1) / 12742000.0
                ground = np.column_stack((sites, sea_relative))
                fitted = shore.heights(self.source, ground)
                indices = np.flatnonzero(active)[valid]
                correction[indices] += weight[indices] * np.clip(
                    fitted - points[indices, 2], -COASTAL_PROFILE_LIMIT_M, COASTAL_PROFILE_LIMIT_M,
                )
                correction[indices] += profile[indices] * coastal_bluff_rise(
                    self.source, shore, ground, fitted, exposure[indices], self.seed,
                )
            bed = np.column_stack((xy, points[:, 2] + correction))
            return correction + weight * relief(bed, self.source, frame, self.seed)

        triangles = {}
        for name, (vertices, faces) in meshes.items():
            if len(faces):
                faces = np.asarray(faces)
                triangles[name] = (np.asarray(vertices), terrain_triangles(faces) if faces.shape[1] == 4 else faces)
        refined = refine_surface_reliefs(
            triangles, centre, displacement, reach_m=float(max(hi - lo)) / 2,
            step_m=None, clearance_m=0.25, reserve=reserve, exclusion=exclusion,
            habitat=habitat, retain_coarse=True, coarse_error_m=0.14 if self.coastal else 0.53,
            coarse_levels=4 if self.coastal else 2,
        )
        return meshes | {
            name: meshes[name] if mesh is triangles[name] else index_triangles(*mesh)
            for name, mesh in refined.items()
        }

    def regional(self, products, tile, exclusion, shore=None):
        meshes = {i: (v, f) for i, (name, v, f) in enumerate(products) if name in self.materials}
        refined = self.refine(meshes, tile, exclusion=exclusion, shore=shore)
        return [
            (name, *refined[i]) if i in refined else (name, v, f)
            for i, (name, v, f) in enumerate(products)
        ]
