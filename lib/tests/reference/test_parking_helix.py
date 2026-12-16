import unittest

import numpy as np
import shapely
from outshine.architecture.transport.service_maneuver import ServiceManeuver
from outshine.architecture.transport.winding_drives import winding_drives

from lib.experiments.transport.parking_helix import (
    fit_helix,
    fit_winding_route,
)


class ParkingHelixTest(unittest.TestCase):
    def test_trace_a_directed_loop_and_reject_ambiguous_continuations(self):
        tags = {"class": "service", "oneway": 1}
        portal = shapely.LineString([(-4, -6), (4, -6)])
        turn = shapely.LineString(
            [
                (4, -6),
                (6, -3),
                (6, 3),
                (3, 6),
                (-3, 6),
                (-6, 3),
                (-6, -3),
                (-3, -5),
                (0, -5),
            ]
        )
        bridge = shapely.LineString([(0, -9), (0, -5)])
        roads = [
            (portal, tags | {"brunnel": "tunnel"}),
            (turn, tags),
            (bridge, tags | {"oneway": -1, "brunnel": "bridge"}),
        ]
        (drive,) = winding_drives(reversed(roads))
        route = drive.turn
        self.assertTrue(shapely.is_ccw(route))
        origin = shapely.Point(0, 0)
        building = origin.buffer(9).difference(origin.buffer(4))
        ramp = fit_winding_route(building, route, rise=3.2, grade=0.17, margin=0.25)
        self.assertIsNotNone(ramp)
        self.assertIsNone(
            fit_winding_route(
                origin.buffer(9), route, rise=3.2, grade=0.17, margin=0.25
            )
        )
        branch = shapely.LineString([(4, -6), (10, -6)])
        self.assertEqual(list(winding_drives([*roads, (branch, tags)])), [])

    def test_both_turns_keep_the_body_on_the_deck_and_clear_the_walls(self):
        origin = shapely.Point(37, -28)
        building = origin.buffer(9).difference(origin.buffer(4))
        crossing = shapely.Point(42, -24)
        for clockwise in (True, False):
            ramp = fit_helix(
                building,
                0,
                crossing,
                rise=3.2,
                grade=0.17,
                margin=0.25,
                clockwise=clockwise,
            )
            inner, outer = ramp.deck.transpose(1, 0, 2)
            deck = shapely.Polygon(outer[:, :2], [inner[:, :2]])
            self.assertTrue(building.buffer(-0.249).covers(deck))
            axle = ramp.rear_axle[:, :2]
            radial = axle - origin.coords[0]
            radius = np.linalg.norm(radial[0])
            tangent = radial[:, ::-1] * [-1, 1] / radius
            vehicle = ServiceManeuver(axle, -tangent if clockwise else tangent, radius)
            self.assertTrue(shapely.covers(deck, vehicle.envelope()).all())
            np.testing.assert_allclose(ramp.deck[-1] - ramp.deck[0], [[0, 0, 3.2]] * 2)
            dz = np.diff(inner[:, 2])
            self.assertEqual(dz[0], 0)
            self.assertEqual(dz[-1], 0)
            self.assertTrue(np.all(dz >= 0))
            np.testing.assert_allclose(dz, dz[::-1], atol=1e-12)
            triangles = np.concatenate(
                (
                    np.stack([inner[:-1], outer[:-1], inner[1:]], axis=1),
                    np.stack([outer[1:], inner[1:], outer[:-1]], axis=1),
                )
            )
            delta = triangles[:, 1:] - triangles[:, :1]
            slopes = np.linalg.solve(delta[:, :, :2], delta[:, :, 2:])
            self.assertAlmostEqual(
                np.linalg.norm(slopes, axis=1).max(), ramp.inner_grade
            )
            self.assertLessEqual(ramp.inner_grade, 0.17)

    def test_reject_tight_ring_or_excessive_rise(self):
        origin = shapely.Point(0, 0)
        for outside, rise in ((7, 3.2), (9, 7)):
            building = origin.buffer(outside).difference(origin.buffer(4))
            self.assertIsNone(
                fit_helix(
                    building,
                    0,
                    shapely.Point(6, 0),
                    rise=rise,
                    grade=0.17,
                    margin=0.25,
                    clockwise=False,
                )
            )
