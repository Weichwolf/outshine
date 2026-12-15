import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bank_stair_links import (
    _free_landing,
    join_bank_stairs,
)
from outshine.architecture.transport.bank_walk import _exit, _section
from outshine.architecture.transport.stair_branches import StairApron
from outshine.architecture.transport.stairs import fit_counted_stairway
from shapely.geometry import LineString, box


def fit(*, reverse=False, drop=2.4, blockers=(), private=False, spur=False, relief=0):
    def height(p):
        return 6 - drop * p[:, 0] / 10 + relief

    axis = np.array([1.0, 0.0])
    first = _section(np.array([0.0, 0.0]), axis, 1.8)
    panel = _exit(first, first + axis * 0.25, 6, "sidewalk", axis, height)
    edge = _section(np.array([10.0, 0.0]), np.array([np.cos(0.1), np.sin(0.1)]), 1.8)
    cap = StairApron(
        shapely.Polygon([*edge, *(edge[::-1] - axis * 0.9)]),
        LineString(edge),
        6 - drop,
        0.9,
        "sidewalk",
    )
    line = LineString([(0, 0), (10, 0)])
    tags = {
        "class": "path",
        "subclass": "footway",
        "access": "private" if private else "yes",
    }
    paths = [(line.reverse() if reverse else line, tags)]
    if spur:
        paths.append((LineString([(5, 0), (5, 5)]), tags))
    incoming = (SimpleNamespace(footprint=box(-4, -0.9, -1, 0.9)), (panel,), line)
    result, used = join_bank_stairs(
        [incoming],
        [cap],
        paths,
        shapely.Polygon(),
        box(-15, -10, 15, 10),
        [cap.footprint, *blockers],
        height,
        (),
    )
    return result, used, cap, panel


class BankStairLinksTests(unittest.TestCase):
    def test_match_both_level_edges_including_the_short_side_of_the_landing(self):
        for reverse in [True, False]:
            for drop in [2.4, -2.4, 3.6]:
                with self.subTest(reverse=reverse, drop=drop):
                    result, used, cap, panel = fit(reverse=reverse, drop=drop)
                    self.assertEqual(used, {id(panel), id(cap)})
                    self.assertEqual(result[0][1], ())
                    flight, (start, end), axis = result[1]
                    self.assertAlmostEqual(axis.length, 10)
                    for p, port in zip([start, end], flight.ports, strict=True):
                        np.testing.assert_allclose(p.heights(port.edge), port.elevation)
                        self.assertTrue(
                            p.edge.buffer(1e-6).covers(LineString(port.edge))
                        )
                    self.assertTrue(end.edge.buffer(1e-6).covers(cap.edge))
                    self.assertTrue(end.footprint.buffer(1e-6).covers(cap.footprint))
                    self.assertAlmostEqual(end.elevation, 6 - drop)
                    self.assertLessEqual(abs(np.diff(flight.heights)).max(), 0.200001)
                    self.assertAlmostEqual(
                        flight.footprint.distance(cap.edge), 1.5, places=5
                    )

    def test_preserve_both_blends_if_the_new_flight_cannot_be_reserved(self):
        for case in [
            {"private": True},
            {"drop": 0.25},
            {"blockers": [box(4, 0, 5, 1)]},
            {"spur": True},
            {"relief": 4},
        ]:
            with self.subTest(case=case):
                result, used, _cap, panel = fit(**case)
                self.assertFalse(used)
                self.assertEqual(len(result), 1)
                self.assertIs(result[0][1][0], panel)

    def test_only_provide_a_level_return_at_a_free_lower_end(self):
        domain = box(-5, -5, 12, 5)

        def height(xy):
            return 4 - 0.3 * xy[:, 0]

        for reverse in (True, False):
            line = LineString([(0, 0), (6, 0)])
            if reverse:
                line = line.reverse()
            stair = fit_counted_stairway(line, 1.8, height(np.array(line.coords)), 10)
            high, low = sorted(stair.ports, key=lambda p: -p.elevation)
            cap = StairApron(
                box(-0.9, -0.9, 0, 0.9),
                LineString(high.edge),
                high.elevation,
                0.9,
                "sidewalk",
            )
            paths = [(line, {"subclass": "steps"}, 1.8)]
            occupied = [stair.footprint]
            pad = _free_landing(cap, [stair], paths, domain, occupied, height)
            self.assertAlmostEqual(pad.footprint.area, 1.8 * 1.5)
            self.assertTrue(pad.edge.equals(LineString(low.edge)))
            self.assertAlmostEqual(pad.elevation, low.elevation)
            blocked = [*occupied, box(7, 0, 9, 3)]
            self.assertIsNone(
                _free_landing(cap, [stair], paths, domain, blocked, height)
            )
            onward = LineString([(6, 0), (9, 0)])
            self.assertIsNone(
                _free_landing(
                    cap, [stair], [*paths, (onward, {}, 1.8)], domain, occupied, height
                )
            )
