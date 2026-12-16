import unittest

import numpy as np
import shapely
from outshine.terrain.wall_ground import WallGround

from lib.experiments.transport.station_clearance import (
    flat_floor,
    obstructions,
    street_contacts,
    tread_floor,
)
from lib.tests.reference.test_platform_transfers import platform, route, trial


def surface(triangles):
    return triangles.reshape(-1, 3), np.arange(triangles.size // 3).reshape(-1, 3)


class StationClearance(unittest.TestCase):
    def test_flush_floor_and_overhead_bridge_do_not_hide_a_vertical_wall(self):
        footprint = shapely.box(-1, 0, 1, 8)
        floor = flat_floor(footprint, -3)
        wall = np.array([[[-2, 3, -4], [2, 3, -4], [0, 3, 1]]])
        scene = {
            "deck": surface(flat_floor(footprint, 0)),
            "paving": surface(floor),
            "wall": surface(wall),
        }
        self.assertEqual(obstructions(scene, floor), ["wall"])

    def test_the_same_beam_clears_the_bottom_but_not_the_top(self):
        island = platform(0)
        hole = shapely.Polygon(island.footprint.interiors[0])
        line = shapely.LineString([(0, 3), (0, 13)])
        stair, _, _ = trial(hole, line, island, -3, shapely.box(-1, 0, 1, 3))
        scene = {
            "low end": surface(flat_floor(shapely.box(-1, 3, 1, 4), 2)),
            "high end": surface(flat_floor(shapely.box(-1, 12, 1, 13), 2)),
        }
        self.assertEqual(obstructions(scene, tread_floor(stair)), ["high end"])

    def test_public_exit_requires_full_width_away_from_the_platform(self):
        passage = shapely.box(-1, -1, 1, 11)
        features = [
            route("footway", [(-5, 0), (0, 0)]),
            route("footway", [(0, 2), (-5, 2)]),
            route("footway", [(0, 4), (-5, 4)], access="private"),
            route("footway", [(0, 6), (-5, 6)], layer=-1),
            route("footway", [(0, 8), (-5, 8)]),
            route("footway", [(-5, 10), (5, 10)]),
        ]
        deck = shapely.box(-2, 7, 2, 9)
        pavement = WallGround.from_triangles(
            flat_floor(shapely.box(-4, -1, 1, 2.5), -4)
        )
        contacts = list(street_contacts(features, deck, passage, pavement))
        self.assertCountEqual([c["support_m"] for c in contacts], [(-4, -4), None])
