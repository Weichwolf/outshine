import unittest
from dataclasses import replace

import numpy as np
import shapely
from outshine.architecture.buildings.rail_cross_track_covers import RailOverhang
from outshine.architecture.transport.rail_design import default_rail_design
from outshine.architecture.transport.rail_itineraries import route_train
from outshine.architecture.transport.rail_yards import siding_ladders, yard_plans
from outshine.architecture.transport.route_graph import (
    RouteAttributes,
    RouteContact,
    RouteGraph,
    RouteNode,
    RoutePath,
)
from outshine.architecture.transport.surface_rail import plan_surface_rail


def yard():
    points = (
        (0, 0),
        (-400, 0),
        (-185, 3),
        (-400, 30),
        (330, 0),
        (32, 8),
        (275, 70),
        (-124, -44),
        (-150, -45),
        (70, 18),
    )
    domain = ("rail", 0, "", "", False)
    nodes = tuple(RouteNode((x * 1000, y * 1000), domain) for x, y in points)
    chains = ((0, 1), (0, 2, 3), (0, 4), (0, 5), (5, 6), (5, 7), (8, 9))
    courses = tuple(
        (tuple(nodes[i] for i in chain), shapely.LineString([points[i] for i in chain]))
        for chain in chains
    )
    attributes = RouteAttributes(
        "rail", domain, (1, -1), frozenset({"rail"}), (("service", "siding"),)
    )
    paths = tuple(
        RoutePath(((14, 1, 1), i), attributes, chain)
        for i, (chain, _) in enumerate(courses)
    )
    return courses, RouteGraph(paths, (), (), (), ()), nodes


def select(courses, graph):
    return next(
        yard_plans(
            courses,
            tuple(axis for _, axis in courses),
            graph,
            shapely.Polygon(),
            default_rail_design,
        ),
        None,
    )


def siding_course(*points):
    domain = ("rail", 0, "", "", False)
    nodes = tuple(
        RouteNode((200000 + round(1000 * x), round(1000 * y)), domain)
        for x, y in points
    )
    return nodes, shapely.LineString(points)


def siding_graph(courses):
    attr = RouteAttributes(
        "rail",
        courses[0][0][0].domain,
        (1, -1),
        frozenset({"rail"}),
        (("service", "yard"),),
    )
    paths = tuple(
        RoutePath(((14, 1, 1), i), attr, nodes) for i, (nodes, _) in enumerate(courses)
    )
    return RouteGraph(paths, (), (), (), ())


class RailYardTest(unittest.TestCase):
    def _station_loop(self, platform):
        courses = (
            siding_course((-240, 0), (0, 0)),
            siding_course((0, 0), (450, 0)),
            siding_course((450, 0), (320, 1.6), (22, 1), (0, 0)),
            *(
                siding_course((-240, y), (-60, y), (15, y), (260, y), (450, y))
                for y in (3.4, 7)
            ),
        )
        return plan_surface_rail(
            (),
            shapely.box(-110, -24, 142, 24),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            courses=courses,
            routes=tuple(axis for _, axis in courses),
            platforms=shapely.box(0, platform, 160, 18),
            graph=siding_graph(courses),
        )

    def test_passing_loop_retains_both_neighbouring_routes(self):
        beds = self._station_loop(12)
        for y, exit_y in ((0, 0), (0, 3.3), (3.4, 6.6), (7, 9.9)):
            path, _ = route_train(beds, (-90, y), (115, exit_y))
            np.testing.assert_allclose(path.coords[-1], (115, exit_y))

    def test_platform_prevents_loop_from_displacing_an_existing_track(self):
        beds = self._station_loop(9)
        for y in (0, 3.4, 7):
            path, _ = route_train(beds, (-90, y), (115, y))
            self.assertAlmostEqual(path.length, 205)

    def test_nested_siding_rejoins_beyond_the_scene(self):
        stock = siding_course((-100, 0), (100, 0))
        first = siding_course((-42, -0.25), (85, 15.625), (180, 27.5))
        second = siding_course((8, -0.25), (85, 9.375))
        child = siding_course((-12, 3), (85, 24.825), (180, 27.5))
        courses = (stock, first, second, child)
        graph = siding_graph(courses)

        def plans(extent):
            return list(
                siding_ladders(
                    courses, graph, shapely.Polygon(), default_rail_design, extent
                )
            )

        extent = shapely.box(-110, -15, 105, 45)
        self.assertEqual(len(plans(extent)[0]), 7)
        self.assertEqual(len(plans(shapely.box(-110, -15, 200, 45))[0]), 5)
        beds = plan_surface_rail(
            (),
            extent,
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            routes=tuple(axis for _, axis in courses),
            courses=courses,
            graph=graph,
        )
        for _, axis in courses:
            start, end = (-100, 0), axis.coords[1]
            route, _ = route_train(beds, start, end)
            self.assertEqual(route.coords[-1], end)

    def test_train_reaches_branching_sidings_and_the_stock_exit(self):
        courses = (
            siding_course((-110, 0), (85, 0)),
            siding_course((-62, -0.25), (-20, 5)),
            siding_course((-20, 5), (85, 18.125)),
            siding_course((-20, 5), (85, 31.25)),
            siding_course((-22, -0.25), (85, 13.125)),
            siding_course((18, -0.25), (85, 8.125)),
        )
        graph = siding_graph(courses)
        beds = plan_surface_rail(
            (),
            shapely.box(-125, -15, 95, 45),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            routes=tuple(line for _, line in courses),
            courses=courses,
            graph=graph,
        )
        for _, axis in (courses[0], *courses[2:]):
            start, end = (-110, 0), axis.coords[-1]
            route, _ = route_train(beds, start, end)
            back, _ = route_train(beds, end, start)
            self.assertTrue(route.equals_exact(back.reverse(), 1e-6))

        tip = courses[0][0][0]
        road = replace(tip, domain=("road", 0, "", "", False))
        protected = replace(graph, contacts=(RouteContact(road, tip),))
        for other in (protected, RouteGraph((), (), (), (), ())):
            self.assertFalse(
                list(
                    siding_ladders(
                        courses,
                        other,
                        shapely.Polygon(),
                        default_rail_design,
                        shapely.box(-125, -15, 95, 45),
                    )
                )
            )

    def test_trim_a_spur_crossing_its_stock_at_the_tip(self):
        domain = ("rail", 0, "", "", False)

        def course(a, b):
            nodes = tuple(
                RouteNode((round(x * 1000), round(y * 1000)), domain) for x, y in (a, b)
            )
            return nodes, shapely.LineString([a, b])

        start, main, branch = (-65, 0), (65, 0), (65, 9)
        stock = course(start, main)
        spur = course(branch, (-0.4, -0.05))
        graph = RouteGraph((), (), (), (), ())
        courses = (stock, spur)

        def fit(*covers):
            return plan_surface_rail(
                (),
                shapely.box(-75, -15, 75, 25),
                lambda xy: np.zeros(len(xy)),
                blocked=(),
                routes=tuple(line for _, line in courses),
                courses=courses,
                graph=graph,
                overpasses=covers,
            )

        roof = shapely.box(-10, -5, 10, 5)
        for beds in (
            fit(),
            fit(RailOverhang(roof, 7.0)),
            fit(RailOverhang(shapely.box(20, 15, 30, 20), 2.0)),
        ):
            for end in (main, branch):
                route, _ = route_train(beds, start, end)
                back, _ = route_train(beds, end, start)
                self.assertTrue(route.equals_exact(back.reverse(), 1e-6))
        with self.assertRaises(ValueError):
            route_train(fit(RailOverhang(roof, 2.0)), start, branch)
        tip = spur[0][-1]
        road = replace(tip, domain=("road", 0, "", "", False))
        protected = replace(graph, contacts=(RouteContact(road, tip),))
        self.assertIsNone(select(courses, protected))
        self.assertIsNone(select((stock, course(branch, (-40, -6))), graph))
        raised = tuple(
            replace(n, domain=("rail", 1, "bridge", "", False)) for n in spur[0]
        )
        self.assertIsNone(select((stock, (raised, spur[1])), graph))

    def test_relocates_a_cramped_fork_and_keeps_four_approaches(self):
        courses, graph, nodes = yard()
        plan = select(courses, graph)
        self.assertIsNotNone(plan)
        self.assertIn(nodes[0], plan.turnouts)
        self.assertEqual(len(plan.turnouts), 2)
        ends = [node for chain, _ in plan.courses for node in (chain[0], chain[-1])]
        self.assertTrue({nodes[i] for i in (1, 3, 4, 6)}.issubset(ends))
        self.assertNotIn(nodes[7], ends)
        reverse_order = select(courses[::-1], replace(graph, paths=graph.paths[::-1]))
        self.assertEqual(plan.turnouts, reverse_order.turnouts)
        self.assertEqual(
            {shapely.normalize(axis) for _, axis in plan.courses},
            {shapely.normalize(axis) for _, axis in reverse_order.courses},
        )

    def test_relocated_yard_connects_clear_spur_and_drops_unsnapped_copy_in_fallback(
        self,
    ):
        courses = tuple(
            siding_course(*points)
            for points in (
                ((0, 0), (-320, 0)),
                ((0, 0), (-190, -3), (-320, -28)),
                ((0, 0), (280, 0)),
                ((0, 0), (32, 9)),
                ((32, 9), (320, 90)),
                ((32, 9), (-100, 10)),
            )
        )
        graph = siding_graph(courses)
        start = courses[-1][1].coords[-1]
        raw = shapely.LineString([start, (32, 8.7)])
        routes = (*[line for _, line in courses[:-1]], raw)
        full, fallback = yard_plans(
            courses, routes, graph, shapely.Polygon(), default_rail_design
        )
        self.assertEqual(len(full.turnouts), 3)
        self.assertEqual(len(fallback.turnouts), 2)
        self.assertFalse(
            any(line.intersects(shapely.Point(start)) for line in fallback.lines)
        )
        beds = plan_surface_rail(
            (),
            shapely.box(-165, -80, 155, 90),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            courses=courses,
            graph=graph,
            routes=routes,
        )
        end = courses[4][1].interpolate(75).coords[0]
        route, _ = route_train(beds, start, end)
        back, _ = route_train(beds, end, start)
        self.assertTrue(route.equals_exact(back.reverse(), 1e-6))

    def test_preserves_a_spur_with_a_protected_crossing(self):
        courses, graph, nodes = yard()
        road = replace(nodes[7], domain=("road", 0, "", "", False))
        graph = replace(graph, contacts=(RouteContact(road, nodes[7]),))
        plan = select(courses, graph)
        self.assertIsNotNone(plan)
        self.assertIn(courses[5], plan.courses)

    def test_preserves_an_approach_with_main_line_evidence(self):
        courses, graph, _ = yard()
        first = graph.paths[0]
        main = replace(
            first, attributes=replace(first.attributes, tags=(("usage", "main"),))
        )
        self.assertIsNone(
            select(courses, replace(graph, paths=(main, *graph.paths[1:])))
        )
