import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.terrain.exposure import TerrainExposure
from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
    terrain_triangles,
)
from outshine.terrain.lattice import lattice
from outshine.terrain.regional_incision import RegionalIncision
from outshine.terrain.sedimentary_cover import SedimentaryCover, sedimentary_cover
from outshine.water.shore_grade import shore_grade
from outshine.water.water_surface import WaterBody
from outshine.world.geometry_products import LocalGeometry
from outshine.world.region_preparation import LOCAL_RADIUS_M
from outshine.world.scene import SceneView


class SedimentaryCoverTest(unittest.TestCase):
    def test_regional_channel_reaches_local_ground_and_retains_fitted_contacts(self):
        radius = LOCAL_RADIUS_M
        axis = np.linspace(-radius, radius, 65)
        pitch = np.full(2, axis[1] - axis[0])
        origin = np.array((axis[0], axis[0]))
        channel = -4 * np.exp(-((axis - 55) / 9) ** 2)
        incision = RegionalIncision(
            TerrainExposure(np.tile(channel, (len(axis), 1)), origin, pitch),
            contact_fade_m=28,
        )
        cover = SedimentaryCover(
            np.zeros((65, 65, 4), dtype="u1"),
            (-radius - pitch[0] / 2, -radius - pitch[1] / 2, *(1 / (pitch * len(axis)))),
            frozenset(("ground",)),
            incision=TerrainExposure(np.zeros((65, 65)), origin, pitch),
            regional_incision=incision,
        )

        def flat(xy):
            return np.zeros(len(xy))

        ground, grid = lattice(axis, axis, flat)
        road, strip = lattice(np.array((-radius, radius)), np.array((-3, 3)), flat)
        water, cap = lattice(np.array((42, 68)), np.array((-75, -45)), flat)
        scene = SceneView.__new__(SceneView)
        scene.local = LocalGeometry()
        scene.local.geometry.update({
            "ground": (ground, terrain_triangles(grid)),
            "road": (road, terrain_triangles(strip)),
            "water": (water, terrain_triangles(cap)),
        })
        pool = WaterBody(shapely.box(42, -75, 68, -45), 0)
        scene.local.support.shore = shore_grade(
            (pool,), shapely.box(-radius, -radius, radius, radius), shapely.Polygon(),
        )
        scene.sedimentary_cover = cover
        scene.source = SimpleNamespace(
            lon=100.0, lat=39.0, datum=0.0, metres=np.array((86_000.0, 111_132.0)),
        )
        scene.focal = 500.0
        scene.canopy_seed = 19

        scene.refine_sedimentary_terrain(np.zeros(2), 1.7)

        height = indexed_surface_elevations(scene.local["ground"])
        points = np.array(((55, 70), (55, 0), (55, -60), (55, radius), (55, radius - 14)))
        interior, road_contact, water_contact, boundary, transition = height(points)
        self.assertLess(interior, -3.0)
        self.assertEqual(road_contact, 0.0)
        self.assertEqual(water_contact, 0.0)
        self.assertEqual(boundary, 0.0)
        self.assertLess(interior, transition)
        self.assertLess(transition, -0.5)
        np.testing.assert_array_equal(scene.local["road"][0], road)
        np.testing.assert_array_equal(scene.local["water"][0], water)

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
