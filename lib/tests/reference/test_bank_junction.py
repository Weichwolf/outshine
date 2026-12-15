import unittest

import numpy as np
import shapely
from outshine.architecture.transport.bank_crossing import StreetTransition
from outshine.architecture.transport.bank_junction import fit_junction
from outshine.architecture.transport.bank_walk import _exit, _fork, _section, _strip
from shapely.geometry import LineString, box


def hillside(reverse=False, *, private=False, slope=-0.04):
    def line(*points):
        return LineString(points[::-1] if reverse else points)

    def height(points):
        x, y = points.T
        return 10 + slope * x - 0.27 * (y + 2.75)

    road = line((0, -30), (0, 0))
    routes = [(line((0, 0), (x, 0)), {"class": "minor"}) for x in [-25, 25]]
    pavement = box(-25, -2.75, 25, 2.75).union(box(-1.7, -30, 1.7, 0))
    paths = [
        (line((x, -5), (x, 5)), {"class": "path", "subclass": "footway"}, 1.8)
        for x in (-7.5, 7.5)
    ]
    walk = line((-25, 5), (25, 5))
    paths.append(
        (
            walk,
            {
                "class": "path",
                "subclass": "footway",
                "access": "private" if private else "yes",
            },
            1.8,
        )
    )
    direction = np.array([0.0, 1.0])
    left, right = [_section(np.array([x, -2.75]), direction, 1.8) for x in (-7.5, 7.5)]
    near = _exit(
        left - 0.6 * direction, left, height(left).mean(), "sidewalk", direction, height
    )
    far = _fork(
        right - direction,
        (direction, right),
        direction,
        height(right)[0],
        np.array([slope, 0]),
        "sidewalk",
        height,
    )
    first = _section(np.array([0.0, -7.75]), direction, 3.4)
    last = first + 5 * direction
    arm = StreetTransition(
        _strip(first, last),
        LineString(),
        10.75,
        5,
        "road",
        first.mean(axis=0),
        np.array([slope, 0]),
        shapely.MultiLineString(list(zip(first, last, strict=True))),
        direction,
        height,
    )
    return fit_junction(
        (None, (near,), None),
        [(None, (far,), None), (None, (), None)],
        [arm],
        road,
        paths[1][0],
        paths,
        routes,
        pavement,
        height,
    )


class BankJunctionTests(unittest.TestCase):
    def test_match_both_kerbs_and_the_full_side_street(self):
        for reverse in (True, False):
            branch, flights, _, stairs, works, _ = hillside(reverse)
            self.assertEqual(len(stairs), 2)
            table, side, *_ = works
            self.assertLessEqual(np.max(abs(table.gradient)), 0.08)
            self.assertAlmostEqual(table.footprint.area, 18.24 * 5.5, places=5)
            for panel in (branch[1][0], flights[0][1][0], side):
                xy = np.linspace(*panel.lip, 33)
                np.testing.assert_allclose(
                    panel.heights(xy), table.heights(xy), atol=1e-7
                )
            for stair, panels, _ in stairs:
                for port, panel in zip(stair.ports, panels[:2], strict=True):
                    np.testing.assert_allclose(panel.heights(port.edge), port.elevation)
            self.assertGreater(
                sum(p.footprint.area for p in works if p.material == "ground"), 10
            )

    def test_reject_a_private_walk_or_an_infeasible_grade(self):
        self.assertIsNone(hillside(private=True))
        self.assertIsNone(hillside(slope=-0.16))
