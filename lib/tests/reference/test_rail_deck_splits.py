import unittest
from dataclasses import replace

import numpy as np
import shapely
from outshine.architecture.transport.bridges import cap_mesh
from outshine.architecture.transport.elevated_rail import (
    ElevatedRailDeck,
    deck_footprint,
)
from outshine.architecture.transport.rail_approaches import RailFormation
from outshine.architecture.transport.rail_deck_profiles import RailDeckProfile
from outshine.architecture.transport.rail_deck_splits import deck_splits
from outshine.architecture.transport.rail_itineraries import route_train
from outshine.architecture.transport.rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH
from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler


def approach(a, b, height=3.0):
    line = shapely.LineString([a, b])
    footprint = line.buffer(BALLAST_WIDTH / 2, cap_style="flat")
    mesh = Mesh(
        *cap_mesh(footprint, lambda xy: np.full(len(xy), height + BALLAST_DEPTH))
    )
    return RailFormation(footprint, np.asarray(line.coords), SurfaceSampler(mesh)), ()


class DeckSplitTests(unittest.TestCase):
    def setUp(self):
        tracks = (
            shapely.LineString([(0, 0), (32, 0)]),
            shapely.LineString([(0, 1), (32, 5)]),
        )
        direction = np.array([1.0, 0.0])
        profile = RailDeckProfile(
            np.array([-1.0, 0.0]),
            direction,
            np.array([0, 5, 15, 25, 34]),
            np.array([3.0, 3.0, 3.1, 3.0, 3.0]),
        )
        self.deck = ElevatedRailDeck(
            deck_footprint(tracks),
            tracks,
            (),
            (),
            direction,
            3.0,
            "rail",
            (),
            profile=profile,
        )
        self.courses = [
            ((0, i + 1), shapely.LineString([(-30, 0), line.coords[0]]))
            for i, line in enumerate(tracks)
        ]
        self.beds = [
            approach((-30, 0), (0, 0)),
            approach((32, 0), (56, 0)),
            approach((32, 5), (56, 8)),
        ]

    def test_each_exit_in_both_directions(self):
        switch = deck_splits([self.deck], self.courses, self.beds, ())[id(self.deck)]
        for exit in [(56, 0), (56, 8)]:
            for start, end in [((-30, 0), exit), (exit, (-30, 0))]:
                path, selected = route_train([*self.beds, switch], start, end)
                self.assertEqual(path.coords[0], start)
                self.assertEqual(path.coords[-1], end)
                self.assertTrue(path.covers(selected[-1][0].running_axes[0]))

    def test_requires_a_common_lead_and_compatible_support(self):
        def plan(beds):
            return deck_splits([self.deck], self.courses, beds, ())

        self.assertFalse(plan(self.beds[:-1]))
        self.assertFalse(plan([*self.beds[:-1], approach((32, 5), (56, 8), 4.0)]))
        self.assertFalse(
            plan([*self.beds[:-1], (replace(self.beds[-1][0], gauge_m=1.0), ())])
        )
        self.assertFalse(plan([*self.beds, approach((-30, 1), (0, 1))]))
        self.courses[0] = ((4, 1), self.courses[0][1])
        self.assertFalse(plan(self.beds))
