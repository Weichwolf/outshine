import unittest
from types import SimpleNamespace

import numpy as np
from outshine.architecture.transport.bank_junction import _transition
from outshine.architecture.transport.bank_link import link_street
from outshine.architecture.transport.bank_walk import _fork, _panel, _strip
from shapely.geometry import LineString, Polygon, box


def street(*, reverse=False, rise=3.0, blocks=(), private=False, skew=0):
    def line(*points):
        return LineString(points[::-1] if reverse else points)

    def height(p):
        return 12 + rise - 0.3 - 0.16 * p[:, 1]

    direction = np.array([1.0, 0.0])
    normal = np.array([0.0, 1.0])
    first = np.array([[0.0, -2.75], [0.0, 2.75]])
    last = first + 6 * direction
    plane = _panel(
        _strip(first, last), [first, last], 12.0, "road", first[1], -0.076 * normal
    )
    arm = _transition(first, last, direction, plane, height)
    entry = np.array([[54.1, -3.5], [55.9, -3.5]])
    fork = _fork(
        entry,
        (normal, entry + 0.75 * normal),
        normal,
        12 + rise + 0.418,
        np.zeros(2),
        "sidewalk",
        height,
    )
    access = (SimpleNamespace(material="sidewalk"), (plane,), None)
    branch = line((62, 4.2), (62, 5.5))
    continuation = line((62, 5.5), (62, 15))
    tags = {
        "class": "path",
        "subclass": "footway",
        "access": "private" if private else "yes",
    }
    return link_street(
        arm,
        access,
        (None, (fork,), None),
        line((-5, 4.2), (55, 4.2), (100, 4.2)),
        line((55, -4.4), (55, 4.2)),
        1.8,
        Polygon(
            [
                (-10, -2.75),
                (100, -2.75),
                (100, 2.75 - skew),
                (55.9, 2.75 - skew),
                (55, 2.75),
                (-10, 2.75),
            ]
        ),
        blocks,
        height,
        [(branch, tags, 1.8), (continuation, tags, 1.8)],
    )


class BankLinkTests(unittest.TestCase):
    def test_continuous_street_and_walk_in_both_directions(self):
        for reverse in (True, False):
            result = street(reverse=reverse, blocks=[box(20, 4.8, 25, 9)])
            self.assertIsNotNone(result)
            receiver, outlet, panels, _ = result
            road, table, tie, path, corner, apron, *verges = panels
            for panel in [road, tie]:
                edge = np.asarray(
                    panel.footprint.boundary.intersection(
                        table.footprint.boundary
                    ).coords
                )
                np.testing.assert_allclose(panel.heights(edge), table.heights(edge))
            np.testing.assert_allclose(
                apron.heights(apron.lip), table.heights(apron.lip)
            )
            self.assertAlmostEqual(path.elevation, 12)
            self.assertLess(np.linalg.norm(path.gradient), 0.08)
            self.assertLess(path.footprint.intersection(box(20, 4.8, 25, 9)).area, 1e-6)
            self.assertGreaterEqual(
                path.footprint.intersection(LineString([(22, 2.75), (22, 5.5)])).length,
                1.799,
            )
            lip = receiver[1][0].lip
            np.testing.assert_allclose(receiver[1][0].heights(lip), table.heights(lip))
            self.assertAlmostEqual(outlet[0].ports[0].elevation, corner.elevation)
            self.assertTrue(all(p.material == "ground" for p in verges))
            self.assertGreater(apron.retaining_edge.distance(verges[-1].footprint), 1.0)

    def test_keep_the_previous_plan_when_the_connection_is_unsuitable(self):
        self.assertIsNone(street(rise=5))
        self.assertIsNone(street(private=True))
        self.assertIsNone(street(blocks=[box(20, 4.4, 25, 9)]))

    def test_match_the_bent_kerb_without_a_step_at_the_flat_corner(self):
        _, _, panels, _ = street(skew=0.05)
        _, table, _, _, corner, apron, *_ = panels
        self.assertGreater(np.ptp(table.heights(apron.lip)), 0.003)
        edge = np.asarray(LineString(apron.lip).segmentize(0.02).coords)
        np.testing.assert_allclose(apron.heights(edge), table.heights(edge))
        shared = apron.footprint.boundary.intersection(
            corner.footprint.boundary, grid_size=1e-6
        )
        self.assertAlmostEqual(shared.length, 1.8, places=5)
        opening = np.asarray(shared.coords)
        np.testing.assert_allclose(
            apron.heights(opening), corner.heights(opening), atol=1e-6
        )
