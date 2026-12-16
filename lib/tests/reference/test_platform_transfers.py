import unittest
from types import SimpleNamespace

import numpy as np
import shapely

from lib.experiments.transport.platform_transfers import candidates, review, trial


def platform(x, width=3):
    hole = shapely.box(x - width / 2, 3, x + width / 2, 13)
    return SimpleNamespace(
        footprint=shapely.box(x - 4, 1, x + 4, 18).difference(hole),
        heights=lambda xy: np.full(len(xy), 1.25),
    )


def route(kind, line, **tags):
    return (
        "transportation",
        shapely.LineString(line),
        {"class": "path", "subclass": kind, **tags},
    )


class PlatformTransfers(unittest.TestCase):
    def setUp(self):
        self.islands = [platform(0), platform(20)]
        self.gallery = route("corridor", [(-2, 0), (22, 0)], layer=-1)
        self.stairs = (
            "transportation",
            shapely.MultiLineString([[(0, 13), (0, 3)], [(20, 3), (20, 13)]]),
            {"class": "path", "subclass": "steps", "level": 0, "layer": "0"},
        )
        self.first = route("corridor", [(0, 3), (0, 0)], layer=-1)
        self.last = route("corridor", [(20, 3), (20, 0)], layer=-1)

    def test_opposed_stair_directions_share_one_lower_floor(self):
        features = [self.gallery, self.first, self.stairs, self.last]
        [(level, passage, entries)] = candidates(features, self.islands)
        self.assertEqual(level, -1)
        self.assertEqual({i for i, _, _ in entries}, {0, 1})
        for i, slot, line in entries:
            stair, lower, upper = trial(slot, line, self.islands[i], -3, passage)
            self.assertTrue(slot.covers(stair.footprint))
            self.assertEqual([p.elevation for p in stair.ports], [-3, 1.25])
            self.assertTrue(lower.intersects(passage))
            self.assertTrue(self.islands[i].footprint.covers(upper))
            self.assertIsNone(trial(slot, line, self.islands[i], -30, passage))

    def test_report_distinguishes_stair_fit_from_landing_work(self):
        class Local(dict):
            architecture = SimpleNamespace(surface_platforms=self.islands)

        local = Local()
        local["rail ballast"] = (
            np.array([[7.0, -2.0, 0.0], [12.0, -2.0, 0.0], [10.0, 2.0, 0.0]]),
            np.array([[0, 1, 2]]),
        )
        source = SimpleNamespace(
            features=[self.gallery, self.first, self.stairs, self.last]
        )
        rows = list(review(SimpleNamespace(local=local, source=source)))
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertGreater(row["risers"], 0)
            self.assertEqual(row["upper_infill_m2"], 0)
            self.assertEqual(row["lower_extension_m2"], 0)

    def test_inaccessible_or_disconnected_branches_do_not_join(self):
        for override in ({"layer": -2}, {"foot": "no"}, {"access": "private"}):
            last = (*self.last[:2], self.last[2] | override)
            self.assertFalse(
                list(
                    candidates(
                        [self.gallery, self.first, self.stairs, last], self.islands
                    )
                )
            )

    def test_no_fit_through_a_narrow_opening(self):
        p = platform(0, 1)
        slot = shapely.Polygon(p.footprint.interiors[0])
        self.assertIsNone(
            trial(
                slot, self.stairs[1].geoms[0].reverse(), p, -3, self.first[1].buffer(1)
            )
        )
