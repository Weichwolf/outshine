"""Continuous foliated rock on evidenced coastal outcrops."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.geodesy import LocalMetricFrame, metres_at
from outshine.terrain.exposure import PolygonExposure
from outshine.terrain.natural_relief import relief_contacts
from outshine.terrain.substrates.bedrock.metamorphic.greenschist import SCHIST_SURFACES
from outshine.terrain.surface_relief import refine_surface_reliefs
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import smoothstep

SCHIST_PROFILE = "lapataia-coastal-schist"
BED_SPACING_M = 0.81


def _bed_boundary(index):
    # Keep shifts below half a bed so boundaries remain ordered.
    return BED_SPACING_M * (index + 0.20 * np.sin(index * 2.39996) + 0.08 * np.sin(index * 5.27934))


@dataclass(frozen=True, slots=True)
class CoastalSchist:
    exposure: PolygonExposure
    source: LocalMetricFrame
    seed: int
    metric: np.ndarray
    strike: np.ndarray

    def foliation(self, xy):
        origin = np.array([self.source.lon, self.source.lat])
        points = (origin + xy / self.source.metres) * self.metric
        along = points @ self.strike
        across = points @ np.array([-self.strike[1], self.strike[0]])
        bend = patch_density(self.source, xy, self.seed ^ 0xFE12, scale=3.2) - 0.5
        blocks = patch_density(self.source, xy, self.seed ^ 0xC87E, scale=6.8) - 0.5
        folded = across + 1.34 * bend + 3.6 * blocks
        joints = abs(np.sin(np.pi * (along / 5.4 + 0.68 * bend + 1.45 * blocks)))
        return folded, smoothstep(np.clip((joints - 0.14) / 0.67, 0, 1)), blocks

    def sample(self, xy):
        weights = self.exposure.sample(xy)
        present = weights > 0
        if present.any():
            xy = xy[present]
            _, joints, _ = self.foliation(xy)
            cover = patch_density(self.source, xy, self.seed ^ 0x447C, scale=2.8)
            pockets = smoothstep(np.clip((cover - 0.22) / 0.46, 0, 1))
            weights[present] *= 0.16 + 0.84 * pockets * (0.52 + 0.48 * joints)
        return weights

    def displacement(self, points):
        xy = points[:, :2]
        folded, joints, blocks = self.foliation(xy)
        # Shape broad cleavage faces on the inherited slope. Heights use the
        # geographic datum to keep the ledges fixed across local scene frames.
        station = points[:, 2] + self.source.datum + 0.19 * folded
        bed = np.floor(station / BED_SPACING_M)
        bed += (station >= _bed_boundary(bed + 1)).astype(int) - (station < _bed_boundary(bed))
        lower = _bed_boundary(bed)
        thickness = _bed_boundary(bed + 1) - lower
        phase = (station - lower) / thickness
        riser = smoothstep(np.clip((phase - 0.50 - 0.15 * blocks) / 0.42, 0, 1))
        ledges = (riser - phase + 0.62) * (0.51 + 0.26 * blocks)
        laminations = 0.04 * np.sin(2 * np.pi * (station / 0.41 + folded / 6.5))
        height = 0.065 + joints * (ledges + laminations)
        return height * self.exposure.sample(xy)

    def refine(self, local, domain):
        substrates = {name: local[name] for name in SCHIST_SURFACES if name in local}
        centre = np.asarray(domain.centroid.coords[0])
        reach = (domain.bounds[2] - domain.bounds[0]) / 2
        reserve, exclusion = relief_contacts(
            local, centre, reach, substrates, 0.90,
            exclusion=local.support.shore.protection.footprint,
        )

        def displacement(points, boundary, _sample):
            xy = points[:, :2]
            contact = smoothstep(np.clip((boundary(xy, 1.4) - 0.13) / 1.20, 0, 1))
            return contact * self.displacement(points)

        return refine_surface_reliefs(
            substrates, centre, displacement, reach_m=reach, step_m=None, clearance_m=0,
            reserve=reserve, exclusion=exclusion,
            habitat=self.exposure.footprint, retain_coarse=True, coarse_error_m=0.008,
            coarse_levels=6, coarse_edge_bounds_m=(0.09, 0.48),
        )


def coastal_schist(atlas, source, domain, water_plan, protection, seed):
    if atlas is None:
        return None
    origin = np.array([source.lon, source.lat])
    bounds = np.asarray(domain.bounds).reshape(2, 2) / source.metres + origin
    observed = [
        shapely.transform(area, lambda xy: source.metric(*xy.T))
        for profile, area in atlas.rock_outcrops(shapely.box(*bounds.ravel()))
        if profile == SCHIST_PROFILE
    ]
    if not observed:
        return None
    footprint = shapely.union_all(observed).intersection(domain)
    wet_or_reserved = shapely.union_all([
        protection,
        *(body.footprint for body in water_plan if body.footprint.intersects(footprint)),
    ])
    footprint = footprint.difference(wet_or_reserved)
    if footprint.is_empty:
        return None
    # The material and deformation prior are versioned with the observed outcrop.
    prior = atlas.manifest["sources"]["lapataia-west-shore"]["foliation"]
    angle = np.radians(prior["strike_deg"])
    shapely.prepare(footprint)
    return CoastalSchist(
        PolygonExposure(footprint, footprint.boundary, 2.1), source, seed,
        metres_at(prior["reference_latitude_deg"]), np.array([np.sin(angle), np.cos(angle)]),
    )
