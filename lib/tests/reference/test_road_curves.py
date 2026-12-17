import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bridge_lane_layout import PAINT_WIDTH_M
from outshine.architecture.transport.ground_lane_markings import (
    TrafficCourse,
    WheelPolish,
    ground_lane_markings,
)
from outshine.architecture.transport.pavement_paint import painted_carriageway
from outshine.architecture.transport.road_curves import fit_road_curves
from outshine.terrain.ground_surface import at_grade_routes
from outshine.world.scene import SceneView


class RoadCurveTest(unittest.TestCase):
    def setUp(self):
        self.axis = shapely.LineString([(-30, 0), (0, 0), (30, 8)])
        self.tags = {"class": "secondary", "id": 1, "lanes": 2}
        self.road = ("transportation", self.axis, self.tags)

    def test_shared_curve_keeps_approaches_and_paint_inside_pavement(self):
        ((_, line, tags),) = fit_road_curves([self.road], 100)
        self.assertIs(tags, self.tags)
        self.assertGreater(len(line.coords), 3)
        self.assertEqual(line.coords[0], self.axis.coords[0])
        self.assertEqual(line.coords[-1], self.axis.coords[-1])
        directions = np.diff(line.coords, axis=0)
        bearings = np.arctan2(directions[:, 1], directions[:, 0])
        np.testing.assert_allclose(bearings[[0, -1]], [0, np.arctan2(8, 30)])
        self.assertLess(abs(np.diff(bearings)).max(), np.deg2rad(3))
        routes = [(line, tags)]
        surface = at_grade_routes(routes, shapely.box(-40, -40, 40, 40))["road"]
        paint = ground_lane_markings(routes, surface, shapely.Polygon(), {}, ())
        self.assertTrue(paint)
        self.assertTrue(surface.covers(shapely.union_all(paint)))
        self.assertTrue(
            line.buffer(PAINT_WIDTH_M / 2 + 1e-6).covers(shapely.union_all(paint))
        )

    def test_crosswalk_omits_intersecting_dash_without_shifting_its_neighbours(self):
        axis = shapely.LineString([(-30, 0), (30, 0)])
        args = ([(axis, self.tags)], axis.buffer(3.5), shapely.Polygon(), {}, ())
        baseline = ground_lane_markings(*args)
        crossing = shapely.box(-0.9, -4, 0.9, 4)
        retained = ground_lane_markings(*args, crosswalks=crossing)
        self.assertEqual(len(retained), len(baseline) - 1)
        self.assertEqual(set(retained), {p for p in baseline if p.disjoint(crossing)})

    def test_wheel_paths_respect_lane_width_and_stop_at_the_end_of_the_road(self):
        axis = shapely.LineString([(-12, 0), (12, 0)])
        street = axis.buffer(3.5, cap_style="flat")
        ground = (
            np.array([[-12, -3.5, 0], [12, -3.5, 0], [12, 3.5, 0], [-12, 3.5, 0]]),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        points = np.array(
            [[0, y, 0] for y in (-2.53, -0.97, 0.97, 2.53, 0, 1.75, 3.5)]
            + [[13, 0, 0], [0, 0.97, 5]]
        )
        for line in (axis, axis.reverse()):
            traffic = []
            paint = ground_lane_markings(
                [(line, self.tags)], street, street, {axis: 7.0}, (), traffic=traffic
            )
            self.assertFalse(paint)
            polish = WheelPolish(traffic, ground, np.zeros(3))
            wear = polish.sample(points)
            view = SimpleNamespace(wheel_polish=polish)
            exposed = SceneView.ground_blend(view, "pavement paint", points)
            self.assertTrue(np.all((exposed[:4] > 0.2) & (exposed[:4] < 1)))
            self.assertTrue((exposed[4:] < 0.02).all())
            np.testing.assert_allclose(wear[:4], 1)
            self.assertTrue((wear[4:] < 0.02).all())
            np.testing.assert_array_equal(
                wear, WheelPolish(traffic * 2, ground, np.zeros(3)).sample(points)
            )

    def test_crossing_paint_chips_only_along_nearby_traffic_paths(self):
        axis = shapely.LineString([(-60, 0), (60, 0)])
        street = shapely.box(-60, -3.5, 60, 3.5)
        course = TrafficCourse(axis, street, 7, 2)
        road = np.column_stack((shapely.get_coordinates(street)[:4], np.zeros(4)))
        ground = road, np.array([[0, 1, 2], [0, 2, 3]])
        bar = shapely.box(-0.22, -3.4, 0.22, 3.4)
        far = shapely.box(42, -3.4, 42.44, 3.4)
        marks = (bar, far)
        polish = WheelPolish([course], ground, np.zeros(3))
        self.assertIs(polish.worn_markings(marks, lambda xy: 1, focal=1600), marks)
        worn, distant = polish.worn_markings(marks, lambda xy: 0, focal=1600)
        self.assertIs(distant, far)
        wide = WheelPolish([course], ground, np.array([15, 0, 1.7]))
        self.assertIs(wide.worn_markings(marks, lambda xy: 0, focal=200), marks)
        self.assertTrue(worn.is_valid and bar.covers(worn))
        self.assertTrue(worn.covers(bar.buffer(-PAINT_WIDTH_M / 4)))
        self.assertTrue(worn.covers(shapely.Point(0.215, 0)))
        self.assertFalse(worn.covers(shapely.Point(0.215, 0.97)))
        moved = WheelPolish([course], ground, np.array([2, 4, 1.7]))
        self.assertTrue(
            moved.worn_markings(marks, lambda xy: 0, focal=1600)[0].equals(worn)
        )
        draws = painted_carriageway(*ground, [slice(0, 2)], (worn, distant))
        surfaces = {}
        for name, vertices, faces in draws:
            surfaces.setdefault(name, []).extend(shapely.polygons(vertices[faces, :2]))
        paint = shapely.union_all(surfaces["pavement paint"])
        asphalt = shapely.union_all(surfaces["road"])
        self.assertLess(paint.intersection(asphalt).area, 1e-8)
        self.assertLess(street.symmetric_difference(paint.union(asphalt)).area, 1e-8)
        self.assertTrue(asphalt.covers(shapely.Point(0.215, 0.97)))

    def test_wheel_paths_spread_only_on_intersecting_courses(self):
        def course(a, b):
            line = shapely.LineString([a, b])
            return TrafficCourse(line, line.buffer(3.5, cap_style="flat"), 7, 2)

        ground = (
            np.array([[-15, -15, 0], [15, -15, 0], [15, 15, 0], [-15, 15, 0]]),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        road = course((-12, 0), (12, 0))
        cross = course((0, -12), (0, 0))
        service = course((-12, 7), (12, 7))
        points = np.array(
            [
                [x, y, 0]
                for x, y in ((0, 0.97), (0, 1.75), (5, 0.97), (9, 0.97), (0, 4.47))
            ]
        )

        def sample(*courses):
            return WheelPolish(courses, ground, np.zeros(3)).sample(points)

        straight = sample(road, service)
        split = sample(course((-12, 0), (0, 0)), course((0, 0), (12, 0)), service)
        np.testing.assert_array_equal(straight, split)
        junction = sample(road, cross, service)
        self.assertLess(junction[0], junction[2])
        self.assertLess(junction[2], junction[3])
        self.assertGreater(junction[1], straight[1])
        np.testing.assert_array_equal(junction[3:], straight[3:])
        np.testing.assert_array_equal(junction, sample(service, cross, road, cross))

    def test_side_road_polish_fades_into_the_through_road(self):
        axes = [
            shapely.LineString(coords)
            for coords in ([(-12, 0), (12, 0)], [(0, -12), (0, 0)])
        ]
        ground = (
            np.array([[-15, -15, 0], [15, -15, 0], [15, 15, 0], [-15, 15, 0]]),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        points = np.array([[2.53, y, 0] for y in (-4, -0.01, 0, 0.01)])
        for arm in (axes[1], axes[1].reverse()):
            courses = [
                TrafficCourse(a, a.buffer(3.5, cap_style="flat"), 7, 2)
                for a in (axes[0], arm)
            ]
            wear = WheelPolish(courses, ground, np.zeros(3)).sample(points)
            self.assertGreater(wear[0], wear[1])
            self.assertLess(np.ptp(wear[1:]), 0.02)

    def test_polish_turns_only_between_connected_one_way_lanes_on_the_ground(self):
        approach = shapely.LineString([(0, 0), (-12, 0)])
        branch = shapely.LineString([(0, 0), (0, 12)])
        surface = shapely.box(-15, -15, 15, 15)
        ground = (
            np.array([[x, y, 0] for x, y in surface.exterior.coords[:-1]]),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        points = np.array([[-3.24, 3.24, 0], [-3.24, 3.24, 5], [-6, 6, 0]])

        def sample(direction):
            routes = [
                (approach, self.tags | {"oneway": -1}),
                (branch, self.tags | {"oneway": direction}),
            ]
            courses = []
            widths = {line.normalize(): 7 for line, _ in routes}
            ground_lane_markings(routes, surface, surface, widths, (), traffic=courses)
            return WheelPolish(courses, ground, np.zeros(3)).sample(points)

        turn = sample(1)
        self.assertGreater(turn[0], sample(-1)[0] + 0.3)
        np.testing.assert_array_equal(turn[1:], 0)

    def test_short_links_favour_more_bends_then_larger_heading_changes(self):
        for turns, expected in (
            ([18, 22], [2]),
            ([18, 22, 18], [1, 3]),
            ([18, 22, 18, 20], [2, 4]),
        ):
            with self.subTest(turns=turns):
                headings = np.deg2rad(np.cumsum([0, *turns]))
                lengths = np.array([30, *([3] * (len(turns) - 1)), 30])
                edges = np.column_stack((np.cos(headings), np.sin(headings)))
                xy = np.vstack(([0, 0], np.cumsum(edges * lengths[:, None], axis=0)))

                def fit(points):
                    road = ("transportation", shapely.LineString(points), self.tags)
                    return fit_road_curves([road], 200)[0][1]

                axis = fit(xy)
                np.testing.assert_allclose(
                    axis.coords, fit(xy[::-1]).coords[::-1], atol=1e-8
                )
                rounded = np.flatnonzero(
                    shapely.distance(axis, shapely.points(xy)) > 1e-6
                )
                np.testing.assert_array_equal(rounded, expected)
                self.assertTrue(axis.is_simple)

    def test_crossing_approach_and_built_contacts_are_unchanged(self):
        crossing = shapely.LineString([(2, -10), (2, 10)])
        for obstacle in [
            ("transportation", crossing, {"class": "rail"}),
            (
                "transportation",
                shapely.LineString([(-30, -5), (30, -5)]),
                {"class": "rail"},
            ),
            ("transportation", crossing, {"class": "path"}),
            ("building", shapely.box(0, 3, 3, 5), {}),
            ("waterway", crossing, {}),
        ]:
            with self.subTest(layer=obstacle[0]):
                self.assertIs(
                    fit_road_curves([self.road, obstacle], 100)[0][1], self.axis
                )

    def test_shared_branch_on_another_part_stays_connected(self):
        branch = shapely.LineString([(0, 0), (1, 15)])
        geometry = shapely.MultiLineString([self.axis, branch])
        road = ("transportation", geometry, self.tags)
        self.assertIs(fit_road_curves([road], 100)[0][1], geometry)
