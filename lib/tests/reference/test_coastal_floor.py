import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.materials.ground_detail import ground_detail
from outshine.materials.needle_litter import NEEDLE_FLOOR, NEEDLE_LITTER, NEEDLE_TRAIL
from outshine.materials.palette import (
    GROUND_BLENDS,
    SECONDARY_GROUND_BLENDS,
    SHOULDER_TARGET_BLEND,
)
from outshine.terrain.woodland_floor import trail_litter_weights
from outshine.vegetation.coastal_floor import CoastalFloor
from outshine.world.scene import SceneView
from shapely.geometry import LineString, box


class CoastalFloorTest(unittest.TestCase):
    def setUp(self):
        self.source = SimpleNamespace(
            lon=-123.0, lat=49.0, metres=np.array([72_000, 111_000])
        )
        self.floor = CoastalFloor(
            self.source, box(0, -20, 40, 20), np.array([[12.0, 0.0]]), 2083
        )

    def test_needle_litter_fades_and_keeps_the_existing_tread_weight(self):
        view = SceneView.__new__(SceneView)
        edge = LineString([(-4, 0), (40, 0)])
        view.local = SimpleNamespace(support=SimpleNamespace(trail_litter_edges=edge))
        view.coastal_floor = self.floor
        view.substrate_blends = {}
        view.source, view.canopy_seed = self.source, self.floor.seed
        points = np.array([[-2.0, 0, 1], [2.5, 0, 1], [12.0, 0, 1], [12.0, 1.3, 1]])
        faces = np.array([[0, 1, 3], [1, 2, 3]])
        name, verts, same_faces = view.coastal_floor_surface(
            "forest floor", points, faces
        )
        self.assertEqual(name, NEEDLE_FLOOR)
        self.assertEqual(GROUND_BLENDS[name], NEEDLE_LITTER)
        self.assertIs(verts, points)
        self.assertIs(same_faces, faces)
        np.testing.assert_array_equal(view.ground_blend(name, verts), (0, 0.5, 1, 1))

        name, verts, _ = view.coastal_floor_surface("unpaved path", points, faces)
        self.assertEqual(name, NEEDLE_TRAIL)
        self.assertEqual(
            SECONDARY_GROUND_BLENDS[name], (NEEDLE_LITTER, SHOULDER_TARGET_BLEND)
        )
        np.testing.assert_array_equal(
            view.ground_blend(name, verts)[:, 0],
            trail_litter_weights(edge, points, self.source, self.floor.seed),
        )
        np.testing.assert_array_equal(
            view.ground_blend(name, verts)[:, 1], (0, 0.5, 1, 1)
        )
        outside = points + [-45, 0, 0]
        self.assertEqual(
            view.coastal_floor_surface("unpaved path", outside, faces)[0], "unpaved path"
        )

    def test_root_shelter_favours_ground_cover_over_open_litter(self):
        xy = np.array([[-6.0, 0], [12.0, 0], [26.0, 0]])
        with patch(
            "outshine.vegetation.coastal_floor.patch_density",
            side_effect=lambda _, xy, *args, **kwargs: np.full(len(xy), 0.40),
        ):
            woodland = self.floor.understory_weight(xy)
            moss = self.floor.moss_suitability(
                xy, lambda points: np.full(len(points), 0.34)
            )
            np.testing.assert_array_equal(
                self.floor.generic_exclusion(xy), (False, True, True)
            )
        self.assertEqual(woodland[0], 1)
        self.assertGreater(woodland[1], woodland[2] + 0.2)
        self.assertEqual(moss[0], 0.34)
        self.assertGreater(moss[1], moss[2] + 0.2)

    def test_packed_needle_litter_retains_colour_and_relief(self):
        texels = ground_detail(NEEDLE_LITTER)
        self.assertEqual(texels.shape, (512, 512, 4))
        self.assertTrue(np.isfinite(texels).all())
        self.assertGreater(np.std(texels[..., 0]), 0.045)
        self.assertGreater(np.std(texels[..., 2]), 0.035)
