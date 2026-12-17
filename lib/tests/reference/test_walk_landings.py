import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.stair_branches import StairApron
from outshine.architecture.transport.stair_landings import fit_landing, local_landings
from outshine.architecture.transport.stairs import StairPort
from outshine.architecture.transport.walk_landings import (
    fit_walk_landing,
    ground_with_landing,
)
from outshine.terrain.lattice import lattice
from outshine.world.ground_contacts import paved_walk_contacts
from shapely.geometry import LineString, Point, Polygon, box


class WalkLandingTest(unittest.TestCase):
    def test_submicron_seam_between_walk_finishes_is_not_a_soil_edge(self):
        _, edges, _ = paved_walk_contacts(
            [box(-3, -1, 0, 1), box(1e-7, -1, 3, 1)], box(-5, -5, 5, 5), {}, {}, {}, ()
        )
        self.assertAlmostEqual(edges.distance(Point(0, 0)), 1)

    def test_paved_apron_continues_soil_margin_but_protects_stair_and_road(self):
        foot = box(0, -1, 1.5, 1)
        port = LineString([(0, -1), (0, 1)])
        stair = box(-2, -1, 0, 1)
        road = box(4, -3, 6, 3)
        for finish in ("sidewalk", "paving", "unpaved path"):
            apron = StairApron(foot, port, 1, 1.5, finish)
            _, edges, _ = paved_walk_contacts(
                [box(1.5, -1, 4, 1)],
                box(-6, -5, 8, 5),
                {0: foot, 1: stair, 2: road},
                {0: 0, 1: "stairs", 2: "road"},
                {0: (apron, finish)},
                (),
            )
            for side in (-1, 1):
                margin = LineString([(0.5, side), (3, side)])
                self.assertEqual(edges.covers(margin), finish != "unpaved path")
            self.assertTrue(edges.disjoint(port))
            self.assertTrue(edges.disjoint(road))
            self.assertGreaterEqual(edges.distance(Point(1.5, 0)), 1)

    def test_fitted_landing_has_one_continuous_soil_edge_across_its_pieces(self):
        extent = box(-4, -5, 12, 5)
        stairs = box(-2, -1, 0, 1)
        port = StairPort((0, 0), np.array([[0, 1], [0, -1]]), 0.0)
        pieces, _, _ = fit_landing(
            np.array([[0.0, 0.0], [6.0, 0.0]]),
            (port, None),
            2.0,
            lambda points: np.zeros(len(points)),
            extent,
            Polygon(),
            stairs,
            "sidewalk",
            (),
        )
        graded = {i: (piece, piece.material) for i, piece in enumerate(pieces)}
        footprints = {i: piece.footprint for i, piece in enumerate(pieces)}
        footprints.update({10: stairs, 11: box(9, -5, 10, 5)})
        names = {i: i for i in graded} | {10: "stairs", 11: "road"}
        walk, edges, obstacles = paved_walk_contacts(
            [box(6, -1, 9, 1)], extent, footprints, names, graded, ()
        )
        self.assertEqual(obstacles, [stairs])
        self.assertTrue(walk.equals(box(0, -1, 9, 1)))
        for side in (-1, 1):
            self.assertTrue(edges.covers(LineString([(1, side), (8, side)])))
        self.assertAlmostEqual(edges.distance(Point(3, 0)), 1)
        self.assertTrue(edges.disjoint(stairs))
        self.assertTrue(edges.disjoint(footprints[11]))

    def test_concrete_panels_follow_the_run_in_both_directions(self):
        axis = np.array([[0.0, 0.0], [4.8, 3.6]])
        side = np.array([-0.8, 0.6])
        port = StairPort((0, 0), np.array([side, -side]), 0.0)
        for reverse in (False, True):
            for material in ("sidewalk", "paving"):
                pieces, _, _ = fit_landing(
                    axis[::-1] if reverse else axis,
                    (None, port) if reverse else (port, None),
                    2.0,
                    lambda xy: np.zeros(len(xy)),
                    box(-8, -8, 8, 8),
                    Polygon(),
                    Polygon(),
                    material,
                    (),
                )
                for piece in pieces:
                    if material == "paving":
                        self.assertIsNone(piece.panel_stations)
                        continue
                    xy = shapely.get_coordinates(piece.footprint)
                    actual = piece.weights(xy) @ piece.panel_stations
                    station = xy @ [0.8, 0.6] / 6
                    expected = 0.25 + 2.5 * (1 - station if reverse else station)
                    np.testing.assert_allclose(actual, expected, atol=1e-6)

    def test_stair_landing_meets_shared_walkway_at_its_existing_height(self):
        port = StairPort((0, 0), np.array([[0, 1], [0, -1]]), 0.5)
        pieces, _, _ = fit_landing(
            np.array([[0.0, 0.0], [6.0, 0.0]]),
            (port, None),
            2.0,
            lambda points: np.zeros(len(points)),
            box(-2, -2, 8, 2),
            Polygon(),
            Polygon(),
            "sidewalk",
            (),
            shared_walk=box(4.5, -0.8, 7, 0.8),
        )

        def height(x):
            point = Point(x, 0.0)
            piece = next(p for p in pieces if p.footprint.covers(point))
            return piece.heights(np.array([[x, 0.0, 0.0]]))[0]

        self.assertAlmostEqual(height(0), port.elevation)
        self.assertGreater(height(2), 0)
        self.assertAlmostEqual(height(4.75), 0)

    def test_crossing_footway_keeps_its_grade_across_the_stair_landing(self):
        stair = SimpleNamespace(
            footprint=box(-2, -1, 0, 1),
            ports=(StairPort((0, 0), np.array([[0, 1], [0, -1]]), 0.4),),
        )
        tags = {"class": "path", "subclass": "footway", "width": 2}
        approach = ("transportation", LineString([(0, 0), (6, 0)]), tags)
        crossing = LineString([(4, -4), (4, 4)])

        def grade(xy):
            return 0.02 * xy[:, 0] + 0.03 * xy[:, 1]

        for layer in (0, 1):
            path = ("transportation", crossing, tags | {"layer": layer})
            pieces, _ = local_landings(
                [approach, path], [stair], box(-8, -8, 8, 8), Polygon(), grade
            )
            for x in (0, 3, 4, 5):
                for y in (-1, 0, 1):
                    piece = next(p for p in pieces if p.footprint.covers(Point(x, y)))
                    z = grade(np.array([[x, y]]))[0]
                    actual = piece.heights(np.array([[x, y, z]]))[0]
                    if x == 0:
                        self.assertAlmostEqual(actual, 0.4)
                    elif layer == 0:
                        self.assertAlmostEqual(actual, z)
                    else:
                        self.assertGreater(actual, z)

    def test_levels_shared_path_and_stitches_back_to_original_slope(self):
        def elevation(xy):
            return xy[:, 0] * 0.04 + xy[:, 1] * 0.13

        grid = np.arange(-20.0, 22, 2)
        z = grid[None, :] * 0.04 + grid[:, None] * 0.13
        ground = BridgeGround(
            SimpleNamespace(height=elevation), *lattice(grid, grid, z)
        )
        axis = LineString([(0, 0), (12.5, 0)])
        tie = LineString([(7.5, -0.9), (7.5, 0.9)])
        apron = fit_walk_landing(ground, axis, tie, 0.08, Polygon(), (), ())
        self.assertIsNotNone(apron)
        surface = ground_with_landing(ground, apron, apron.footprint)

        pairs = np.stack(
            (
                np.c_[np.linspace(7.5, 12.5, 26), np.full(26, -0.85)],
                np.c_[np.linspace(7.5, 12.5, 26), np.full(26, 0.85)],
            )
        )
        z_left, z_right = surface.height(pairs.reshape(-1, 2)).reshape(2, -1)
        self.assertLessEqual(abs(z_left - z_right).max() / 1.7, 0.020002)
        np.testing.assert_allclose(z_left[0], z_right[0], atol=2e-6)
        boundary = shapely.get_coordinates(
            shapely.segmentize(apron.footprint.boundary, 0.13)
        )
        np.testing.assert_allclose(
            surface.height(boundary), elevation(boundary), atol=2e-6
        )

        driveway = (LineString([(10.5, -10), (10.5, 10)]), {"class": "service"})
        self.assertIsNone(
            fit_walk_landing(ground, axis, tie, 0.08, Polygon(), (), (driveway,))
        )
