import unittest

import numpy as np
import shapely
from outshine.architecture.transport.bank_crossing import StreetTransition
from outshine.architecture.transport.bank_junction import (
    _arm,
    fit_junction,
    terminal_descent,
)
from outshine.architecture.transport.bank_walk import _exit, _fork, _section, _strip
from shapely.geometry import LineString, box


def hillside(reverse=False, *, private=False, slope=-0.04, rise=0.75):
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
        10 + rise,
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

    def test_skew_arm_matches_the_table_and_a_square_receiving_section(self):
        table = hillside()[4][0]
        for skew in (-0.03, 0.03):
            first = np.array([[-9.0, -2.75], [-9.0, 2.75]])
            first[:, 0] += skew * first[:, 1]
            pavement = box(-25, -2.75, 0, 2.75)

            def surface(xy):
                return 10.5 + 0.04 * (xy[:, 0] + 9) - 0.08 * xy[:, 1]

            arm = _arm(first, np.array([-25, 0]), 5.5, table, pavement, surface)
            self.assertAlmostEqual(np.ptp(arm.lip[:, 0]), 0)
            for edge, height in ((first, table.heights), (arm.lip, surface)):
                xy = np.linspace(*edge, 51)
                np.testing.assert_allclose(arm.heights(xy), height(xy), atol=1e-9)

    def test_turn_includes_crossfall_and_preserves_both_crossings(self):
        for slope in (-0.05, 0.05):
            branch, flights, _, _, works, _ = hillside(slope=slope, rise=0.83)
            table, side, _, _, *walk = works
            self.assertGreater(np.hypot(0.83 / 5, slope), 0.17)
            self.assertEqual(len(list(table.breaks)), 3)
            for apron in (branch[1][0], flights[0][1][0]):
                xy = np.linspace(*apron.lip, 33)
                np.testing.assert_allclose(table.heights(xy), 10 + slope * xy[:, 0])
            np.testing.assert_allclose(side.heights(side.lip), table.heights(side.lip))
            for corner in side.lip:
                xy = np.array(
                    [
                        corner,
                        corner - [0, 0.001],
                        corner - np.sign(corner[0]) * np.array([0.001, 0]),
                    ]
                )
                z = side.heights(xy)
                self.assertLessEqual(np.linalg.norm(z[1:] - z[0]) / 0.001, 0.17)
            for panel in walk:
                seam = panel.footprint.intersection(table.footprint)
                xy = shapely.get_coordinates(seam.segmentize(0.1))
                np.testing.assert_allclose(panel.heights(xy), table.heights(xy))
                change = np.diff([0, panel.lift, 0]) / np.diff(panel.stations)
                self.assertLessEqual(max(abs(slope + change)), 0.08)

    def test_reject_a_private_walk_or_an_infeasible_grade(self):
        self.assertIsNone(hillside(private=True))
        self.assertIsNone(hillside(slope=-0.16))

    def test_level_bend_and_rest_before_the_free_end_in_either_direction(self):
        access = hillside()[3][0]
        level = access[1][-1].elevation
        walk = LineString([(0, 5), (-17, 5), (-18, 6), (-18, 19)])

        def height(points):
            return level - (points[:, 1] - 6) * 0.35

        for line in (walk, walk.reverse()):
            retained, added = terminal_descent(
                access, line, 1.8, height, [], shapely.Polygon()
            )
            self.assertEqual(len(retained[1]), 2)
            flight, (corner, bottom), axis = added
            self.assertAlmostEqual(axis.length, 10)
            self.assertAlmostEqual(bottom.footprint.area, 1.8 * 1.5)
            self.assertTrue(corner.footprint.covers(shapely.Point(-17, 5)))
            self.assertAlmostEqual(corner.elevation, retained[1][-1].elevation)
            for panel, port in zip((corner, bottom), flight.ports, strict=True):
                np.testing.assert_allclose(panel.heights(port.edge), port.elevation)
            changes = np.flatnonzero(np.diff(flight.heights)) + 1
            self.assertGreater(len(changes), 16)
            self.assertLessEqual(np.max(abs(np.diff(flight.heights))), 0.2)
            depth = np.linalg.norm(np.diff(flight.sections[changes], axis=0), axis=2)
            self.assertGreaterEqual(depth.min(axis=1).max(), 1.5)

    def test_keep_the_apron_for_flat_or_short_terminal_legs(self):
        access = hillside()[3][0]
        for end, level in [(18, access[1][-1].elevation), (7, 4.0)]:
            walk = LineString([(0, 5), (-17, 5), (-17, end)])
            self.assertIsNone(
                terminal_descent(
                    access,
                    walk,
                    1.8,
                    lambda p, z=level: np.full(len(p), z),
                    [],
                    shapely.Polygon(),
                )
            )

    def test_do_not_seal_a_connected_end_with_a_level_landing(self):
        access = hillside()[3][0]
        walk = LineString([(0, 5), (-17, 5), (-18, 6), (-18, 19)])
        extension = LineString([(-18, 19), (-18, 24)])

        def height(points):
            return access[1][-1].elevation - (points[:, 1] - 6) * 0.35

        for paths, pavement in [
            ([(extension, {}, 1.8)], shapely.Polygon()),
            ([], box(-20, 19, -16, 24)),
        ]:
            self.assertIsNone(
                terminal_descent(access, walk, 1.8, height, paths, pavement)
            )
