"""Check full-width access from positions beside a planned walk axis."""

import unittest

import numpy as np
import shapely
from outshine.architecture.transport.paved_walk_routes import find_paved_walk
from outshine.contracts import Mesh


def _ramp(grades):
    x = np.array([0, 0.8, 2.75, 5.25, 7.2, 8])
    z = np.r_[0, np.cumsum(np.diff(x) * grades)]
    xy = np.stack(np.meshgrid(x, [-0.55, 0.55], indexing="ij"), axis=2).reshape(-1, 2)
    points = np.c_[xy, np.repeat(z, 2) + 0.02 * xy[:, 1]]
    faces = 2 * np.arange(len(x) - 1)[:, None] + [0, 2, 3, 0, 3, 1]
    return Mesh(points, faces.reshape(-1, 3))


def _route(ramp, start, end, traces=16):
    return find_paved_walk(
        ramp,
        shapely.box(0, -0.5, 8, 0.5),
        start,
        end,
        width=0.8,
        maximum_grade=0.08,
        maximum_crossfall=0.02,
        guides=(shapely.LineString([(0, 0), (8, 0)]),),
        maximum_sites=16,
        maximum_traces=traces,
        allow_detours=False,
    )


class WalkEntryTest(unittest.TestCase):
    def test_merge_on_the_approach_without_rotating_the_steep_middle(self):
        a, b = (1, 0.004), (7, -0.004)
        for landing in (-0.03, 0.04):
            # A rising end panel needs a straight exit until the entire
            # width has cleared it. Only the descending panel can turn.
            ramp = _ramp([landing, -0.03, 0.08, -0.03, landing])
            for start, end in ((a, b), (b, a)):
                with self.subTest(landing=landing, start=start):
                    self.assertIsNone(_route(ramp, start, end, traces=1))
                    trace = _route(ramp, start, end)
                    self.assertIsNotNone(trace)
                    self.assertEqual(trace.coords[0][:2], start)
                    self.assertEqual(trace.coords[-1][:2], end)
                    self.assertTrue(trace.is_simple)
                    self.assertLess(trace.distance(shapely.Point(4, 0)), 1e-7)

    def test_no_lateral_move_when_the_entire_ramp_is_at_both_limits(self):
        ramp = _ramp([0.08] * 5)
        self.assertIsNotNone(_route(ramp, (1, 0), (7, 0)))
        self.assertIsNone(_route(ramp, (1, 0.004), (7, -0.004)))
