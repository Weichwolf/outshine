import unittest
from types import SimpleNamespace

import numpy as np
from outshine.rendering.portal_irradiance import (
    SIDE,
    TANGENT,
    floor_anchor,
    hidden_irradiance,
    portal_weight,
    upward_projection,
)
from shapely.geometry import box


class PortalIrradianceTest(unittest.TestCase):
    def test_covered_walk_fades_into_the_open_and_excludes_other_levels(self):
        passage = SimpleNamespace(corridor=box(-1, -5, 1, 5), floor_m=0, crown_m=3)
        world = SimpleNamespace(
            local=SimpleNamespace(
                architecture=SimpleNamespace(covered_walks=[passage])
            ),
            eye_height_m=1.7,
        )
        for y, z, expected in [(4, 1.7, 1), (5.85, 1.7, 0.5), (7, 1.7, 0), (4, 4, 0)]:
            world.eye = np.array([0, y, z])
            self.assertAlmostEqual(portal_weight(world), expected)

    def test_probe_follows_the_floor_and_rejects_an_occluding_near_wall(self):
        forward = np.array([0.0, 1.0, 0.0])
        up = np.array([0.0, 0.0, 2.0])
        row = (np.arange(360) + 0.5) / 360
        depth = 1.7 / np.maximum(0.001, 2 * (1 - 2 * row[:, None]))
        normals = np.full((*depth.shape, 3), [128, 128, 255], dtype="u1")
        anchor = floor_anchor(depth, normals, forward, up, 1.7)
        np.testing.assert_allclose(anchor, [0, 3.4, -1.7], atol=0.05)
        self.assertIsNone(floor_anchor(np.ones_like(depth), normals, forward, up, 1.7))
        self.assertIsNone(floor_anchor(depth, normals, np.array([0, 0, 1]), up, 1.7))
        normals[:] = [128, 0, 128]
        self.assertIsNone(
            floor_anchor(np.full_like(depth, 3.4), normals, forward, up, 1.7)
        )

    def test_upward_capture_integrates_the_solid_angle_of_a_diffuse_disc(self):
        origin = np.array([3.0, -4.0, 5.0])
        matrix = upward_projection(origin)
        clip = matrix @ np.r_[origin + [4.0, -4.0, 1.0], 1.0]
        np.testing.assert_allclose(clip[:2] / clip[3], [1, 1])
        coords = (np.arange(SIDE) + 0.5 - SIDE / 2) * (2 * TANGENT / SIDE)
        disc = np.hypot(coords[:, None], coords[None, :]) <= 1
        light = np.zeros((SIDE, SIDE, 4))
        light[disc] = [1, 0.5, 0.2, 8]
        # A disc with radius equal to its height has a view factor of 1/2.
        view = np.eye(3)[[2, 0, 1]]

        def sample(depth):
            return hidden_irradiance(light, np.zeros(3), 2.0, depth, *view)

        depth = np.full((32, 32), 8.0)
        np.testing.assert_array_equal(sample(depth), 0)
        depth.fill(2)
        np.testing.assert_allclose(sample(depth), [0.5, 0.25, 0.1], atol=0.002)
        depth[::2, ::2] = 8
        np.testing.assert_array_equal(sample(depth), 0)
        light[disc, 3] = 1
        depth.fill(0.5)
        np.testing.assert_array_equal(sample(depth), 0)
