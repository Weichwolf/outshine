import unittest

import shapely
from outshine.architecture.transport.ground_lane_markings import ground_lane_markings


class RampContactTest(unittest.TestCase):
    def setUp(self):
        self.ramp = shapely.LineString([(-6, -12), (-0.25, -0.5)])
        self.street = shapely.LineString([(-20, 0), (20, 0)])
        self.tags = {"class": "secondary", "lanes": 2}
        self.pavement = self.street.buffer(3.25).union(self.ramp.buffer(3.25))

    def fit(self, *, reverse=False, ramp=1, layer=0, extra=(), pavement=None):
        entry = self.ramp.reverse() if reverse else self.ramp
        tags = self.tags | {"ramp": ramp, "oneway": -1 if reverse else 1}
        routes = [(entry, tags), (self.street, self.tags | {"layer": layer}), *extra]
        if reverse:
            routes.reverse()
        traffic = []
        ground_lane_markings(
            routes,
            self.pavement if pavement is None else pavement,
            self.pavement,
            {},
            (),
            traffic=traffic,
        )
        return traffic[::-1] if reverse else traffic

    def test_join_preserves_tangent_and_direction_across_source_order(self):
        for reverse in (False, True):
            ramp, street = self.fit(reverse=reverse)
            self.assertEqual(ramp.axis.coords[-1], (0, 0))
            self.assertEqual(ramp.directions, (1,))
            self.assertEqual(len(ramp.axis.coords), 2)
            self.assertIn((0, 0), street.axis.coords)
            self.assertTrue(ramp.footprint.covers(shapely.Point(0, 0)))

    def test_do_not_infer_an_exit_through_a_gap_or_between_levels(self):
        cut = self.pavement.difference(shapely.box(-1, -0.3, 1, -0.2))
        for traffic in (self.fit(pavement=cut), self.fit(layer=1), self.fit(ramp="no")):
            self.assertEqual(traffic[0].axis, self.ramp)

    def test_leave_ambiguous_and_existing_junctions_alone(self):
        for line in (
            shapely.LineString([(-8, 1), (8, 1)]),
            shapely.LineString([(-5, -1), self.ramp.coords[-1]]),
        ):
            ramp, *_ = self.fit(extra=[(line, self.tags)])
            self.assertEqual(ramp.axis, self.ramp)
