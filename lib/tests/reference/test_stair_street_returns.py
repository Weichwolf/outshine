import unittest
from types import SimpleNamespace

import numpy as np
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.terrain.lattice import lattice
from outshine.world.mesh import assemble
from outshine.world.view import support_height
from shapely.geometry import LineString

from lib.tests.fixtures.infrastructure.stair_review import stair_profile


def hillside_scene(
    sign=1,
    reverse=False,
    *,
    crossing=False,
    crossfall=0,
    junction=False,
    bank=None,
    cut=0,
    **tags,
):
    def hill(xy):
        x, y = xy.T
        street = (
            3.64 + sign * 0.30 * (x - 13) + crossfall * np.maximum(x - 14, 0) * (y - 19)
        )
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
        axis = np.arange(-96, 97, 1.5)
        grid = lattice(axis, axis, hill)
        source.road_terrain = SimpleNamespace(grid=lambda _: grid)
        return assemble(source, 85, water_plan=(), viaducts=())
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
