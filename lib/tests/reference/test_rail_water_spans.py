import unittest
from dataclasses import replace

import numpy as np
import shapely
from outshine.architecture.transport.bridges import WaterCrossing
from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.rail_water_spans import (
    bank_rail_covers,
    split_bank_area,
)
from outshine.architecture.transport.surface_rail import plan_surface_rail
from outshine.architecture.transport.water_span import WaterSpan


class RailWaterSpanTest(unittest.TestCase):
    def setUp(self):
        self.extent = shapely.box(-100, -100, 100, 100)
        self.water = shapely.box(-100, 10, 100, 45)
        deck = shapely.box(-9, -25, 9, 65)
        span = WaterSpan(np.array([0.0, -25.0]), np.array([0.0, 1.0]), 90.0, 5.0, 0.01)
        self.crossing = WaterCrossing(deck, span, deck, 1)

    def covers(self, line, crossing=None):
        return bank_rail_covers(
            [crossing or self.crossing], [((), line)], self.water, self.extent
        )

    def test_train_fits_below_sloping_deck_on_dry_bank(self):
        line = shapely.LineString([(-90, -1), (90, 1)])
        (cover,) = self.covers(line).values()
        [(bed, _)] = plan_surface_rail(
            (),
            self.extent,
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            routes=(line,),
            overpasses=(cover,),
        )
        np.testing.assert_allclose(bed.centreline[[0, -1]], line.coords)
        xy = shapely.get_coordinates(
            shapely.segmentize(line.intersection(cover.footprint), 0.25)
        )
        head = bed.surface.partition_heights(xy) + RAIL_TOP_ABOVE_BED
        self.assertGreaterEqual(
            np.min(cover.soffit(xy) - head), LOWER_CLEARANCE["rail"] - 1e-6
        )

    def test_only_the_crossing_route_ignores_the_bank_patch_boundary(self):
        line = shapely.LineString([(-90, 0), (90, 0)])
        other = shapely.LineString([(-90, -15), (90, -15)])
        covers = self.covers(line)
        bank = shapely.box(-45, -20, 45, 10)
        split = split_bank_area(bank, covers.values(), (line, other))
        self.assertTrue(line.disjoint(split))
        self.assertEqual(other.intersection(split), other.intersection(bank))

    def test_keep_water_abutments_and_incomplete_crossings_closed(self):
        for line in (
            [(0, -50), (0, 70)],
            [(-20, 20), (20, 20)],
            [(-20, 0), (0, 0)],
            [(-20, -24), (20, -24)],
        ):
            self.assertFalse(self.covers(shapely.LineString(line)))
        crown = replace(self.crossing.span, crown=(45.0, 0.01, 200.0))
        self.assertFalse(
            self.covers(
                shapely.LineString([(-20, 0), (20, 0)]),
                replace(self.crossing, span=crown),
            )
        )
