import unittest
from dataclasses import replace

import numpy as np
import shapely
from outshine.architecture.transport.road_forks import (
    mapped_road_forks,
    road_fork_deck_exits,
)
from outshine.architecture.transport.route_graph import (
    RouteAttributes,
    RouteGraph,
    RouteNode,
    RoutePath,
)
from outshine.architecture.transport.route_portals import RouteBridgeJoint, RoutePortal
from outshine.architecture.transport.route_tiles import grid_point
from outshine.architecture.transport.viaducts import Viaduct
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.world.geometry_products import LocalGeometry, UnfittedRouteSurface
from outshine.world.road_fork_repairs import _retained_floors


def _path(way, coords, layer, direction=1):
    role = "bridge" if layer else ""
    domain = ("land", layer, role, "", False)
    return RoutePath(
        ((14, 8192, 8192), way),
        RouteAttributes("motorway", domain, (direction,), frozenset({"motor"}), ()),
        tuple(RouteNode(grid_point(x / 111000, y / 111000), domain) for x, y in coords),
    )


def _project(lon, lat):
    return np.column_stack((lon, lat)) * 111000


class RoadForkTest(unittest.TestCase):
    def setUp(self):
        entry = _path(1, [(0, -40), (0, 0)], 0)
        stem = _path(2, [(0, 0), (0, 15)], 1)
        west = _path(3, [(0, 15), (-28, 42)], 1)
        east = _path(4, [(0, 15), (30, 42)], 1)
        upper = _path(5, [(30, 42), (45, 80)], 3)
        unrelated = _path(6, [(0, 15), (0, 42)], 2)
        portal = RoutePortal(
            entry.nodes[-1],
            stem.nodes[0],
            entry.nodes[0].point,
            stem.nodes[1].point,
            frozenset({"motor"}),
            frozenset(),
        )
        joint = RouteBridgeJoint(
            east.nodes[-1], upper.nodes[0], east.nodes[0].point, True, False
        )
        self.graph = RouteGraph(
            (entry, stem, west, east, upper, unrelated),
            (),
            (),
            (),
            (portal,),
            bridge_joints=(joint,),
        )

    def test_fork_retains_both_directed_exits_and_evidenced_layer_change(self):
        extent = shapely.box(-100, -100, 100, 100)
        graph = self.graph
        duplicate = replace(graph.paths[2], source=((14, 8191, 8192), 3))
        shuffled = replace(graph, paths=(duplicate, *graph.paths[::-1]))
        for observed in (graph, shuffled):
            (fork,) = mapped_road_forks(observed, _project, extent)
            self.assertEqual(
                [
                    [(way, level) for way, level, _ in part.sections]
                    for part in (fork.inlet, fork.stem, *fork.exits)
                ],
                [[(1, 0)], [(2, 1)], [(3, 1)], [(4, 1), (5, 3)]],
            )
            self.assertEqual(fork.inlet.axis.coords[-1], fork.stem.axis.coords[0])
            self.assertTrue(
                all(
                    branch.axis.coords[0] == fork.stem.axis.coords[-1]
                    for branch in fork.exits
                )
            )

    def test_reversed_exit_does_not_become_an_outbound_lane(self):
        east = self.graph.paths[3]
        wrong = replace(east, attributes=replace(east.attributes, directions=(-1,)))
        graph = replace(
            self.graph, paths=(*self.graph.paths[:3], wrong, *self.graph.paths[4:])
        )
        self.assertEqual(
            tuple(
                mapped_road_forks(graph, _project, shapely.box(-100, -100, 100, 100))
            ),
            (),
        )

    def test_road_fork_seats_on_both_owned_decks(self):
        extent = shapely.box(-100, -100, 100, 100)
        (fork,) = mapped_road_forks(self.graph, _project, extent)
        decks = []
        for branch, key in zip(fork.exits, (11, 12), strict=True):
            _, layer, axis = branch.sections[-1]
            footprint = axis.buffer(5)
            deck = Viaduct(
                footprint,
                footprint,
                layer,
                frozenset({key}),
                shapely.Polygon(),
                np.zeros(2),
                np.array([0, 1]),
                axis.length,
                10.0,
                0.0,
                outline_id=key,
            )
            decks.append(deck)
        wrong = replace(decks[1], carriageways=frozenset({13}), outline_id=13)
        ways = {11: 3, 12: 5, 13: 4}
        seats = road_fork_deck_exits(fork, (*decks, wrong), ways, 3.75)
        self.assertEqual([seat.deck.outline_id for seat in seats], [11, 12])
        self.assertTrue(
            all(
                seat.deck.pavement.covers(shapely.Point(seat.axis.coords[-1]))
                for seat in seats
            )
        )
        self.assertEqual(road_fork_deck_exits(fork, (decks[0], wrong), ways, 3.75), ())

    def test_fork_clears_raw_caps_and_preserves_fitted_walkways(self):
        built = shapely.Polygon([(0, 0), (2, 0), (0, 2)])
        raw = shapely.Polygon([(4, 0), (6, 0), (4, 2)])
        mesh = MeshBuffers()
        for outline in (built, raw):
            mesh.add(
                "sidewalk",
                np.c_[np.asarray(outline.exterior.coords)[:3], np.zeros(3)],
                [[0, 1, 2]],
            )
        world = LocalGeometry(
            geometry=mesh,
            unfitted_routes=(UnfittedRouteSurface(13, raw, "sidewalk", slice(1, 2)),),
        )
        area = shapely.box(-1, -1, 7, 3)
        ((kind, floor, retained, _),) = _retained_floors(world, area, shapely.Polygon())
        self.assertEqual(kind, "sidewalk")
        self.assertEqual(len(floor.triangles), 1)
        self.assertTrue(retained.equals(built))
        ((_, _, clearance, _),) = _retained_floors(
            world, area, shapely.Polygon(), fitted_only=False
        )
        self.assertTrue(clearance.equals(built.union(raw)))
