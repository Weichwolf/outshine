import unittest
from dataclasses import replace

import numpy as np
import shapely
from outshine.architecture.transport.bridge_approaches import BridgeApproach
from outshine.architecture.transport.road_deck_joints import (
    ground_deck_joints,
    road_deck_joints,
)
from outshine.architecture.transport.route_graph import (
    RouteAttributes,
    RouteGraph,
    RouteNode,
    RoutePath,
)
from outshine.architecture.transport.route_portals import RouteBridgeJoint
from outshine.architecture.transport.route_tiles import geography, grid_point
from outshine.architecture.transport.viaducts import Viaduct


def _metric(lon, lat):
    return np.column_stack((lon, lat)) * 111_000


def _road(way, layer, positions, elevation, pavement, flow=1):
    domain = ("land", layer, "bridge", "", False)
    nodes = tuple(RouteNode(grid_point(x / 111_000, 0), domain) for x in positions)
    tags = {
        "id": way,
        "class": "motorway",
        "brunnel": "bridge",
        "layer": layer,
        "oneway": flow,
    }
    path = RoutePath(
        ((14, 8192, 8192), way),
        RouteAttributes(
            "motorway", domain, (flow,), frozenset({"motor"}), tuple(tags.items())
        ),
        nodes,
    )
    axis = shapely.LineString(
        _metric(*np.asarray([geography(node.point) for node in nodes]).T)
    )
    deck = Viaduct(
        pavement,
        pavement,
        layer,
        frozenset({id(axis)}),
        shapely.Polygon(),
        np.zeros(2),
        np.array([1.0, 0.0]),
        40.0,
        elevation,
        0,
        outline_id=100 + way,
    )
    return path, deck, ("transportation", axis, tags)


class RoadDeckJointTest(unittest.TestCase):
    def setUp(self):
        self.up, self.left, a = _road(
            11, 5, (0, -40), 10, shapely.box(-40, -4, -8, 4), flow=-1
        )
        self.down, self.right, b = _road(12, 1, (0, 40), 6, shapely.box(0, -4, 40, 4))
        self.features = a, b
        self.joint = RouteBridgeJoint(
            self.down.nodes[0], self.up.nodes[0], self.down.nodes[1].point, False, True
        )
        self.extent = shapely.box(-50, -10, 50, 10)

    def _find(self, *, joints=None, decks=None, paths=None, features=None):
        graph = RouteGraph(
            (self.up, self.down) if paths is None else paths,
            (),
            (),
            (),
            (),
            bridge_joints=(self.joint,) if joints is None else joints,
        )
        return road_deck_joints(
            graph,
            self.features if features is None else features,
            (self.left, self.right) if decks is None else decks,
            _metric,
            self.extent,
        )

    def test_routes_keep_their_direction_and_physical_support_above_four_layers(self):
        wrong_level = replace(
            self.left, outline_id=301, outline_layer=1, pavement=self.extent
        )
        whole = self._find(decks=(wrong_level, self.right, self.left))
        self.assertEqual(len(whole), 1)
        found = whole[0]
        self.assertIs(found.departure.deck, self.left)
        self.assertIs(found.arrival.deck, self.right)
        self.assertAlmostEqual(found.departure.unsupported_m, 8.0, places=5)
        self.assertEqual(found.step_m, 4.0)
        self.assertEqual(found.departure.axis.coords[-1], (0, 0))
        other = self._find(
            paths=(self.down, self.up),
            decks=(self.left, self.right, wrong_level),
            features=self.features[::-1],
        )
        self.assertEqual(
            [(j.departure.source_way, j.arrival.source_way) for j in other], [(11, 12)]
        )

    def test_shared_xy_without_a_directed_movement_does_not_need_a_join(self):
        self.assertEqual(self._find(joints=()), ())
        self.assertEqual(
            self._find(joints=(replace(self.joint, to_lower=False, to_upper=True),)), ()
        )

    def test_a_tie_between_physical_decks_is_left_unresolved(self):
        twin = replace(self.left, outline_id=401)
        self.assertEqual(self._find(decks=(self.left, twin, self.right)), ())

    def test_ground_repair_requires_a_directed_ground_port_on_the_unsupported_arm(self):
        axis = self.features[1][1]
        ground = axis.coords[-1]
        port = BridgeApproach(np.asarray([ground, (80, 0)]), False, True)
        graph = RouteGraph(
            (self.up, self.down), (), (), (), (), bridge_joints=(self.joint,)
        )

        def find(contact, decks=(self.left,)):
            return ground_deck_joints(
                graph,
                self.features,
                decks,
                _metric,
                self.extent,
                {(1, tuple(np.round(ground, 6))): contact},
            )

        (joint,) = find(port)
        self.assertIs(joint.ground, port)
        self.assertIs(joint.receiver.deck, self.left)
        self.assertEqual(joint.axis.coords[0], ground)
        self.assertFalse(joint.toward_deck)
        self.assertFalse(find(replace(port, entry=True, exit=False)))
        self.assertFalse(find(port, decks=(self.left, self.right)))
