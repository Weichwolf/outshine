import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bridge_approaches import (
    BridgeApproach,
    GroundRoadArm,
)
from outshine.architecture.transport.paired_road_bridges import paired_road_bridges
from outshine.architecture.transport.route_graph import (
    RouteAttributes,
    RouteNode,
    RoutePath,
)
from outshine.architecture.transport.route_tiles import geography, grid_point


class PairedRoadBridgesTest(unittest.TestCase):
    def test_opposite_decks_keep_the_mapped_connector_and_its_inbound_ramp(self):
        scale = 100_000
        ground = ("land", 0, "", "", False)

        def project(lon, lat):
            return np.c_[lon, lat] * scale

        def nodes(points):
            return tuple(
                RouteNode(grid_point(x / scale, y / scale), ground) for x, y in points
            )

        def line(*points):
            return shapely.LineString(
                project(*np.array([geography(node.point) for node in nodes(points)]).T)
            )

        def arm(width, grade, *points):
            return GroundRoadArm(line(*points), width, grade)

        def contact(first, second, entry, exit, *branches):
            road = arm(3.5, 0.10, first, second)
            return BridgeApproach(
                np.asarray(road.axis.coords), entry, exit, branches, road=road
            )

        def path(index, *points):
            return RoutePath(
                ((14, 0, 0), index),
                RouteAttributes("motorway", ground, (1,), frozenset({"motor"}), ()),
                nodes(points),
            )

        inbound, outbound = line((18, -4), (-20, -4)), line((-20, 4), (18, 4))
        first, second = (28, -4), (28, 4)
        connector = path(1, second, first)
        ramp = path(2, (32, 145), (29, 25), second)
        source = SimpleNamespace(
            metric=project, road_bridge_graph=SimpleNamespace(paths=(connector, ramp))
        )
        tags = {"class": "primary", "oneway": 1, "brunnel": "bridge", "layer": 1}
        roads = ((inbound, tags), (outbound, tags))
        approaches = (
            contact(
                (18, -4),
                first,
                True,
                False,
                arm(3.5, 0.10, first, (115, -4)),
                arm(3.75, 0.07, first, second),
            ),
            contact((-20, -4), (-145, -4), False, True),
            contact((-20, 4), (-145, 4), True, False),
            contact(
                (18, 4),
                second,
                False,
                True,
                arm(3.5, 0.10, second, (109, 4)),
                arm(3.75, 0.07, second, first),
                arm(3.75, 0.07, second, (29, 25)),
            ),
        )
        contacts = {
            (1, tuple(np.round(approach.points[0], 6))): approach
            for approach in approaches
        }
        extent = shapely.box(-210, -210, 210, 210)
        layer, owned, result = next(
            paired_road_bridges(source, roads, contacts, extent)
        )
        self.assertEqual(layer, 1)
        self.assertEqual(owned, frozenset({id(inbound), id(outbound)}))
        self.assertEqual(len(result.layout.anchors), 5)
        self.assertEqual(len(result.layout.axes), 4)
        cap = result.layout.footprint.buffer(2e-6)
        self.assertTrue(cap.covers(inbound) and cap.covers(outbound))
        self.assertTrue(cap.covers(line(second, (29, 25))))
        self.assertFalse(
            result.ground_pavement.covers(inbound.interpolate(0.5, normalized=True))
        )
        cropped = shapely.box(-25, -6, 20, -2)
        self.assertFalse(outbound.intersects(cropped))
        chosen = next(paired_road_bridges(source, roads, contacts, cropped))[2]
        self.assertTrue(
            chosen.layout.footprint.equals_exact(result.layout.footprint, 1e-7)
        )
        reversed_link = replace(connector, nodes=connector.nodes[::-1])
        source.road_bridge_graph.paths = (reversed_link, ramp)
        self.assertFalse(tuple(paired_road_bridges(source, roads, contacts, extent)))
