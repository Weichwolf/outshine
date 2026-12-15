"""Exercise a second crossing beside a sloping T junction."""

import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bank_side_crossing import complete_side_crossing
from outshine.architecture.transport.bank_walk import _exit, _fork
from shapely.geometry import LineString, box


def fit(
    *, reverse=False, level=12.60, private=False, blocked=False, extra=False, reach=8
):
    def height(xy):
        return 12.65 + xy[:, 0] * 0.16

    axis = np.array([1.0, 0.0])
    end = np.array([[-0.65, -2.75], [0.65, 2.75]])
    start = end - 5 * axis
    normal = np.array([5.5, -1.3])
    normal /= np.linalg.norm(normal)
    arm = _fork(start, (axis, end), normal, 12.0, np.zeros(2), "road", height)
    edge = np.array([[-1.25, -4.3], [-1.25, -6.1]])
    walk = _exit(edge, edge + 0.6 * axis, level, "sidewalk", axis, height)
    flight = (SimpleNamespace(footprint=box(-9, -10, -8, -8)), (arm,), None)
    stair = (SimpleNamespace(footprint=box(-4, -6, -2, -4.4)), (walk,), None)

    def line(*pts):
        return LineString(pts[::-1] if reverse else pts)

    tags = {"class": "path", "subclass": "footway"}
    paths = [
        (line((-4, -5.2), (26, -5.2)), tags, 1.8),
        (
            line((0.9, -5.2), (2, 8)),
            dict(tags, access="private" if private else "yes"),
            1.8,
        ),
    ]
    if extra:
        paths.append((line((4, -5.2), (4, -9)), tags, 1.8))
    accesses = (stair, flight)
    result = complete_side_crossing(
        accesses,
        flight,
        paths,
        box(-8, -2.75, reach, 2.75),
        box(-10, -11, reach, 5),
        [box(4, -6, 6, -5)] if blocked else [],
        height,
    )
    return accesses, result


class SideCrossingTests(unittest.TestCase):
    def test_landing_plane_reaches_both_kerbs_before_grade_resumes(self):
        for reverse in (True, False):
            with self.subTest(reverse=reverse):
                original, result = fit(reverse=reverse)
                self.assertIsNot(original, result)
                arm = result[1][1][0]
                works = result[0][1]
                self.assertEqual(len(works), 6)
                road, up, walk, tail, verge, shoulder = works
                lip = np.linspace(*arm.lip, 41)
                np.testing.assert_allclose(arm.heights(lip), road.heights(lip))
                np.testing.assert_allclose(
                    walk.heights(np.array([[-1.25, -5.2], [1.5, 3]])), 12.6
                )
                self.assertGreater(up.gradient[0], 0)
                self.assertLessEqual(up.gradient[0], 0.08)
                np.testing.assert_allclose(up.gradient, tail.gradient)
                for a, b in [
                    (road, walk),
                    (road, verge),
                    (walk, verge),
                    (walk, tail),
                    (road, up),
                    (up, shoulder),
                    (tail, shoulder),
                ]:
                    seam = a.footprint.boundary.intersection(
                        b.footprint.boundary, grid_size=1e-6
                    )
                    self.assertGreater(seam.length, 1.0)
                    xy = shapely.get_coordinates(seam.segmentize(0.05))
                    np.testing.assert_allclose(a.heights(xy), b.heights(xy), atol=1e-6)
                    self.assertLess(a.rim.intersection(seam).length, 1e-5)
                    self.assertLess(b.rim.intersection(seam).length, 1e-5)

    def test_incomplete_or_unsafe_fits_retain_both_original_panels(self):
        for options in [
            {"level": 14},
            {"blocked": True},
            {"private": True},
            {"extra": True},
            {"reach": 22},
        ]:
            with self.subTest(options=options):
                original, result = fit(**options)
                self.assertIs(original, result)
