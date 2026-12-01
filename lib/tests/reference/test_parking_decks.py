import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bridge_approaches import BridgeApproach
from outshine.architecture.transport.parking_decks import parking_deck_layouts
from outshine.world.mesh import assemble


class ParkingDeckTest(unittest.TestCase):
    def setUp(self):
        start, end = (-92.0, -25.0), (92.0, -25.0)
        entry = (-38.0, -25.0)
        self.host = shapely.LineString([start, entry, end])
        self.bridged = {
            "class": "primary",
            "oneway": 1,
            "layer": 1,
            "brunnel": "bridge",
        }
        corners = [(-38.0, -5.0), (38.0, -5.0), (38.0, 47.0), (-38.0, 47.0)]
        service = self.bridged | {"class": "service"}
        self.roads = [
            (self.host, self.bridged),
            *[
                (shapely.LineString([a, b]), service | {"service": "parking_aisle"})
                for a, b in zip(corners, [*corners[1:], corners[0]], strict=True)
            ],
            (
                shapely.LineString([entry, corners[0]]),
                service | {"service": "driveway"},
            ),
            (
                shapely.LineString([corners[1], (38.0, -24.78)]),
                service | {"service": "driveway"},
            ),
        ]
        self.approaches = {
            (1, start): BridgeApproach(np.array([start, (-119.0, -25.0)]), True, False),
            (1, end): BridgeApproach(np.array([end, (119.0, -25.0)]), False, True),
        }

    def test_parking_ring_connects_to_its_host_and_produces_painted_bays(self):
        tunnel = shapely.LineString([(-45, 22), (45, 22)])
        scene = SimpleNamespace(
            features=[
                *(("transportation", *road) for road in self.roads),
                (
                    "transportation",
                    tunnel,
                    {"class": "rail", "brunnel": "tunnel", "layer": -1},
                ),
            ],
            road_bridge_context=(self.approaches, ()),
            height=lambda xy: np.asarray(xy) @ [0.003, 0.001],
        )
        meshes = assemble(scene, 135.0)
        [deck] = meshes.architecture.bridge_networks
        [connection] = deck.inferred_connections
        self.assertAlmostEqual(connection.length, 0.22)
        self.assertEqual(len(deck.parking_cells), 1)
        self.assertIn("pavement paint", meshes)
        self.assertTrue(deck.pier_exclusions.covers(shapely.Point(0, 22)))
        for route in deck.axes:
            stations = np.linspace(0.01, route.length - 0.01, 24)
            positions = shapely.get_coordinates(
                shapely.line_interpolate_point(route, stations)
            )
            self.assertTrue(np.isfinite(deck.height(positions)).all())

    def test_rejects_an_inferred_exit_close_to_two_same_level_roads(self):
        adjacent = shapely.LineString([(35, -24.65), (43, -24.65)])
        roads = [*self.roads, (adjacent, self.bridged)]
        self.assertFalse(list(parking_deck_layouts(roads, self.approaches)))

    def test_rejects_a_parking_loop_that_cannot_be_driven_from_the_entrance(self):
        aisle, tags = self.roads[1]
        roads = [self.roads[0], (aisle, tags | {"oneway": -1}), *self.roads[2:]]
        self.assertFalse(list(parking_deck_layouts(roads, self.approaches)))
