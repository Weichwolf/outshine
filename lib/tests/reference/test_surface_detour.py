import unittest

import numpy as np
import shapely
from outshine.architecture.transport.road_deck_connection import ground_port_conflicts
from outshine.architecture.transport.surface_route_detour import plan_surface_detour
from outshine.terrain.ground_surface import route_area

HORIZONTAL = {
    "model": "circle",
    "radius_m": 4.0,
    "error_m": 0.005,
    "end_guard_m": 0.45,
    "maximum_shift_m": 4.0,
}


class SurfaceDetourTest(unittest.TestCase):
    def test_prescribed_ports_around_a_fixed_two_level_corridor(self):
        ports = [(0, -10), (0, 10)]
        barrier = shapely.box(-25, -2, 6, 2)

        def plan(domain, vertex_limit=128):
            return plan_surface_detour(
                ports,
                domain,
                barrier,
                width=3.4,
                horizontal=HORIZONTAL,
                vertex_limit=vertex_limit,
            )

        self.assertEqual(plan(shapely.box(-22, -22, 5, 22)), (None, "separated_ports"))
        wider = shapely.box(-22, -22, 22, 22)
        self.assertEqual(plan(wider, vertex_limit=4), (None, "no_bounded_guide"))
        detour, reason = plan(wider)
        self.assertEqual(reason, "rounded")
        self.assertEqual((detour.coords[0], detour.coords[-1]), tuple(ports))
        self.assertGreater(detour.length, 20)
        self.assertTrue(detour.is_simple)
        self.assertFalse(route_area(detour, 3.4).intersects(barrier))

    def test_direct_route_is_used_when_the_swept_footprint_is_clear(self):
        route, reason = plan_surface_detour(
            [(-5, 0), (5, 0)],
            shapely.box(-10, -10, 10, 10),
            shapely.box(-5, 4, 5, 5),
            width=3.4,
            vertex_limit=2,
            horizontal=HORIZONTAL,
        )
        self.assertEqual(reason, "straight")
        self.assertEqual(list(route.coords), [(-5, 0), (5, 0)])

    def test_incompatible_fixed_profile_is_detected_at_a_clear_route_end(self):
        port = shapely.LineString([(0, 0), (0, 1.7), (0, 3.4)])
        self.assertTrue(ground_port_conflicts(port, lambda xy: 0.9 * xy[:, 1], 0.17))
        self.assertFalse(ground_port_conflicts(port, lambda xy: 0.14 * xy[:, 1], 0.17))
        self.assertFalse(
            ground_port_conflicts(port, lambda _: np.array([1.0, np.nan, 2.0]), 0.17)
        )
