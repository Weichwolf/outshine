from types import SimpleNamespace
from unittest import TestCase

import numpy as np
import shapely
from outshine.rendering.water_transmission import capture_meshes
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.water.bed_outcrops import (
    OUTCROP_BED_MATERIAL,
    BedOutcrop,
    outcrop_weights,
)
from outshine.water.optics import optics_profiles
from outshine.water.water_bed import inferred_beds
from outshine.water.water_surface import WaterBody


class BedOutcropTest(TestCase):
    def setUp(self):
        self.source = SimpleNamespace(
            lon=34.82, lat=-14.04, metres=np.array([108000, 110630]), datum=474.5
        )
        self.body = WaterBody(shapely.box(-500, 0, 500, 200), 0, water_class="lake")
        self.regions = ((shapely.box(-12, 0, 12, 90), BedOutcrop(1.0, (14.0, 16.0))),)

    def build(self, domain, outcrop=True):
        ((_, mesh),) = inferred_beds(
            self.source,
            (self.body,),
            domain,
            outcrops={("lake", ""): self.regions} if outcrop else None,
            seed=2083,
        )
        return mesh

    def test_depth_transition_and_shore_contact_stay_stable_across_crops(self):
        mesh = self.build(shapely.box(-20, 0, 90, 72))
        sub = self.build(shapely.box(-8, 30, 8, 60))
        sampler = indexed_surface_elevations(mesh)
        xy = sub[0][:, :2]
        np.testing.assert_allclose(sampler(xy), sub[0][:, 2], atol=1e-10, rtol=0)
        points = np.array([[0, 0], [0, 24], [0, 52], [0, 60], [16, 52], [85, 52]])
        z = sampler(points)
        depth = self.body.heights(self.source, points) - z
        self.assertLess(abs(depth[0]), 1e-8)
        self.assertGreater(depth[1], 7.1)
        self.assertGreater(depth[2], 15.0)
        self.assertGreater(depth[3], 16.0)
        self.assertGreater(depth[4], 7.0)
        self.assertAlmostEqual(depth[5], 7.0)
        weight = outcrop_weights(
            self.source, self.body, np.column_stack((points, z)), self.regions, 2083
        )
        self.assertGreater(weight[1], 0.3)
        self.assertLess(weight[2], weight[1])
        self.assertEqual(weight[3], 0.0)
        self.assertEqual(weight[4], 0.0)

    def test_refraction_subdivision_retains_the_bed_material_field(self):
        bed = self.build(shapely.box(-16, 0, 16, 25))
        vertices, _ = bed
        weights = outcrop_weights(self.source, self.body, vertices, self.regions, 2083)
        world = SimpleNamespace(
            # Keep every source vertex in view for the weight comparison.
            eye=np.array([0.0, 8.0, 32.0]),
            aquatic=SimpleNamespace(
                bed_material=lambda points: (OUTCROP_BED_MATERIAL, weights),
                bed_rock_geometry={},
                waterline_geometry={},
                bed_plants=lambda *args: (),
                floating_roots=lambda *_: (),
            ),
        )
        ((name, detailed, _, _, blend),) = capture_meshes(
            world, self.body, bed, 0.0, np.diag([1., -1., -1.]), np.array([0.0, 0.0, 1.0])
        )
        self.assertEqual(name, OUTCROP_BED_MATERIAL)
        self.assertGreater(len(detailed), len(vertices))
        by_vertex = dict(zip(map(tuple, detailed), blend, strict=True))
        np.testing.assert_array_equal([by_vertex[tuple(v)] for v in vertices], weights)

    def test_beam_measurement_uses_its_rgb_coefficients_and_preserves_secchi(self):
        profiles = optics_profiles(
            [
                {
                    "water_class": "lake",
                    "source_id": "spectral",
                    "beam_extinction_rgb_m_inv": [0.43, 0.28, 0.32],
                },
                {"water_class": "lake", "source_id": "proxy", "secchi_depth_m": 7.0},
            ]
        )
        self.assertEqual(profiles["lake", "spectral"].extinction, (0.43, 0.28, 0.32))
        self.assertAlmostEqual(profiles["lake", "proxy"].extinction[1], 1.7 / 7)
        with self.assertRaisesRegex(ValueError, "three positive RGB coefficients"):
            optics_profiles([{"beam_extinction_rgb_m_inv": [0.43, 0.28]}])
