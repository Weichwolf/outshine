import unittest
from dataclasses import replace

import shapely
from outshine.architecture.transport.rail_design import default_rail_design
from outshine.architecture.transport.rail_yards import plan_yard_throats
from outshine.architecture.transport.route_graph import (
    RouteAttributes,
    RouteContact,
    RouteGraph,
    RouteNode,
    RoutePath,
)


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
    return plan_yard_throats(
        courses,
        tuple(axis for _, axis in courses),
        graph,
        shapely.Polygon(),
        default_rail_design,
    )


class RailYardTest(unittest.TestCase):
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
