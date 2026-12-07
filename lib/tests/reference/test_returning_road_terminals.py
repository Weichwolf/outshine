import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.road_terminals import (
    RoadTerminalRun,
    _return_crossing,
)
from outshine.world.returning_terminal_repairs import _layouts


class ReturningRoadTerminalTest(unittest.TestCase):
    def test_returning_route_owns_two_contiguous_sections(self):
        seat = shapely.LineString(
            [(40, 0), (53, 0), (58, 6), (53, 13), (30, 12), (30, -4)]
        )
        ground = shapely.LineString([(40, 0), (0, 0)])
        width = 4.0
        crossing = _return_crossing(seat, ground, width)
        self.assertEqual(crossing, shapely.Point(30, 0))
        self.assertIsNone(
            _return_crossing(shapely.LineString(seat.coords[:3]), ground, width)
        )
        deck = shapely.box(25, -7, 35, 2)
        receiver = SimpleNamespace(
            pavement=deck, footprint=deck, outline_id=42, outline_layer=1
        )
        approach = SimpleNamespace(
            road=SimpleNamespace(axis=ground, grade=0.07),
            sources=(SimpleNamespace(source=11, axis=ground),),
        )
        observed = seat.difference(deck)
        terminal = RoadTerminalRun(
            receiver,
            {"id": 12, "layer": 1},
            width,
            seat,
            approach,
            False,
            False,
            ((12, 1, observed),),
            crossing,
        )
        extent = shapely.box(-10, -10, 70, 20)
        pavement = patch_mesh(
            ground.buffer(width / 2, cap_style="flat"),
            lambda xy: np.zeros(len(xy)),
            np.zeros(2),
            2.0,
        )
        plans = tuple(_layouts(terminal, pavement, extent))
        self.assertTrue(plans)
        layouts, openings, claims = plans[0]
        low, high = layouts
        self.assertEqual(openings, ())
        self.assertEqual(low.span_seams, high.span_seams)
        self.assertAlmostEqual(low.span_seams[0].length, width)
        self.assertTrue(low.footprint.boundary.covers(low.span_seams[0]))
        self.assertTrue(high.footprint.boundary.covers(high.span_seams[0]))
        self.assertEqual(low.axes[0].coords[-1], high.axes[0].coords[0])
        self.assertEqual(high.deck_joins[0][1].outline_id, 42)
        before, after = claims
        self.assertEqual({(way, layer) for way, layer, _ in before}, {(11, 0), (12, 1)})
        self.assertEqual({(way, layer) for way, layer, _ in after}, {(12, 1)})
        owned = shapely.union_all(
            [line for way, _, line in (*before, *after) if way == 12]
        )
        self.assertAlmostEqual(observed.difference(owned).length, 0.0, places=5)


if __name__ == "__main__":
    unittest.main()
