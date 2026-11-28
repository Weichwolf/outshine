import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.transport.tram_rails import RAIL_HEAD_SPACING_M
from outshine.transport.viaducts import LOWER_CLEARANCE, SLAB_DEPTH
from outshine.world.mesh import assemble


class RoadBridgeTest(unittest.TestCase):
    def test_curved_single_lane_deck_connects_both_ends_above_surface_tram(self):
        start, finish = (-95.0, -8.0), (98.0, 12.0)
        west, east = (-111.0, -8.0), (114.0, 16.0)
        elevated = shapely.LineString([start, (-27, -8), (18, 6), (45, 6), finish])
        tram = shapely.LineString([(0, -42), (0, 42)])
        road = {"class": "secondary", "oneway": 1}
        rail = {"class": "transit", "subclass": "tram"}
        lower = (
            (shapely.LineString([west, start]), road),
            (shapely.LineString([finish, east]), road),
            (tram, rail),
        )

        def ground(xy):
            return np.asarray(xy) @ [0.01, 0.005]

        source = SimpleNamespace(
            features=[
                ("transportation", elevated, road | {"brunnel": "bridge", "layer": 1}),
                *(("transportation", line, tags) for line, tags in lower),
            ],
            height=ground,
            road_bridge_context=({(1, start): west, (1, finish): east}, lower),
            street_tram_lines=(tram,),
        )
        meshes = assemble(source, 115.0)
        [deck] = meshes.road_bridges
        self.assertAlmostEqual(deck.width, 3.25)
        centre = deck.sections.mean(axis=1)
        anchors = centre[[0, -1]]
        np.testing.assert_allclose(deck.height(anchors), ground(anchors), atol=1e-6)
        self.assertTrue(all(np.linalg.norm(anchors - (start, finish), axis=1) > 1))
        slope = np.diff(deck.height(centre)) / np.diff(deck.station)
        self.assertLessEqual(np.max(abs(slope)), 0.12 + 1e-6)

        crossing = elevated.intersection(tram)
        xy = shapely.get_coordinates(crossing)
        road_surface = indexed_surface_elevations(meshes["road"])
        self.assertAlmostEqual(road_surface(xy)[0], deck.height(xy)[0])
        verification = np.stack(
            np.meshgrid(
                np.array([-0.5, 0.5]) * RAIL_HEAD_SPACING_M, np.linspace(-7, 7, 81)
            ),
            axis=-1,
        ).reshape(-1, 2)
        rail_z = indexed_surface_elevations(meshes["rail head"])(verification)
        self.assertTrue(np.isfinite(rail_z).all())
        top_z = deck.height(verification)
        under = np.isfinite(top_z)
        self.assertTrue(under.any())
        clearance = top_z[under] - SLAB_DEPTH - rail_z[under]
        self.assertGreaterEqual(clearance.min(), LOWER_CLEARANCE["transit"])
        vertices = deck.top.vertices
        self.assertGreaterEqual((vertices[:, 2] - ground(vertices[:, :2])).min(), -1e-6)
        self.assertIn("bridge deck", meshes)
