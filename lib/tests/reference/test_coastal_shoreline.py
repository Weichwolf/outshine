from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.geodesy import LocalMetricFrame, metres_at
from outshine.terrain.coastal_schist import (
    BED_SPACING_M,
    SCHIST_PROFILE,
    CoastalSchist,
    _bed_boundary,
    coastal_schist,
)
from outshine.terrain.exposure import PolygonExposure
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.water.coastal_shoreline import (
    INFERRED_OFFSET_M,
    ShorelineChange,
    refine_coastal_shorelines,
    refine_natural_shorelines,
)
from outshine.water.tidal_exposure import exposed_ground, refine_tidal_exposure
from outshine.water.water_surface import WaterBody
from outshine.world.sand_deposits import (
    inferred_sandy_foreshore,
    sand_at_observed_shore,
)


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

    def test_tidal_exposure_tracks_the_stage_and_preserves_unobserved_water(self):
        from affine import Affine
        from rasterio.crs import CRS

        values = np.tile([-1., 0., 1., 2., 3.], (3, 1))
        valid = np.ones_like(values, dtype=bool)
        valid[:, -1] = False
        low = exposed_ground(values, valid, Affine.identity(), 0.5)
        high = exposed_ground(values, valid, Affine.identity(), 1.5)
        self.assertTrue(low.equals(shapely.box(2., .5, 3.5, 2.5)))
        self.assertTrue(high.equals(shapely.box(3., .5, 3.5, 2.5)))
        self.assertTrue(exposed_ground(values, valid, Affine.identity(), 2.).is_empty)

        source = LocalMetricFrame(0., 3., 2., metres_at(0.))
        survey = SimpleNamespace(
            values=values, valid=valid, crs=CRS.from_epsg(32631),
            affine=Affine.translation(500000., 0.),
        )
        ocean = replace(self.body, footprint=shapely.box(-1, -1, 5, 4), level=-1.5)
        lake = WaterBody(shapely.box(8, 0, 10, 2), 2., water_class="lake", source_id="pond")
        level = {"water_class": "ocean", "source_id": "coast", "vertical_datum": "survey"}
        fitted, (change,) = refine_tidal_exposure(
            source, (ocean, lake), survey, "coast", (level,), "survey",
        )
        self.assertEqual(fitted[0].level, ocean.level)
        self.assertEqual(fitted[0].source_id, ocean.source_id)
        self.assertIs(fitted[1], lake)
        self.assertFalse(fitted[0].footprint.covers(shapely.Point(2.8, 1.2)))
        for station in ((1., 1.), (4., 1.), (2.8, 3.)):
            self.assertTrue(fitted[0].footprint.covers(shapely.Point(station)))
        self.assertAlmostEqual(change.dry.area, 3., delta=0.01)
        self.assertTrue(change.wet.is_empty)
        with self.assertRaisesRegex(ValueError, "vertical datum"):
            refine_tidal_exposure(source, (ocean,), survey, "coast", (level,), "mismatch")

    def test_schist_relief_preserves_water_route_and_outside_support(self):
        latitude, longitude = -54.85, -68.48
        metres = metres_at(latitude)
        source = LocalMetricFrame(latitude, longitude, 6.0, metres)
        observation = shapely.transform(
            shapely.box(-12, -3, 12, 14), lambda xy: xy / metres + (longitude, latitude),
        )
        provenance = {"foliation": {"reference_latitude_deg": latitude, "strike_deg": 112.5}}
        atlas = SimpleNamespace(
            rock_outcrops=lambda _: [(SCHIST_PROFILE, observation)],
            manifest={"sources": {"lapataia-west-shore": provenance}},
        )
        body = WaterBody(shapely.box(-20, -15, 20, 0), -6, water_class="ocean")
        protected = shapely.box(6, 7, 12, 15)
        extent = shapely.box(-20, -20, 20, 20)
        schist = coastal_schist(atlas, source, extent, (body,), protected, 2083)
        self.assertEqual(schist.exposure.footprint.intersection(body.footprint).area, 0)
        self.assertEqual(schist.exposure.footprint.intersection(protected).area, 0)

        class Ground(dict):
            support = SimpleNamespace(
                suspended_route_decks=(), shore=SimpleNamespace(
                    protection=SimpleNamespace(footprint=protected),
                ),
            )

        xy = np.array([[-20, 0], [20, 0], [20, 20], [-20, 20]])
        bed = (np.column_stack((xy, xy[:, 1] * 0.18)), np.array([[0, 1, 2], [0, 2, 3]]))
        fitted = schist.refine(Ground(ground=bed), extent)["ground"]
        stations = np.array([[0, 0], [0, 4], [9, 10], [-14, 8]])
        rises = indexed_surface_elevations(fitted)(stations) - 0.18 * stations[:, 1]
        np.testing.assert_allclose(rises[[0, 2, 3]], 0, atol=1e-5)
        self.assertGreater(rises[1], 0.05)
        self.assertLess(rises[1], 0.90)

    def test_schist_relief_is_continuous_at_uneven_bed_boundaries(self):
        metres = metres_at(-54.85)
        source = LocalMetricFrame(-54.85, -68.48, 6.0, metres)
        footprint = shapely.box(-12, -12, 12, 12)
        schist = CoastalSchist(
            PolygonExposure(footprint, footprint.boundary, 2.1),
            source, 2083, metres, np.array([1.0, 0.0]),
        )
        xy = np.column_stack((np.linspace(-5, 5, 40), np.zeros(40)))
        folded, _, _ = schist.foliation(xy)
        first = np.floor((source.datum + 0.19 * folded[0]) / BED_SPACING_M)
        boundaries = _bed_boundary(first + np.arange(-20, 20))
        self.assertGreater(np.ptp(np.diff(boundaries)), 0.3)
        z = boundaries - source.datum - 0.19 * folded
        points = np.column_stack((xy, z))
        vertical = np.array([0., 0., 1e-6])
        before = schist.displacement(points - vertical)
        after = schist.displacement(points + vertical)
        np.testing.assert_allclose(before, after, atol=6e-6)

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

    def test_terrain_intersection_breaks_a_straight_lake_shore(self):
        source = self.source()
        source.lon, source.lat = -69.886, -15.888
        source.metres = metres_at(source.lat)
        source.covered_height = lambda xy: -0.09 * xy[:, 1]
        footprint = shapely.box(0, 0, 160, 100)
        lake = WaterBody(footprint, 0, water_class="lake", source_id="lake")
        trace = {
            "water_class": "lake",
            "source_id": "lake",
            "terrain_relief": True,
            "max_offset_m": 1.4,
            "coordinates_lon_lat": [[12, 0], [148, 0]],
        }
        (body,), (change,) = refine_coastal_shorelines(source, (lake,), (trace,))
        self.assertEqual(body.level, lake.level)
        self.assertTrue(body.footprint.is_valid)
        self.assertGreater(change.dry.area, 1)
        self.assertGreater(change.wet.area, 1)
        self.assertTrue(footprint.boundary.buffer(1.4).covers(change.dry.union(change.wet)))
        for point in ((12, 0), (148, 0), (80, 100)):
            self.assertLess(body.footprint.boundary.distance(shapely.Point(point)), 1e-8)

    def test_natural_default_resolves_lakes_and_coasts_around_fixed_contacts(self):
        wall = shapely.LineString([(35, 0), (53, 0)])
        source = self.source((("landuse", wall, {"barrier": "retaining_wall"}),))
        source.lat, source.lon = -15.888, -69.886
        source.metres = metres_at(source.lat)
        source.covered_height = lambda xy: -0.09 * xy[:, 1]
        footprint = shapely.box(0, 0, 160, 100)
        extent = shapely.box(10, -5, 152, 6)
        reservation = shapely.box(91, -2, 95, 3)
        for water_class in ("lake", "ocean"):
            body = WaterBody(footprint, 1.9, water_class=water_class, source_id="bank")
            (refined,), (change,) = refine_natural_shorelines(
                source, (body,), extent, reservations=(reservation,),
            )
            changed = change.dry.union(change.wet)
            self.assertEqual(refined.level, body.level)
            self.assertTrue(refined.footprint.is_valid)
            self.assertGreater(change.dry.area, 1.0)
            self.assertGreater(change.wet.area, 1.0)
            self.assertTrue(extent.covers(changed))
            self.assertTrue(footprint.boundary.buffer(INFERRED_OFFSET_M).covers(changed))
            self.assertTrue(refined.footprint.boundary.covers(wall))
            self.assertTrue(refined.footprint.intersection(reservation).equals(
                footprint.intersection(reservation)
            ))
            bodies, changes = refine_natural_shorelines(
                source, (body,), extent, observed={(water_class, "bank")},
            )
            self.assertIs(bodies[0], body)
            self.assertEqual(changes, ())

    def test_neighbouring_water_and_overlapping_reservations_protect_the_same_bank(self):
        source = self.source()
        source.lat, source.lon = 12., 22.
        source.metres = metres_at(source.lat)
        source.covered_height = lambda xy: -0.09 * xy[:, 1]
        extent = shapely.box(-10, -15, 170, 8)
        lake = WaterBody(shapely.box(0, 0, 160, 100), 0, water_class="lake")
        pond = WaterBody(shapely.box(35, -8, 55, -1), 0, water_class="pond")
        road = shapely.box(95, -2, 115, 2)
        pier = shapely.box(107, -3, 120, 1)
        combined = shapely.union_all([road, pier, pond.footprint])
        (expected,), _ = refine_natural_shorelines(source, (lake,), extent, reservations=(combined,))
        with (
            patch("outshine.water.coastal_shoreline._civil_surfaces", return_value=((road,), pier)),
            patch.object(shapely, "union_all", side_effect=AssertionError),
        ):
            (actual, untouched), (change,) = refine_natural_shorelines(
                source, (lake, pond), extent, observed={("pond", "")},
            )
        self.assertIs(untouched, pond)
        self.assertEqual(actual.footprint.wkb, expected.footprint.wkb)
        self.assertTrue(actual.footprint.boundary.covers(shapely.LineString([(35, 0), (55, 0)])))
        self.assertGreater(change.dry.area + change.wet.area, 1)

    def test_observed_shores_skip_civil_geometry(self):
        with patch("outshine.water.coastal_shoreline.at_grade_routes", side_effect=AssertionError):
            bodies, changes = refine_natural_shorelines(
                self.source(), (self.body,), self.body.footprint.envelope, observed={("ocean", "coast")},
            )
        self.assertIs(bodies[0], self.body)
        self.assertEqual(changes, ())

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

    def test_sandy_foreshore_connects_only_low_unreserved_gaps(self):
        water = WaterBody(shapely.box(0, -15, 70, 0), 0, water_class="ocean")
        sand = shapely.union_all((shapely.box(8, 4, 50, 20), shapely.box(53, 8, 62, 20)))
        reserve = shapely.box(15, -1, 18, 6)
        rock = shapely.box(22, -1, 25, 6)
        source = self.source((("landcover", rock, {"class": "rock"}),))
        source.lat, source.lon, source.datum = 0, 0, 0
        source.metres = metres_at(source.lat)
        source.covered_height = lambda xy: np.where(xy[:, 0] > 40, 0.7, 0.04) * xy[:, 1]
        domain = shapely.box(0, -8, 70, 10)

        gap = inferred_sandy_foreshore(source, sand, (water,), domain, reservations=(reserve,))
        self.assertTrue(sand.union(gap).covers(shapely.box(29, 0.01, 36, 6)))
        self.assertEqual(gap.intersection(water.footprint).area, 0)
        self.assertEqual(gap.intersection(shapely.union_all((reserve, rock))).area, 0)
        self.assertTrue(gap.disjoint(shapely.box(45, 0, 61, 7)))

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
