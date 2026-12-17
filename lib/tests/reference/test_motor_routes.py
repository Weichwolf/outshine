import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.ground_lane_markings import ground_lane_markings
from outshine.architecture.transport.route_graph import RouteGraph, _attributes
from outshine.architecture.transport.route_records import RouteNode, RoutePath
from outshine.architecture.transport.route_tiles import geography, grid_point
from outshine.world.geometry_products import LocalGeometry


def project(lon, lat):
    return np.column_stack((lon, lat)) * 100000


class MotorRoutesTest(unittest.TestCase):
    def build(
        self,
        *,
        reverse=False,
        forbidden=False,
        slope=0,
        wall=None,
        gap=False,
        mirror=False,
        lanes=None,
        barrier=False,
    ):
        local = LocalGeometry()
        paths, roads = [], []
        for i, (xy, tags) in enumerate(
            (
                ([(-6, -12), (-0.25, -0.5)], {"ramp": 1, "oneway": 1}),
                ([(-15, 0), (15, 0)], {"oneway": -1 if forbidden else 1}),
                ([(15, 0), (30, 0)], {"oneway": 1}),
            )
        ):
            if mirror:
                xy = [(x, -y) for x, y in xy]
            if lanes is not None:
                tags["lanes"] = lanes[min(i, 1)]
            if reverse:
                xy = xy[::-1]
                tags["oneway"] *= -1
            tags["class"] = "secondary"
            attrs = _attributes(tags)
            nodes = tuple(
                RouteNode(grid_point(x / 100000, y / 100000), attrs.domain)
                for x, y in xy
            )
            paths.append(RoutePath(((14, 8192, 8192), i), attrs, nodes))
            points = project(*np.array([geography(n.point) for n in nodes]).T)
            roads.append((shapely.LineString(points), tags))
        graph = RouteGraph(tuple(paths), (), (), (), ())
        pavement = shapely.box(-20, -20, 35, 20)
        ground_lane_markings(
            roads, pavement, pavement, {}, (), traffic=local.support.traffic_courses
        )
        for left, right in ((-20, 35),) if not gap else ((-20, -1.1), (-1, 35)):
            vertices = np.array(
                [
                    [x, y, y * slope]
                    for x, y in shapely.box(left, -20, right, 20).exterior.coords[:-1]
                ]
            )
            local.geometry.add("road", vertices, [[0, 1, 2], [0, 2, 3]])
        local.support.ground_pavement_faces["road"] = (slice(None),)
        if wall is not None:
            local.geometry.add(
                "wall", [[0, -10, wall], [0, 10, wall], [0, 0, wall + 4]], [[0, 1, 2]]
            )
        if barrier:
            local.geometry.add(
                "wall", [[3.5, -1.6, 0], [8, -1.6, 0], [3.5, -1.6, 4]], [[0, 1, 2]]
            )
        local.geometry.pack()
        source = SimpleNamespace(transport_graph=graph, metric=project)
        edges = tuple(graph.connections("motor"))
        routes = local.motor_routes(source, headroom=2.8)
        self.assertEqual(edges, tuple(graph.connections("motor")))
        return routes, edges

    def test_leave_ramp_and_continue_beyond_receiving_edge(self):
        for reverse in (False, True):
            routes, (ramp, street, next_edge) = self.build(reverse=reverse)
            self.assertEqual(routes.successors(ramp), (street,))
            self.assertEqual(routes.successors(street), (next_edge,))
            self.assertFalse(routes.successors(street[::-1]))
            _, turn = routes.turns[ramp]
            self.assertTrue(np.isfinite(turn.wheel_heights).all())
            self.assertEqual(turn.wheel_heights.shape[1:], (2, 2))
            self.assertGreater(turn.path.directions[-1, 0], 0.99)

    def test_merge_follows_adjacent_lane_centres_on_both_sides(self):
        for mirror in (False, True):
            for lanes in ((2, 2), (1, 2), (2, 1), (1, 1)):
                with self.subTest(mirror=mirror, lanes=lanes):
                    routes, (ramp, street, _) = self.build(mirror=mirror, lanes=lanes)
                    target, turn = routes.turns[ramp]
                    self.assertEqual(target, street)
                    for k, edge, count in ((0, ramp, lanes[0]), (-1, street, lanes[1])):
                        a, b = project(*np.array([geography(n.point) for n in edge]).T)
                        along = (b - a) / np.linalg.norm(b - a)
                        left = along[::-1] * [-1, 1]
                        signed = (turn.path.centres[k] - a) @ left
                        expected = (1 if mirror else -1) * (1.625 if count == 2 else 0)
                        self.assertAlmostEqual(signed, expected)
                        np.testing.assert_allclose(
                            turn.path.directions[k], along, atol=1e-7
                        )

    def test_barrier_on_the_merge_lane_cannot_be_bypassed_on_the_divider(self):
        routes, edges = self.build(barrier=True, lanes=(1, 1))
        self.assertTrue(routes.successors(edges[0]))
        routes, edges = self.build(barrier=True, lanes=(2, 2))
        self.assertFalse(routes.successors(edges[0]))

    def test_turn_requires_direction_continuous_pavement_and_clearance(self):
        for options in (
            {"forbidden": True},
            {"slope": 0.3},
            {"wall": 1},
            {"gap": True},
        ):
            with self.subTest(options=options):
                routes, edges = self.build(**options)
                self.assertFalse(routes.successors(edges[0]))
        routes, edges = self.build(wall=3)
        self.assertTrue(routes.successors(edges[0]))
