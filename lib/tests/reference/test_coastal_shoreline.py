from types import SimpleNamespace
from unittest import TestCase

import numpy as np
import shapely
from outshine.water.coastal_shoreline import ShorelineChange, refine_coastal_shorelines
from outshine.water.water_surface import WaterBody
from outshine.world.sand_deposits import sand_at_observed_shore


class CoastalShorelineTest(TestCase):
    def setUp(self):
        ocean = shapely.box(-100, -100, 100, 100)
        island = [(25, 0), (50, 0), (50, 40), (0, 40), (0, 0), (25, 0)]
        untouched = shapely.box(-40, 20, -30, 30)
        footprint = shapely.Polygon(ocean.exterior, [island, untouched.exterior])
        self.body = WaterBody(footprint, -0.25, water_class="ocean", source_id="coast")
        self.trace = {
            "source_id": "coast",
            "max_offset_m": 6,
            "coordinates_lon_lat": [[8, 0], [16, -2], [24, -4], [33, -2], [42, 0]],
        }

    def source(self, features=()):
        return SimpleNamespace(
            features=features, metric=lambda x, y: np.column_stack((x, y))
        )

    def test_refines_only_the_target_island_arc_across_the_ring_origin(self):
        bodies, changes = refine_coastal_shorelines(
            self.source(), (self.body,), (self.trace,)
        )
        (body,), (change,) = bodies, changes
        self.assertEqual(body.level, self.body.level)
        self.assertEqual(body.source_id, self.body.source_id)
        self.assertTrue(body.footprint.is_valid)
        self.assertTrue(body.footprint.exterior.equals(self.body.footprint.exterior))
        self.assertTrue(
            body.footprint.interiors[1].equals(self.body.footprint.interiors[1])
        )
        self.assertTrue(change.dry.contains(shapely.Point(24, -2)))
        self.assertAlmostEqual(
            body.footprint.boundary.distance(shapely.Point(24, -4)), 0
        )
        self.assertLess(change.wet.area, 1e-9)

    def test_rejects_trace_outside_offset_or_touching_a_protected_route(self):
        footpath = shapely.LineString([(20, -2), (27, -2)])
        source = self.source(
            (("transportation", footpath, {"class": "path", "subclass": "footway"}),)
        )
        for context, trace in (
            (source, self.trace),
            (self.source(), self.trace | {"max_offset_m": 2}),
        ):
            bodies, changes = refine_coastal_shorelines(context, (self.body,), (trace,))
            self.assertEqual(changes, ())
            self.assertIs(bodies[0], self.body)

    def test_sand_follows_the_new_contact_across_a_precision_gap(self):
        original = shapely.box(0, 0, 10, 10)
        dry = shapely.union_all(
            (shapely.box(-2, 0, -0.00002, 10), shapely.box(-20, 4, -18, 6))
        )
        wet = shapely.box(8, 0, 10, 3)
        sand = sand_at_observed_shore(original, (ShorelineChange(dry, wet),))
        self.assertTrue(sand.covers(shapely.box(-1, 4, 1, 6)))
        self.assertFalse(sand.intersects(shapely.Point(-19, 5)))
        self.assertFalse(sand.intersects(shapely.Point(9, 1)))

    def test_observed_retreat_can_expose_an_unpaved_path(self):
        trace = self.trace | {"expose_unpaved_paths": True, "join_m": 14}
        beach_path = shapely.LineString([(20, -2), (27, -2)])
        land_path = shapely.LineString([(20, 2), (27, 2)])
        tags = {"class": "path", "subclass": "footway", "surface": "unpaved"}
        source = self.source((("transportation", beach_path, tags),))
        (body,), (change,) = refine_coastal_shorelines(source, (self.body,), (trace,))
        self.assertTrue(change.dry.covers(beach_path))
        self.assertLess(body.footprint.boundary.distance(shapely.Point(24, -4)), 0.01)
        self.assertAlmostEqual(body.footprint.boundary.distance(shapely.Point(8, 0)), 0)

        flooded = trace | {"coordinates_lon_lat": [(x, -y) for x, y in trace["coordinates_lon_lat"]]}
        source = self.source((("transportation", land_path, tags),))
        _, changes = refine_coastal_shorelines(source, (self.body,), (flooded,))
        self.assertEqual(changes, ())

        source = self.source((("transportation", beach_path, tags | {"surface": "asphalt"}),))
        _, changes = refine_coastal_shorelines(source, (self.body,), (trace,))
        self.assertEqual(changes, ())
