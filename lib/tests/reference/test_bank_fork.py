"""Check the joint carriageway, stair and crossing plan on a sloping bank."""

import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bank_fork import continue_bank_forks
from outshine.architecture.transport.bank_walk import _exit, _fork
from shapely.geometry import LineString, box


def fit(
    *,
    reverse=False,
    private=False,
    obstacles=(),
    branch=True,
    rise=0.20,
    transverse=0,
    extent=18,
):
    def height(xy):
        return 15 + rise * xy[:, 1] + transverse * xy[:, 0]

    axis = np.array([1.0, 0.0])
    edge = np.array([[-5.0, -2.75], [-5.0, 2.75]])
    tie = _fork(
        edge,
        (axis, edge + 5 * axis),
        axis,
        15.3,
        np.array([0.0, 0.076]),
        "road",
        height,
    )
    start = np.array([[2.0, -5.1], [2.0, -3.3]])
    walk = _exit(start, start + 8 * axis, 13.7, "sidewalk", axis, height)
    existing = [(SimpleNamespace(footprint=box(-3, -6, -2, -5)), (tie, walk), None)]

    def line(a, b):
        return LineString([b, a] if reverse else [a, b])

    tags = {"class": "path", "subclass": "footway"}
    roads = box(-10, -2.75, extent, 2.75)
    if branch:
        roads = roads.union(box(1, 0, 6.5, 6))
    routes = [
        (line((-4, -4.2), (23, -4.2)), tags),
        (line((12, -4.2), (12, 8)), dict(tags, access="private" if private else "yes")),
    ]
    return continue_bank_forks(
        existing, routes, roads, box(-10, -8, extent, 6), obstacles, height
    )


class BankForkTests(unittest.TestCase):
    def test_both_directions_preserve_all_shared_edges(self):
        for reverse in (True, False):
            with self.subTest(reverse=reverse):
                start, flight = fit(reverse=reverse)
                (tie,) = start[1]
                stair, (foot, road, ramp, head, side, verge), _ = flight
                self.assertGreater(len(stair.heights), 2)
                for a, b in [
                    (tie, road),
                    (road, ramp),
                    (ramp, head),
                    (road, side),
                    (head, verge),
                    (road, verge),
                ]:
                    seam = a.footprint.boundary.intersection(
                        b.footprint.boundary, grid_size=1e-6
                    )
                    self.assertGreater(seam.length, 1.75)
                    xy = shapely.get_coordinates(seam.segmentize(0.05))
                    np.testing.assert_allclose(a.heights(xy), b.heights(xy), atol=1e-6)
                    self.assertLess(a.retaining_edge.intersection(seam).length, 1e-5)
                    self.assertLess(b.retaining_edge.intersection(seam).length, 1e-5)
                for port, landing in zip(stair.ports, (foot, head), strict=True):
                    np.testing.assert_allclose(
                        landing.heights(port.edge), port.elevation
                    )
                self.assertAlmostEqual(
                    head.elevation, head.heights(np.array([[17, -4]]))[0]
                )
                np.testing.assert_allclose(
                    side.heights(side.lip), side.terrain(side.lip)
                )

    def test_transverse_relief_reserves_grade_on_the_side_arm(self):
        _, flight = fit(transverse=0.012)
        side = flight[1][4]
        end = np.linspace(*side.lip, 51)
        reach = (end - side.start) @ side.normal
        rise = side.heights(end) - side.elevation
        self.assertTrue(np.all(rise > 0))
        self.assertLess(np.max(rise / reach), 0.14)

    def test_reject_incomplete_or_occupied_routes(self):
        for options in [
            {"private": True},
            {"obstacles": [box(5, -5, 6, -4)]},
            {"branch": False},
            {"rise": 0.6},
            {"transverse": 0.12},
            {"extent": 40},
        ]:
            with self.subTest(options=options):
                (original,) = fit(**options)
                self.assertEqual(len(original[1]), 2)
