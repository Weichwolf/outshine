import unittest
from types import SimpleNamespace

import numpy as np
from outshine.terrain.sedimentary_cover import sedimentary_cover


class SedimentaryCoverTest(unittest.TestCase):
    def test_bedding_is_geographic_and_leaves_mapped_water_clear(self):
        def source(lon, datum):
            return SimpleNamespace(
                lon=lon,
                lat=0,
                metres=np.array((100_000.0, 100_000.0)),
                datum=datum,
                covered_height=lambda xy: 100 + xy[:, 0] + lon * 100_000 - datum,
            )

        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (np.where(lat < 0, 80, 60), None)
        )
        recipe = {
            "bounds_wgs84": [-0.0004, -0.0004, 0.0004, 0.0004],
            "cells_per_degree": 50_000,
            "feather_m": 6,
            "strike_dip_deg": [35, 12],
            "exposure_grades": [0.1, 0.6],
            "erosion_detail_m": 2,
            "interface_variation_m": 0.8,
            "talus_reflectance": [0.28, 0.23, 0.17],
            "reflectance_stops": [[70, 0.45, 0.14, 0.06], [135, 0.42, 0.41, 0.30]],
        }
        original = sedimentary_cover(source(0, 100), atlas, recipe, 19).pixels
        shifted = sedimentary_cover(source(0.0001, 180), atlas, recipe, 19).pixels
        np.testing.assert_array_equal(original, shifted)
        self.assertFalse(original[:20].any())
        alpha = original[30, :, 3]
        self.assertLess(alpha[0], alpha[5])
        self.assertGreater(original[30, 30, 1], original[30, 8, 1])

        recipe["beds"] = [
            [70, "bedrock.sedimentary.sandstone"],
            [135, "bedrock.sedimentary.mudstone.red"],
        ]
        recipe["talus"] = "sediment.gravel.angular"
        recipe["regional_incision"] = {
            "minimum_catchment_m2": 160,
            "maximum_depth_m": 6,
            "half_width_m": [3, 7],
            "exposure_grades": [0.08, 0.45],
            "contact_fade_m": 10,
            "tributaries": {
                "minimum_catchment_m2": 24,
                "maximum_depth_m": 2,
                "half_width_m": [2, 3],
            },
            "bedding_ledge": {"reach_m": 4, "maximum_depth_m": 3},
        }
        classified = sedimentary_cover(source(0, 100), atlas, recipe, 19)
        recentered = sedimentary_cover(source(0.0001, 180), atlas, recipe, 19)
        np.testing.assert_array_equal(classified.roughness, recentered.roughness)
        np.testing.assert_allclose(
            classified.incision.weights, recentered.incision.weights
        )
        self.assertFalse(classified.roughness[:20].any())
        self.assertFalse(classified.incision.weights[:20].any())
        self.assertGreater(classified.roughness[30, 30], classified.roughness[30, 8])
        self.assertLess(
            classified.incision.weights[30, 30], classified.incision.weights[30, 8]
        )
        regional = classified.regional_incision.field.weights
        np.testing.assert_allclose(regional, recentered.regional_incision.field.weights)
        self.assertFalse(regional[:20].any())
        self.assertLess(regional[20:].min(), -0.5)

        shrub_atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (np.where(lat < 0, 80, 20), None)
        )
        shrub = sedimentary_cover(source(0, 100), shrub_atlas, recipe, 19)
        self.assertLess(shrub.pixels[30, 30, 3], classified.pixels[30, 30, 3])
        np.testing.assert_array_equal(shrub.incision.weights, classified.incision.weights)
        np.testing.assert_array_equal(shrub.regional_incision.field.weights, regional)
