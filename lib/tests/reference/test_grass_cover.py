"""Grass roots follow the rendered terrain, including material cutouts."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.terrain.ground_surface import surface_elevations
from outshine.vegetation.grass_cover import blades
from outshine.vegetation.grass_season import STRAW_BLADES
from outshine.vegetation.meadow import meadow_cover, meadow_tuft, short_tuft
from outshine.vegetation.open_ground import basal_tuft, tall_grass_tuft
from outshine.vegetation.plant_sites import scatter_mesh


class GrassCoverTest(unittest.TestCase):
    def test_open_grass_bends_outward_from_the_initial_lean(self):
        # Each folded cross section has a centre crease and two margins.
        # Only the tip is a single vertex.
        forms = [
            (basal_tuft(), 2),
            *((short_tuft(i), 2) for i in range(3)),
            *((meadow_tuft(tall)[0], 2) for tall in (False, True)),
            (tall_grass_tuft(False), 3),
            (tall_grass_tuft(True), 2),
        ]
        for (vertices, _), segments in forms:
            blades = vertices.reshape(-1, 3 * segments + 1, 3)
            root, first, tip = blades[:, 1], blades[:, 4], blades[:, -1]
            lean = first - root
            reach = tip - first
            self.assertTrue(np.all(root[:, 2] < 0))
            self.assertTrue(np.all(tip[:, 2] > 0))
            self.assertTrue(np.all(np.sum(lean[:, :2] * reach[:, :2], axis=1) > 0))
            self.assertTrue(np.all(reach[:, 2] / (segments - 1) < lean[:, 2]))

    def test_coarse_tall_grass_keeps_the_retained_blade_roots_and_tips(self):
        near = tall_grass_tuft(False)[0].reshape(-1, 10, 3)
        far = tall_grass_tuft(True)[0].reshape(-1, 7, 3)
        self.assertLess(len(far), len(near))
        np.testing.assert_allclose(far[:, [1, -1]], near[:len(far), [1, -1]])

    def test_season_switches_blades_at_the_same_solved_roots(self):
        mesh = (
            ((0, 0, 0), (3, 0, 3), (0, 3, 0), (3, 3, 3)),
            ((0, 1, 2), (1, 3, 2)),
        )
        source = SimpleNamespace(lon=18.0, lat=49.0, metres=np.array([73000, 111000]))
        sites = np.array(((0.6, 0.5), (1.1, 0.5), (4.0, 0.5)))
        marks = np.tile((0.3, 0.4, 0.08), (len(sites), 1))
        anchors = []
        for season, expected in ((0.18, "grass blades"), (0.94, STRAW_BLADES)):
            with (
                patch("outshine.vegetation.grass_cover.tile_sites", return_value=[(sites, marks)]),
                patch("outshine.vegetation.grass_cover.scatter_mesh", wraps=scatter_mesh) as scatter,
            ):
                result = list(blades(
                    mesh, source, np.array([0, 0, 1.7]), 2226,
                    exclude=lambda xy: xy[:, 0] > 1,
                    seasonal_straw=season,
                ))
            self.assertEqual([name for name, _, _ in result], [expected])
            anchors.append(scatter.call_args.args[1])
        np.testing.assert_allclose(anchors, [[[0.6, 0.5, 0.592]]] * 2)

    def test_roots_follow_slopes_without_filling_a_path(self):
        vertices = [
            (0, 0, 0),
            (2, 0, 2),
            (0, 2, 2),
            (2, 2, 4),
            (3, 0, 3),
            (5, 0, 5),
            (3, 2, 5),
        ]
        mesh = vertices, [(0, 1, 2), (1, 3, 2), (4, 5, 6)]
        sites = np.array([(0.25, 0.5), (1, 1), (2.5, 1), (3.5, 1)])
        np.testing.assert_allclose(
            surface_elevations(mesh, sites), [0.75, 2, -np.inf, 4.5]
        )

    def test_meadow_leaves_and_flowers_stop_at_the_solved_path_edges(self):
        vertices = [(x, y, 0.15 * x) for x in (0, 2, 3, 5) for y in (0, 2)]
        mesh = vertices, [(0, 2, 1), (1, 2, 3), (4, 6, 5), (5, 6, 7)]
        xy = np.array([(1, 1), (1.97, 1), (2.5, 1), (3.03, 1), (4, 1)])
        marks = np.tile((0.98, 0.65, 0.10), (len(xy), 1))
        with (
            patch(
                "outshine.vegetation.meadow.tile_sites", side_effect=([(xy, marks)], [])
            ),
            patch(
                "outshine.vegetation.meadow.patch_density",
                return_value=np.full(len(xy) - 1, 0.5),
            ),
        ):
            products = list(
                meadow_cover(mesh, None, np.array([2.5, 1, 2]), 17, focal_pixels=700)
            )
        self.assertIn("meadow purple flowers", {name for name, _, _ in products})
        for _, points, _ in products:
            x = points[:, 0]
            self.assertTrue(np.all((x <= 2) | (x >= 3)))
        self.assertTrue(
            any(
                np.any((points[:, 0] > 1.8) & (points[:, 0] < 2))
                for name, points, _ in products
                if name == "meadow blades"
            )
        )

    def test_midground_meadow_keeps_grass_between_near_plants_and_ground_material(self):
        vertices = [(x, y, 0) for x in (30, 50) for y in (-5, 5)]
        mesh = vertices, [(0, 2, 1), (1, 2, 3)]
        sites = (np.array([(38.0, 0)]), np.array([(0.98, 0.65, 0.10)]))
        with (
            patch("outshine.vegetation.meadow.tile_sites", side_effect=([], [sites])),
            patch(
                "outshine.vegetation.meadow.patch_density", return_value=np.array([0.5])
            ),
        ):
            products = list(
                meadow_cover(mesh, None, np.array([0, 0, 1.7]), 17, focal_pixels=700)
            )
        self.assertEqual(
            [(name, len(faces)) for name, _, faces in products], [("meadow blades", 9)]
        )
