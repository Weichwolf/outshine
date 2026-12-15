import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import building_walls
from outshine.architecture.buildings.facade import HALL, FacadeView, window_proportions
from outshine.architecture.buildings.street_facade import street_openings
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.palette import WINDOW_GLAZING
from outshine.terrain.wall_ground import WallGround
from outshine.world.regional_detail import visible_windows


class HallFrontage(unittest.TestCase):
    footprint = shapely.box(0, 0, 68, 34)

    def test_low_deep_outline_is_only_a_fallback(self):
        tags = {"render_height": 5}
        self.assertEqual(window_proportions(tags, self.footprint), HALL)
        self.assertNotEqual(window_proportions(tags, shapely.box(0, 0, 190, 9)), HALL)
        self.assertEqual(window_proportions({"building": "hangar"}), HALL)
        for mapped in (
            {"building": "apartments"},
            {"shop": "mall"},
            {"historic": "yes"},
            {"building": "industrial", "building:levels": "3"},
            {"render_min_height": 2},
            {"render_height": 15},
        ):
            with self.subTest(mapped=mapped):
                self.assertNotEqual(
                    window_proportions(tags | mapped, self.footprint), HALL
                )

    def test_one_high_light_band_and_piers_clear_the_access_reservation(self):
        mesh = MeshBuffers()

        def service(a, b):
            if a[1] == b[1] == 0:
                return shapely.box(5, 0, 8, 4.6)

        ground = WallGround.from_triangles(
            np.array([[[-2, -1, 0.0], [70, -1, 0.18], [34, 5, 0.09]]])
        )
        building_walls(
            mesh,
            self.footprint,
            0,
            5,
            FacadeView((30, -10)),
            [],
            grounded=True,
            wall="wall",
            windows=HALL,
            blocked_openings=service,
            wall_ground=ground,
        )
        self.assertNotIn("linen curtain", mesh)
        glass = np.asarray(mesh[WINDOW_GLAZING][0])
        front = glass[glass[:, 1] < 0.2]
        self.assertGreater(front[:, 2].min(), 2)
        self.assertGreater(front[:, 2].max(), 4)
        self.assertGreater(front[:, 0].min(), 8)
        ribs = np.asarray(mesh["street trim"][0])
        feet = ribs[(ribs[:, 1] < 0) & (ribs[:, 2] == 0)]
        # Eight piers still contact the sloped surface. One clears the portal.
        self.assertEqual(len(np.unique(feet[:, 0])), 16)
        self.assertGreater(feet[:, 0].min(), 8)

    def test_regional_glass_matches_the_same_high_band_at_street_level(self):
        _, vertices, faces = visible_windows(
            np.array([[-34.0, 150.0]]),
            np.array([[34.0, 150.0]]),
            np.array([7.0]),
            np.array([12.0]),
            np.array([68 * 34]),
            np.array([5.0]),
            700,
            lambda use: np.array([[HALL.width], [HALL.height], [1.0]]),
        )
        expected = [
            box for box, _, _ in street_openings(68, 5, [2] * 10, None, 7, HALL)
        ]
        panels = vertices[faces][:, :, [0, 2]] + [34, -7]
        np.testing.assert_allclose(
            np.c_[panels.min(axis=1), panels.max(axis=1)], expected
        )

    def test_entrance_keeps_its_threshold_and_clear_flanks(self):
        entry = SimpleNamespace(station=6.8, sill=4.2, public_use=None)
        door, *lights = street_openings(20.4, 5, [2, 2, 2], entry, 4, HALL)
        self.assertAlmostEqual(door[0][1], 0.2)
        self.assertEqual(len(lights), 3)
        for opening, _, _ in lights:
            self.assertGreater(shapely.box(*opening).distance(shapely.box(*door[0])), 0)
