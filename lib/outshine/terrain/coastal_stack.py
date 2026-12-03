"""Reconstruct a documented sea stack inside its fitted ocean contact."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import index_triangles
from outshine.geometry.polygons import polygons
from outshine.materials.detail_coordinates import DetailFrame
from outshine.terrain.ground_surface import (
    cut_terrain,
    partition_triangles,
    terrain_triangles,
)
from outshine.terrain.lattice import lattice
from outshine.terrain.sandstone import SANDSTONE_RECIPES, SANDSTONE_SURFACES
from outshine.terrain.sandstone_relief import coastal_cliff_displacement
from outshine.terrain.surface_relief import lattice_coordinates
from outshine.vegetation.plant_sites import patch_density
from outshine.water.coastal_shoreline import civil_contacts
from outshine.water.shore_grade import smoothstep

GROUND_ROLES = frozenset((*SANDSTONE_SURFACES, "sand", "meadow", "wetland"))


@dataclass(frozen=True, slots=True)
class CoastalStack:
    footprint: shapely.Polygon
    material: str
    mesh: tuple[np.ndarray, np.ndarray]

    @classmethod
    def from_evidence(cls, source, water_plan, row, seed):
        lon, lat = row["longitude"], row["latitude"]
        site = shapely.Point(np.asarray(source.metric(lon, lat)).reshape(2))
        for body in water_plan:
            if body.water_class != "ocean" or body.footprint.distance(site) > 85:
                continue
            for wet in polygons(body.footprint):
                for rim in wet.interiors:
                    land = shapely.Polygon(rim)
                    if land.covers(site) and row["minimum_area_m2"] <= land.area <= row["maximum_area_m2"]:
                        island = land.difference(body.footprint)
                        structures, trails = civil_contacts(source, land)
                        if island.equals(land) and structures.is_empty and trails.is_empty:
                            return cls.build(source, body, land, row, seed)
        return None

    @classmethod
    def build(cls, source, body, footprint, row, seed):
        frame = DetailFrame.from_source(source)
        step, phase = lattice_coordinates(1.25, frame)
        lo, hi = (np.asarray(footprint.bounds).reshape(2, 2) - phase) / step
        x, y = (
            phase[i] + step[i] * np.arange(np.floor(lo[i]), np.ceil(hi[i]) + 1)
            for i in range(2)
        )
        vertices, quads = lattice(x, y, np.zeros(len(x) * len(y)))
        faces = terrain_triangles(quads)
        cuts = partition_triangles(
            vertices, faces, np.zeros(len(faces), dtype=int), (False, True), {1: footprint},
        )
        parts = [(v[f]).reshape(-1, 3) for keep, v, f in cuts if keep]
        points = np.concatenate(parts)
        xy = points[:, :2]
        clearance = shapely.distance(shapely.points(xy), footprint.boundary)
        closure = np.maximum(clearance - 2e-6, 0)
        slant = row["crest_setback_m"]
        weather = patch_density(source, xy, seed ^ 0xBE72, scale=3.73)
        distance = closure / (slant * (0.94 + 0.19 * weather))
        # Rising beds and flatter benches resolve the broad profile of the stack.
        profile = np.interp(
            distance, (0, 0.15, 0.24, 0.45, 0.56, 0.77, 0.86, 1.06),
            (0, 0.18, 0.22, 0.51, 0.55, 0.86, 0.91, 1.0),
        )
        crest = row["rise_m"]
        if (azimuth := row.get("shoulder_azimuth_deg")) is not None:
            angle = np.radians(azimuth)
            direction = np.array((np.sin(angle), np.cos(angle)))
            centre = np.array(footprint.centroid.coords[0])
            span = (shapely.get_coordinates(footprint) - centre) @ direction
            fraction = ((xy - centre) @ direction) / span.max()
            shoulder = smoothstep(np.clip((fraction - 0.10) / 0.52, 0, 1))
            crest = crest - row["shoulder_drop_m"] * shoulder
        level = body.heights(source, xy)
        z = level + crest * profile + smoothstep(profile) * (1.8 * weather - 0.9)
        points[:, 2] = z
        rock = coastal_cliff_displacement(points, source, frame, seed)
        points[:, 2] = np.maximum(z + 0.62 * smoothstep(profile) * rock, level)
        mesh = index_triangles(points, np.arange(len(points)).reshape(-1, 3))
        return cls(footprint, SANDSTONE_RECIPES[row["map_unit"]][0], mesh)

    def replace(self, products, domain):
        if domain.disjoint(self.footprint) or not self.footprint.intersection(domain).area:
            return products
        clipped = self.footprint.intersection(domain)
        new = []
        for name, vertices, faces in products:
            if name in GROUND_ROLES and len(faces):
                points, indices = np.asarray(vertices), np.asarray(faces)
                triangles = terrain_triangles(indices) if indices.shape[1] == 4 else indices
                cut, retained = cut_terrain(points, triangles, clipped)
                if retained is not triangles:
                    vertices, faces = cut, retained
            new.append((name, vertices, faces))
        patch = cut_terrain(*self.mesh, self.footprint.difference(domain))
        new.append((self.material, *index_triangles(*patch)))
        return new


def coastal_stacks(atlas, source, water_plan, seed):
    if atlas is None:
        return ()
    stacks = []
    for row in atlas.manifest.get("coastal_stacks", ()):
        lon, lat = row["longitude"], row["latitude"]
        delta_lon = (lon - source.lon + 180) % 360 - 180
        distance = np.hypot(*(source.metres * [delta_lon, lat - source.lat]))
        if distance <= 2000 and (stack := CoastalStack.from_evidence(source, water_plan, row, seed)):
            stacks.append(stack)
    return tuple(stacks)
