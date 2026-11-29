import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.transport.pedestrian_overpasses import DECK_DEPTH_M
from outshine.transport.viaducts import LOWER_CLEARANCE
from outshine.world.mesh import assemble


class PedestrianOverpassTest(unittest.TestCase):
    def test_walk_joins_both_stairs_and_keeps_the_track_open(self):
        bridge = shapely.LineString([(-8, 0), (8, 0)])
        stairs = (
            shapely.LineString([(-18, 0), (-8, 0)]),
            shapely.LineString([(8, 0), (18, 0)]),
        )
        axis = shapely.LineString([(0, -30), (0, 30)])
        bridge_tags = {"class": "path", "subclass": "footway", "brunnel": "bridge"}
        stairs_tags = {"class": "path", "subclass": "steps"}
        features = [
            ("transportation", axis, {"class": "rail", "subclass": "rail"}),
            ("transportation", bridge, bridge_tags),
            ("transportation", stairs[0], stairs_tags),
            ("transportation", shapely.reverse(stairs[0]), stairs_tags),
            ("transportation", stairs[1], stairs_tags),
        ]
        source = SimpleNamespace(features=features, height=lambda xy: np.zeros(len(xy)))
        source.road_bridge_context = (
            {},
            [
                (axis, features[0][2]),
                (
                    shapely.MultiLineString([stairs[0], [(8 - 0.3e-6, 0), (18, 0)]]),
                    stairs_tags,
                ),
            ],
        )

        world = assemble(source, 32)
        (overpass,) = world.pedestrian_overpasses
        path = indexed_surface_elevations(world["sidewalk"])
        for stair, contact in zip(overpass.stairs, overpass.contacts, strict=True):
            np.testing.assert_allclose(
                path(shapely.get_coordinates(contact)), overpass.elevation
            )
            self.assertAlmostEqual(stair.ports[0].elevation, 0)
            rises = np.diff(stair.heights)
            self.assertGreater(rises[0], 0)
            self.assertLessEqual(max(rises), 0.20 + 1e-8)
        self.assertEqual(len(overpass.supports), 2)

        xy = (
            np.array(np.meshgrid([-0.75, 0.75], np.linspace(-0.6, 0.6, 25)))
            .reshape(2, -1)
            .T
        )
        rails = indexed_surface_elevations(world["rail head"])(xy)
        self.assertTrue(np.isfinite(rails).all())
        clearance = overpass.elevation - DECK_DEPTH_M - rails.max()
        self.assertGreaterEqual(clearance, LOWER_CLEARANCE["rail"])

        features[-1] = (
            "transportation",
            shapely.LineString([(8, 0), (10, 0)]),
            stairs_tags,
        )
        self.assertFalse(assemble(source, 32).pedestrian_overpasses)
