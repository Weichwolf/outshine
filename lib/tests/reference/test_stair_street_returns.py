import itertools
import unittest
from types import SimpleNamespace

import numpy as np
from outshine.architecture.transport.bank_crossing import _road_panels
from outshine.architecture.transport.bank_walk import _corridor
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.terrain.lattice import lattice
from outshine.world.mesh import assemble
from outshine.world.view import support_height
from shapely.geometry import LineString, box

from lib.tests.fixtures.infrastructure.stair_review import stair_profile


def hillside_scene(
    sign=1,
    reverse=False,
    *,
    crossing=False,
    crossfall=0,
    junction=False,
    bank=None,
    fork=None,
    summit=None,
    occupied=False,
    loop=None,
    cut=0,
    **tags,
):
    def hill(xy):
        x, y = xy.T
        street = (
            3.64 + sign * 0.30 * (x - 13) + crossfall * np.maximum(x - 14, 0) * (y - 19)
        )
        if fork is not None:
            street -= 0.075 * np.maximum(x - 22.15, 0)
        if summit is not None:
            street -= 0.1 * np.clip(y - 73.94, 0, 10)
            street += 0.1 * np.clip(26 - x, 0, 4) * np.clip(y - 74, 0, 1)
            street -= 0.10 * np.maximum(0, x - 37.7) + 0.125 * np.maximum(0, x - 50.7)
        if loop is not None:
            street += 0.26 * np.clip((y - 83) / 2, 0, 1) * np.clip((26.9 - x) / 2, 0, 1)
            street -= 0.11 * np.maximum(0, x - 25) * np.clip((y - 90) / 6, 0, 1)
        street += cut * np.clip(x - 24, 0, 1) * np.clip(45 - y, 0, 1)
        return np.where(y < 4, np.minimum(x, 13) * 0.28, street)

    def route(points, kind="path", **props):
        props["class"] = kind
        return "transportation", LineString(points[::-1] if reverse else points), props

    features = [
        route([(-6, 0), (0, 0)], subclass="steps"),
        route([(0, 0), (13, 0), (21, 0)], subclass="footway"),
        route([(13, 0), (13, 16), (11, 17.4)], subclass="footway"),
        route([(19.4, 10), (19.4, 25)], "minor", **tags),
    ]
    if junction:
        features[2:] = [
            route([(13, 0), (13, 40), (11, 41.4)], subclass="footway"),
            route([(19.4, 10), (19.4, 47)], "minor"),
            route([(19.4, 47), (19.4, 79)], "minor"),
            route([(19.4, 47), (-10, 47)], "minor"),
        ]
        if bank is not None:
            features.append(route([(25, 45.5), (25, 58.4)], subclass="footway", **bank))
        if fork is not None:
            features.extend(
                [
                    route([(25, 45.5), (25, 68.4), (26.43, 72.78)], subclass="footway"),
                    route(
                        [
                            (26.43, 72.78),
                            (27.7, 73.94),
                            (65, 73.94) if summit is not None else (35, 75),
                        ],
                        subclass="footway",
                    ),
                    route([(25.12, 70.82), (15, 70.42)], subclass="footway", **fork),
                ]
            )
        if summit is not None:
            features.extend(
                [
                    route([(19.4, 78.94), (75, 78.94)], "service", **summit),
                    route([(29.7, 73.94), (29.7, 82.54)], subclass="footway"),
                    route(
                        [(26.9, 83.04), (28.1, 82.54), (70, 82.54)], subclass="footway"
                    ),
                    route([(26.9, 83.04), (26.9, 100)], subclass="footway"),
                ]
            )
        if loop is not None:
            features[-2:] = [
                route(
                    [(26.9, 83.04), (28.1, 82.54), (70, 82.54), (70, 101), (29, 101)],
                    subclass="footway",
                ),
                route([(26.9, 83.04), (26.9, 99), (29, 101)], subclass="footway"),
                route([(23, 83), (23, 102)], "service"),
                route([(26.9, 85.7), (20, 85.7)], subclass="footway"),
                route([(26.9, 97.7), (20, 97.7)], subclass="footway", **loop),
            ]
        if occupied:
            features.append(
                route([(34, 70), (34, 76)], subclass="footway", access="private")
            )
        if reverse:
            features.reverse()
    if crossing:
        features.append(route([(14.8, 17), (14.8, 24)], subclass="footway"))
    source = SimpleNamespace(
        lon=0.0,
        lat=0.0,
        metres=np.full(2, 111000.0),
        datum=0.0,
        height=hill,
        features=features,
    )
    if junction:
        axis = (
            np.arange(-120, 121, 1.5) if summit is not None else np.arange(-96, 97, 1.5)
        )
        grid = lattice(axis, axis, hill)
        source.road_terrain = SimpleNamespace(grid=lambda _: grid)
        return assemble(
            source, 108 if summit is not None else 85, water_plan=(), viaducts=()
        )
    return assemble(source, 30, water_plan=(), viaducts=())


class StreetReturnTests(unittest.TestCase):
    def test_raise_walk_across_a_graded_street(self):
        for reverse in (True, False):
            scene = hillside_scene(reverse=reverse, junction=True, bank={})
            (axis,) = scene.architecture.stair_bank_access
            report = stair_profile(scene, axis, ("sidewalk", "paving"))
            self.assertEqual(report["status"], "treads and risers verified")
            self.assertFalse(report["obstructions"])
            self.assertEqual(report["port_offsets_m"], [0, 0])
            for y in np.linspace(42.5, 43.3, 9):
                z = [support_height(scene["road"], (22.1499, y)).max()]
                z.extend(
                    support_height(scene["sidewalk"], (x, y)).max()
                    for x in np.linspace(22.1501, 25, 32)
                )
                self.assertAlmostEqual(z[0], z[1], places=3)
                self.assertGreater(z[-1], z[0])
                self.assertTrue((np.diff(z) >= -1e-5).all())

    def test_grade_through_a_bend_with_a_short_side_arm(self):
        for reverse in (False, True):
            scene = hillside_scene(junction=True, fork={}, reverse=reverse)
            branch, main = scene.architecture.stair_bank_access
            for flight in (branch, main):
                report = stair_profile(scene, flight, ("sidewalk", "paving"))
                self.assertEqual(report["status"], "treads and risers verified")
                self.assertEqual(report["port_offsets_m"], [0, 0])
                self.assertFalse(report["obstructions"])

            # The side arm's centreline stops before the main centreline.
            # Measure across the actual through path past the new stair.
            path = np.array([[25, 48.8], [25, 68.4], [26.43, 72.78]])
            pavement = scene["sidewalk"]
            for a, b in itertools.pairwise(path):
                length = np.linalg.norm(b - a)
                offset = (b - a)[::-1] * [1, -1] * 0.4 / length
                heights = np.array(
                    [
                        [
                            support_height(pavement, p + shift).max()
                            for shift in (-offset, offset)
                        ]
                        for p in np.linspace(a, b, 61)
                    ]
                )
                self.assertLess(np.max(np.ptp(heights, axis=1)), 1e-5)
                self.assertLessEqual(
                    np.max(abs(np.diff(heights, axis=0))) * 60 / length, 0.08001
                )
            # Do not concentrate the existing uphill grade on one side
            # of the exit when the turn becomes level.
            exit_run = np.array([27.7, 73.94]) - path[-1]
            length = np.linalg.norm(exit_run)
            across = exit_run[::-1] * [1, -1] / length
            native_grade = 0.225 * exit_run[0] / length
            for offset in (-0.4, 0, 0.4):
                exit_z = [
                    support_height(
                        pavement, path[-1] + offset * across + t * exit_run
                    ).max()
                    for t in np.linspace(0, 1, 81)
                ]
                self.assertLessEqual(
                    np.max(abs(np.diff(exit_z))) * 80 / length, native_grade
                )
            for y in np.linspace(70.3, 71.1, 17):
                self.assertAlmostEqual(
                    support_height(pavement, (22.1501, y)).max(),
                    support_height(scene["road"], (22.1499, y)).max(),
                    places=3,
                )

    def test_road_transition_checks_the_whole_receiving_section(self):
        def crowned(points):
            x, y = points.T
            return 0.12 * (1 - abs(y) / 2) * np.clip(5 - abs(x), 0, 1)

        # Both kerbs already agree at every station. The crown only
        # flattens four metres beyond each edge of the crossing.
        for length, reach in [(10, 4), (4.5, 3.5)]:
            _, left, right = _road_panels(
                4,
                np.zeros(2),
                np.array([0, 1]),
                2,
                0,
                np.zeros(2),
                box(-length, -2, length, 2),
                crowned,
                0.17,
            )
            for panel in (left, right):
                self.assertAlmostEqual(panel.reach, reach, delta=5e-6)

    def test_prefer_a_straight_section_within_the_grade_limit(self):
        # The nearer cut needs some of the grade reserve. The gentler
        # cut has a crown that would concentrate grade on the final faces.
        def profile(points):
            x, y = points.T
            return 0.33 + np.clip(abs(x) - 3, 0, 1) * (2 - abs(y)) * 0.02

        _, left, right = _road_panels(
            4,
            np.zeros(2),
            np.array([0, 1]),
            2,
            0,
            np.zeros(2),
            box(-6, -2, 6, 2),
            profile,
            0.17,
        )
        self.assertEqual((left.reach, right.reach), (2, 2))

    def test_joint_crossing_between_two_raised_walks(self):
        for reverse in (False, True):
            scene = hillside_scene(junction=True, fork={}, summit={}, reverse=reverse)
            flights = scene.architecture.stair_bank_access
            self.assertEqual(len(flights), 5)
            for line in flights:
                report = stair_profile(scene, line, ("sidewalk", "paving"))
                self.assertEqual(report["status"], "treads and risers verified")
                self.assertEqual(report["port_offsets_m"], [0, 0])
                self.assertFalse(report["obstructions"])
            # Include both kerbs in the same sweep on the classified mesh.
            y = np.linspace(73.94, 82.54, 431)
            x, y = np.meshgrid(np.linspace(29.3, 30.1, 9), y)
            points = np.c_[x.ravel(), y.ravel()]
            z = np.fmax(
                *[
                    indexed_surface_elevations(scene.ground_pavement(m))(points)
                    for m in ("road", "sidewalk")
                ]
            ).reshape(x.shape)
            self.assertTrue(np.isfinite(z).all())
            self.assertLess(np.max(np.ptp(z, axis=1)), 1e-5)
            self.assertLessEqual(np.max(abs(np.diff(z, axis=0))) / 0.02, 0.08001)

            road = indexed_surface_elevations(scene.ground_pavement("road"))
            # Keep the full downhill reach to the junction. Shortening
            # it would leave the steepest part of the native road intact.
            for start, end in [(22.151, 28.799), (30.601, 53.549)]:
                x, y = np.meshgrid(
                    np.linspace(start, end, 601), np.linspace(77.241, 80.639, 35)
                )
                z = road(np.c_[x.ravel(), y.ravel()]).reshape(x.shape)
                self.assertTrue(np.isfinite(z).all())
                grade = np.max(abs(np.diff(z, axis=1))) * 600 / (end - start)
                self.assertLessEqual(grade, 0.17)
            centres = np.linspace(28.81, 30.59, 60)
            for across in np.linspace(77.25, 80.63, 15):
                strip = road(np.c_[centres, np.full_like(centres, across)])
                self.assertLess(np.ptp(strip), 1e-5)

    def test_keep_the_passage_open_at_a_clipped_corner(self):
        a = np.array([[0.0, -0.9], [0.0, 0.9]])
        b = a + [14, 0]
        along, across = np.eye(2)
        corner = box(6, -3, 8, -0.52)
        walk = _corridor(a, b, along, across, 1.8, [corner])
        self.assertEqual(walk.intersection(corner).area, 0)
        self.assertTrue(walk.covers(box(0, -0.4, 14, 0.4)))
        for x in np.linspace(0, 14, 57):
            section = walk.intersection(LineString([(x, -2), (x, 2)]))
            self.assertGreaterEqual(section.length, 1.8 - 1e-6)
        self.assertIsNone(_corridor(a, b, along, across, 1.8, [box(6, -3, 8, -0.32)]))

    def test_grade_walk_between_two_side_crossings(self):
        for reverse in (False, True):
            scene = hillside_scene(
                junction=True, fork={}, summit={}, loop={}, reverse=reverse
            )
            flights = scene.architecture.stair_bank_access
            self.assertEqual(len(flights), 6)
            for line in flights:
                report = stair_profile(scene, line, ("sidewalk", "paving"))
                self.assertEqual(report["status"], "treads and risers verified")
                self.assertEqual(report["port_offsets_m"], [0, 0])
                self.assertFalse(report["obstructions"])
            walk = indexed_surface_elevations(scene.ground_pavement("sidewalk"))
            road = indexed_surface_elevations(scene.ground_pavement("road"))
            x, y = np.meshgrid(np.linspace(26.1, 27.7, 17), np.linspace(84, 99, 751))
            z = walk(np.c_[x.ravel(), y.ravel()]).reshape(x.shape)
            self.assertTrue(np.isfinite(z).all())
            self.assertLess(np.max(np.ptp(z, axis=1)), 1e-5)
            self.assertLessEqual(np.max(abs(np.diff(z, axis=0))) / 0.02, 0.08001)
            for centre in (85.7, 97.7):
                x, y = np.meshgrid(
                    np.linspace(24.701, 25.999, 131),
                    np.linspace(centre - 0.8, centre + 0.8, 17),
                )
                z = walk(np.c_[x.ravel(), y.ravel()]).reshape(x.shape)
                self.assertTrue(np.isfinite(z).all())
                self.assertLessEqual(
                    np.max(abs(np.diff(z, axis=1))) * 130 / 1.298, 0.08001
                )
                lip = road(np.c_[np.full(17, 24.699), y[:, 0]])
                self.assertLess(np.max(abs(lip - z[:, 0])), 0.001)

    def test_leave_private_side_branch_untouched(self):
        scene = hillside_scene(
            junction=True, fork={}, summit={}, loop={"access": "private"}
        )
        self.assertEqual(len(scene.architecture.stair_bank_access), 5)

    def test_protect_a_competing_footway_on_the_climb(self):
        scene = hillside_scene(junction=True, fork={}, summit={}, occupied=True)
        self.assertEqual(len(scene.architecture.stair_bank_access), 2)

    def test_leave_a_private_crossing_unchanged(self):
        scene = hillside_scene(junction=True, fork={}, summit={"access": "private"})
        self.assertEqual(len(scene.architecture.stair_bank_access), 2)

    def test_keep_restricted_side_arm_and_original_bank_stair(self):
        scene = hillside_scene(junction=True, fork={"access": "private"})
        (main,) = scene.architecture.stair_bank_access
        self.assertAlmostEqual(main.coords[0][0], 25)

    def test_leave_a_deep_bank_intact(self):
        scene = hillside_scene(junction=True, bank={}, cut=5)
        self.assertTrue(scene.architecture.stair_street_returns)
        self.assertFalse(scene.architecture.stair_bank_access)

    def test_preserve_restricted_walks_across_street(self):
        for bank in ({"access": "private"}, {"wheelchair": "yes"}):
            scene = hillside_scene(junction=True, bank=bank)
            self.assertTrue(scene.architecture.stair_street_returns)
            self.assertFalse(scene.architecture.stair_bank_access)

    def test_turn_back_to_street_in_either_direction(self):
        for sign, reverse in [(1, False), (-1, True)]:
            with self.subTest(sign=sign):
                scene = hillside_scene(sign, reverse)
                (flight,) = scene.architecture.stair_street_returns
                self.assertEqual(len(scene.architecture.stair_extensions), 1)
                report = stair_profile(scene, flight, ("sidewalk", "paving"))
                self.assertNotIn("extended_axis", report)
                self.assertEqual(report["status"], "treads and risers verified")
                self.assertFalse(report["obstructions"])
                self.assertEqual(report["port_offsets_m"], [0, 0])
                self.assertEqual(len(report["flights"]), 1)
                a, b = np.array(flight.coords)
                z = lambda point, mesh=scene["sidewalk"]: support_height(
                    mesh, point
                ).max()
                self.assertGreater(sign * (z(b) - z(a)), 1)
                # Measure the actual joint even at the two outer tread edges.
                for dy in np.linspace(-0.59, 0.59, 25):
                    contact = b + [1.5, dy]
                    road = support_height(scene["road"], contact + [0.0001, 0]).max()
                    self.assertAlmostEqual(z(contact - [0.0001, 0]), road, places=3)

    def test_keep_verge_if_no_safe_public_contact(self):
        for options in [
            {"foot": "no"},
            {"access": "private"},
            {"crossing": True},
            {"crossfall": 0.06},
        ]:
            with self.subTest(options=options):
                scene = hillside_scene(**options)
                self.assertFalse(scene.architecture.stair_street_returns)
                self.assertEqual(len(scene.architecture.stair_extensions), 1)
                self.assertTrue(len(support_height(scene["sidewalk"], (11.1, 17.3))))

    def test_fit_both_street_directions_without_moving_the_landing(self):
        baseline = None
        for reverse, sign in ((False, 1), (True, 1), (False, -1)):
            with self.subTest(reverse=reverse, sign=sign):
                scene = hillside_scene(sign, reverse, junction=True)
                (flight,) = scene.architecture.stair_street_returns
                report = stair_profile(scene, flight, ("sidewalk", "paving"))
                self.assertEqual(report["status"], "treads and risers verified")
                self.assertFalse(report["obstructions"])
                self.assertEqual(report["port_offsets_m"], [0, 0])
                street = indexed_surface_elevations(scene.ground_pavement("road"))
                # A through street split at a T junction must work on both
                # sides of the source split and across the full approach.
                x, y = np.meshgrid(
                    np.linspace(16.66, 22.14, 56), np.linspace(32, 53.8, 219)
                )
                z = street(np.c_[x.ravel(), y.ravel()]).reshape(x.shape)
                self.assertTrue(np.isfinite(z).all())
                self.assertLessEqual(
                    np.max(abs(np.diff(z, axis=1) / np.diff(x, axis=1))), 0.08001
                )
                self.assertLessEqual(np.max(abs(np.diff(z, axis=0))) / 0.1, 0.16001)
                shared = z[(y[:, 0] > 44.25) & (y[:, 0] < 49.75), :28]
                self.assertLessEqual(
                    np.max(abs(np.diff(shared, axis=0))) / 0.1, 0.08001
                )
                contact = np.array(flight.coords[-1]) + [1.5, 0]
                self.assertAlmostEqual(
                    street(contact[None])[0],
                    3.64 + sign * 0.30 * (16.65 - 13),
                    places=5,
                )
                if baseline is None:
                    baseline = z
                elif reverse:
                    np.testing.assert_allclose(z, baseline, atol=2e-6, rtol=0)
