"""Infer exposed bedrock and loose fragments on natural hillslopes."""

from dataclasses import dataclass

import numpy as np

from outshine.geometry.geodesy import ecef
from outshine.sources.elevation import Elevation
from outshine.terrain.site import (
    DEMHeights,
    sample_grade,
    sample_shelter,
    site_and_grade,
)
from outshine.vegetation.plant_sites import earth_pattern
from outshine.water.shore_grade import smoothstep

SUBSTRATE_SURFACES = {
    "ground": "inferred ground substrate",
    "forest floor": "inferred woodland substrate",
    "regional wood": "inferred regional woodland substrate",
}
SUBSTRATE_PARENTS = {surface: parent for parent, surface in SUBSTRATE_SURFACES.items()}
SUBSTRATE_MINERALS = ("bare rock", "scree")
SUBSTRATE_PROBE_M = 22.0
BEDROCK_DETAIL = "exposed bedrock"


@dataclass(frozen=True, slots=True)
class NaturalSubstrate:
    elevation: Elevation
    seed: int

    def sample(self, lat, lon):
        """Area fractions of neutral bedrock and mobile fragments at a site."""
        lon = (lon + 180) % 360 - 180

        heights = DEMHeights(self.elevation)
        return self._fractions(lat, lon, *sample_grade(heights, lat, lon, SUBSTRATE_PROBE_M))

    def sample_with_site(self, lat, lon, slope_m, landform_m, *, site_datum=None):
        """Sample the same normalized positions for vegetation and substrate."""
        site, grade = site_and_grade(
            DEMHeights(self.elevation), lat, lon, slope_m, landform_m, SUBSTRATE_PROBE_M, site_datum=site_datum,
        )
        return site, self._fractions(lat, lon, *grade)

    def _fractions(self, lat, lon, height, grade, hollow):
        # Patches lie in [-0.5, 0.5]. Even the maximum additions to grade
        # (0.34 for rock and 0.185 for fragments) cannot expose flat sites.
        # Above 1.30 even the maximum reduction (0.22) leaves saturated rock.
        valid = np.isfinite(height)
        selected = np.flatnonzero(valid & (grade >= 0.08) & (grade <= 1.31))
        result = np.zeros((len(lat), 2))
        result[valid & (grade > 1.31), 0] = 1
        if not len(selected):
            return result
        lat, lon, grade = lat[selected], lon[selected], grade[selected]
        shelter = sample_shelter(DEMHeights(self.elevation), lat, lon, height[selected], 95.0)
        convex = np.clip(-hollow[selected] / 2.5, 0, 1)
        accumulation = np.clip(shelter / 10, 0, 1)
        patches = earth_pattern(ecef(lat, lon, 0), self.seed ^ 0x9689, 65.0) - 0.5
        steepness = grade + 0.24 * convex - 0.12 * accumulation + 0.20 * patches
        rock = smoothstep(np.clip((steepness - 0.46) / 0.62, 0, 1))
        shifting = grade + 0.13 * accumulation + 0.11 * patches
        fragments = (1 - rock) * smoothstep(np.clip((shifting - 0.27) / 0.43, 0, 1))
        fragments *= 0.50 + 0.35 * accumulation
        result[selected, 0] = rock
        result[selected, 1] = fragments
        return result
