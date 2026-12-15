import unittest
from types import SimpleNamespace

import numpy as np
from outshine.world.mesh import assemble
from outshine.world.view import support_height
from shapely.geometry import LineString

from lib.tests.fixtures.infrastructure.stair_review import stair_profile


def hillside_scene(sign=1, reverse=False, *, crossing=False, crossfall=0, **tags):
    def hill(xy):
        x, y = xy.T
        street = (
            3.64 + sign * 0.30 * (x - 13) + crossfall * np.maximum(x - 14, 0) * (y - 19)
        )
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
    return assemble(source, 30, water_plan=(), viaducts=())


class StreetReturnTests(unittest.TestCase):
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
