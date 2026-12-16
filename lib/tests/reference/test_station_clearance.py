import unittest

import numpy as np
import shapely
from outshine.terrain.wall_ground import WallGround

from lib.experiments.transport.station_clearance import (
    entrance_clearance,
    flat_floor,
    obstructions,
    street_contacts,
    street_seated,
    tread_floor,
)
from lib.experiments.transport.street_landings import (
    StreetEntry,
    street_profile,
    threshold,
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

    def test_trial_opens_facade_only_at_door_and_preserves_foundations(self):
        island = platform(0)
        hole = shapely.Polygon(island.footprint.interiors[0])
        line = shapely.LineString([(0, 3), (0, 13)])
        stair, lower, upper = trial(hole, line, island, -3, shapely.box(-1, 0, 1, 3))
        profile = shapely.LineString([(-0.9, 14.5, 1.25), (0.9, 14.5, 1.25)])
        apron = threshold(profile, stair.sections[-1], 1.25)
        entry = StreetEntry(stair, lower, upper, apron)
        floor = flat_floor(lower, -3)
        self.assertTrue(street_seated(floor, entry))
        self.assertFalse(street_seated(floor + [0, 0, 0.02], entry))
        wall = np.array([[[-2, 14, 1], [2, 14, 1], [0, 14, 4.0]]])
        scene = {
            "glass": surface(wall),
            "foundation": surface(wall.copy()),
            "street trim": surface(wall - [0.0, 2.0, 0.0]),
        }
        result = entrance_clearance(scene, entry)
        self.assertEqual(result["conflicts"], sorted(scene))
        self.assertEqual(result["after_trial_opening"], ["foundation", "street trim"])
        np.testing.assert_array_equal(scene["glass"][0], wall.reshape(-1, 3))

    def test_overlapping_paving_cannot_supply_two_heights_to_one_door(self):
        tile = shapely.box(-1, -1, 1, 1)
        edge = shapely.LineString([(-0.9, 0), (0.9, 0)])
        pavement = {
            "sidewalk": surface(flat_floor(tile, 0)),
            "paving": surface(flat_floor(tile, 0.02)),
        }
        self.assertIsNone(street_profile(pavement, edge))
