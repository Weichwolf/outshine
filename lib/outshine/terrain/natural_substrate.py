"""Infer exposed bedrock and loose fragments on natural hillslopes."""

from dataclasses import dataclass

import numpy as np

from outshine.geometry.geodesy import ecef
from outshine.sources.elevation import Elevation
from outshine.terrain.site import sample_site
from outshine.vegetation.plant_sites import earth_pattern
from outshine.water.shore_grade import smoothstep

SUBSTRATE_SURFACES = {
    "ground": "inferred ground substrate",
    "forest floor": "inferred woodland substrate",
    "regional wood": "inferred regional woodland substrate",
}
SUBSTRATE_PARENTS = {surface: parent for parent, surface in SUBSTRATE_SURFACES.items()}
SUBSTRATE_MINERALS = ("bare rock", "scree")
BEDROCK_DETAIL = "exposed bedrock"


@dataclass(frozen=True, slots=True)
class NaturalSubstrate:
    elevation: Elevation
    seed: int

    def sample(self, lat, lon):
        """Area fractions of neutral bedrock and mobile fragments at a site."""
        lon = (lon + 180) % 360 - 180

        def heights(latitude, longitude):
            return self.elevation.sample_with_zoom(latitude, longitude, allow_missing=True)[0]

        site = sample_site(heights, lat, lon, 22.0, landform_m=95.0)
        convex = np.clip(-site.hollow_m / 2.5, 0, 1)
        accumulation = np.clip(site.shelter_m / 10, 0, 1)
        patches = earth_pattern(ecef(lat, lon, 0), self.seed ^ 0x9689, 65.0) - 0.5
        steepness = site.grade + 0.24 * convex - 0.12 * accumulation + 0.20 * patches
        rock = smoothstep(np.clip((steepness - 0.46) / 0.62, 0, 1))
        shifting = site.grade + 0.13 * accumulation + 0.11 * patches
        fragments = (1 - rock) * smoothstep(np.clip((shifting - 0.27) / 0.43, 0, 1))
        fragments *= 0.50 + 0.35 * accumulation
        return np.where(np.isfinite(site.height)[:, None], np.column_stack((rock, fragments)), 0)
