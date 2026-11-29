import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.transport.pedestrian_overpasses import DECK_DEPTH_M
from outshine.transport.viaducts import LOWER_CLEARANCE
from outshine.world.mesh import assemble


class PedestrianOverpassTest(unittest.TestCase):
    def test_station_stairs_join_raised_platforms_under_a_clear_ceiling(self):
        outline = shapely.box(-18, -20, 18, 20)
        bridge = shapely.LineString(
            [(-9.5, 0), (-9.5, 2), (-8, 4), (8, 4), (9.5, 2), (9.5, 0)]
        )
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("building", outline, {"render_height": 13}),
                *(
                    (
                        "transportation",
                        shapely.LineString([(x, -45), (x, 45)]),
                        {"class": "rail", "subclass": "rail"},
                    )
                    for x in (-3, 3)
                ),
                *(
                    (
                        "transportation",
                        shapely.box(lo, -17, hi, 17),
                        {"class": "path", "subclass": "platform"},
                    )
                    for lo, hi in ((-10, -5.1), (5.1, 10))
                ),
                *(
                    (
                        "transportation",
                        shapely.LineString([(x, -10), (x, 0)]),
                        {"class": "path", "subclass": "steps"},
                    )
                    for x in (-9.5, 9.5)
                ),
                (
                    "transportation",
                    bridge,
                    {
                        "class": "path",
                        "subclass": "footway",
                        "brunnel": "bridge",
                        "layer": 1,
                    },
                ),
            ],
        )
        world = assemble(source, 48)
        (deck,) = world.pedestrian_overpasses
        paving = indexed_surface_elevations(world["paving"])
        for stair in deck.stairs:
            toe = stair.ports[0]
            self.assertGreater(toe.elevation, 1.0)
            section = np.linspace(*toe.edge, num=9)
            np.testing.assert_allclose(paving(section), toe.elevation, atol=2e-6)
            rises = np.diff(stair.heights)
            self.assertLessEqual(rises.max(), 0.20 + 1e-8)
            landings = np.flatnonzero(rises == 0)
            self.assertGreaterEqual(landings.size, 2)
            self.assertLessEqual(max(landings[0], len(rises) - landings[-1] - 1), 17)
        section = np.array([[-3.75, 4.0], [3.75, 4.0]])
        rail_heads = indexed_surface_elevations(world["rail head"])(section)
        np.testing.assert_allclose(rail_heads, 0.532)
        self.assertGreaterEqual(
            deck.elevation - DECK_DEPTH_M - rail_heads.max(), LOWER_CLEARANCE["rail"]
        )

        source.features[0] = ("building", outline, {"render_height": 8})
        self.assertFalse(assemble(source, 48).pedestrian_overpasses)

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
