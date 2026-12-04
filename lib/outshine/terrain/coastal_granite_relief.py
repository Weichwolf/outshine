"""Sheet joints and weathered fractures on exposed coastal granite."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.materials.detail_coordinates import DetailFrame
from outshine.terrain.ground_surface import terrain_triangles
from outshine.terrain.sandstone_relief import bed_recess, cliff_marks
from outshine.terrain.surface_relief import refine_surface_reliefs
from outshine.vegetation.landscape_cover import smooth_ramp
from outshine.vegetation.plant_sites import patch_density

CONTACT_FADE_M = 3.0
WATER_CLEARANCE_M = 0.15


def granite_displacement(points, source, frame, seed):
    xy = points[:, :2]
    dome = patch_density(source, xy, seed ^ 0x5A3E, scale=9.2)
    weathered = patch_density(source, xy, seed ^ 0xAF63, scale=3.0)
    east, north = (frame.origin[:2] + xy * frame.scale[:2]).T
    altitude = points[:, 2] + source.datum
    # The sheet planes follow the convex parent relief. Weathering opens
    # short stretches of the joints rather than cutting a terrace across it.
    sheet = altitude + 3.8 * (dome - 0.5) + 1.2 * (weathered - 0.5)
    recess = bed_recess(sheet, 0.42 + 0.58 * weathered, 6.4, 0.66, seed ^ 0x5B31)

    # The two rock-joint families use geographic coordinates and irregular
    # spacing. Their azimuths, opening widths and depths are inferred priors.
    fractures = np.zeros(len(xy))
    for across, spacing, code in (
        (0.78 * east + 0.63 * north, 20.0, 0x49F8),
        (-0.56 * east + 0.83 * north, 13.0, 0xD775),
    ):
        across = across + 2.8 * dome + 1.0 * weathered + 0.08 * altitude
        cell = np.floor(across / spacing).astype(np.int64)
        mark = cliff_marks(cell, seed ^ code)
        station = spacing * (cell + 0.28 + 0.44 * mark)
        width = 0.9 + 1.9 * cliff_marks(cell, seed ^ code ^ 0x971B)
        opening = 1 - smooth_ramp(abs(across - station), 0.12 * width, width)
        wear = smooth_ramp(0.63 * weathered + 0.37 * mark, 0.30, 0.76)
        persistence = smooth_ramp(0.60 * dome + 0.40 * mark, 0.30, 0.59)
        depth = opening * persistence * (0.46 + 1.69 * wear)
        np.maximum(fractures, depth, out=fractures)
    return np.maximum(recess - fractures, -2.45)


@dataclass(frozen=True, slots=True)
class CoastalGraniteRelief:
    source: object
    habitat: shapely.Geometry
    sea_level: float
    seed: int

    def refine(self, meshes, domain, *, exclusion, reserve=None):
        habitat = self.habitat.intersection(domain).difference(exclusion)
        if not meshes or not habitat.area:
            return meshes
        lo, hi = np.asarray(habitat.bounds).reshape(2, 2)
        frame = DetailFrame.from_source(self.source)

        def displacement(points, distance, _):
            clearance = distance(points[:, :2], CONTACT_FADE_M)
            weight = smooth_ramp(clearance, 0.24, CONTACT_FADE_M)
            relief = weight * granite_displacement(points, self.source, frame, self.seed)
            dry_depth = np.maximum(points[:, 2] - self.sea_level - WATER_CLEARANCE_M, 0)
            return np.maximum(relief, -dry_depth)

        targets = {}
        for key, (vertices, faces) in meshes.items():
            if len(faces):
                faces = np.asarray(faces)
                targets[key] = (vertices, terrain_triangles(faces) if faces.shape[1] == 4 else faces)
        refined = refine_surface_reliefs(
            targets, (lo + hi) / 2, displacement, reach_m=float(max(hi - lo)) / 2,
            step_m=None, clearance_m=0, habitat=habitat, reserve=reserve, retain_coarse=True,
            coarse_error_m=0.12, coarse_levels=3, coarse_edge_bounds_m=(0.90, 3.6),
        )
        return meshes | {key: mesh for key, mesh in refined.items() if mesh is not targets[key]}


def coastal_granite_relief(source, exposed, sand, water_plan, seed):
    ocean_levels = [body.level for body in water_plan if body.water_class == "ocean"]
    if exposed is None or not ocean_levels:
        return None
    reserve = shapely.union_all((*sand, *(body.footprint for body in water_plan)))
    habitat = exposed.footprint.difference(reserve)
    if not habitat.is_empty:
        return CoastalGraniteRelief(source, habitat, max(ocean_levels), seed)
