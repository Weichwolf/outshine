import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.transport.bridge_approaches import BridgeApproach
from outshine.transport.tram_rails import RAIL_HEAD_SPACING_M
from outshine.transport.viaducts import LOWER_CLEARANCE, SLAB_DEPTH
from outshine.world.mesh import assemble


class RoadBridgeTest(unittest.TestCase):
    def test_two_one_way_ramps_merge_on_one_deck_over_an_independent_road(self):
        west, northwest, east = (-90.0, -30.0), (-90.0, 30.0), (110.0, 0.0)
        node = (0.0, 0.0)
        axes = (
            shapely.LineString([west, (-35, -16), node]),
            shapely.LineString([northwest, (-35, 16), node]),
            shapely.LineString([node, east]),
        )
        approaches = {
            (1, west): BridgeApproach(np.array([west, (-120.0, -40.0)]), True, False),
            (1, northwest): BridgeApproach(
                np.array([northwest, (-120.0, 40.0)]), True, False
            ),
            (1, east): BridgeApproach(np.array([east, (140.0, 0.0)]), False, True),
        }
        lower = shapely.LineString([(24.0, -23.0), (24.0, 23.0)])
        attributes = {"class": "primary", "oneway": 1, "brunnel": "bridge", "layer": 1}
        lower_attributes = {"class": "minor"}
        outline = shapely.box(-94, -35, 112, 35)
        candidate = SimpleNamespace(
            footprint=outline,
            outline_layer=1,
            carriageways=frozenset(map(id, axes)),
        )

        def ground(xy):
            return np.asarray(xy) @ [0.005, 0.002]

        scene = SimpleNamespace(
            features=[
                *(("transportation", line, attributes) for line in axes),
                ("transportation", lower, lower_attributes),
                ("transportation", outline, {"class": "bridge", "layer": 1}),
            ],
            height=ground,
            road_bridge_context=(approaches, [(lower, lower_attributes)]),
        )
        meshes = assemble(scene, 155.0, viaducts=[candidate])
        [deck] = meshes.bridge_networks
        self.assertEqual(len(deck.anchors), 3)
        self.assertEqual(deck.carriageways, candidate.carriageways)
        port = np.array([node])
        for road in axes:
            distances = np.linspace(0, road.length, 60)
            along = shapely.get_coordinates(
                shapely.line_interpolate_point(road, distances)
            )
            elevation = deck.height(along)
            self.assertTrue(np.isfinite(elevation).all())
            grades = np.diff(elevation) / np.diff(distances)
            self.assertLessEqual(np.max(abs(grades)), 0.10 + 1e-6)
            end = 0 if road.coords[0] == node else -1
            self.assertAlmostEqual(elevation[end], deck.height(port)[0])
        cross = np.array([[24.0, 0.0]])
        self.assertGreaterEqual(
            deck.height(cross)[0] - ground(cross)[0] - SLAB_DEPTH, 4.8
        )

    def test_curved_single_lane_deck_connects_both_ends_above_surface_tram(self):
        start, finish = (-95.0, -8.0), (98.0, 12.0)
        west, east = (-111.0, -8.0), (114.0, 16.0)
        elevated = shapely.LineString([start, (-27, -8), (18, 6), (45, 6), finish])
        tram = shapely.LineString([(0, -42), (0, 42)])
        road = {"class": "secondary", "oneway": 1}
        rail = {"class": "transit", "subclass": "tram"}
        lower = (
            (shapely.LineString([west, start]), road),
            (shapely.LineString([finish, east]), road),
            (tram, rail),
        )

        def ground(xy):
            return np.asarray(xy) @ [0.01, 0.005]

        source = SimpleNamespace(
            features=[
                ("transportation", elevated, road | {"brunnel": "bridge", "layer": 1}),
                *(("transportation", line, tags) for line, tags in lower),
            ],
            height=ground,
            road_bridge_context=(
                {
                    (1, start): BridgeApproach(np.array([start, west]), True, False),
                    (1, finish): BridgeApproach(np.array([finish, east]), False, True),
                },
                lower,
            ),
            street_tram_lines=(tram,),
        )
        meshes = assemble(source, 115.0)
        [deck] = meshes.road_bridges
        self.assertAlmostEqual(deck.width, 3.25)
        centre = deck.sections.mean(axis=1)
        anchors = centre[[0, -1]]
        np.testing.assert_allclose(deck.height(anchors), ground(anchors), atol=1e-6)
        self.assertTrue(all(np.linalg.norm(anchors - (start, finish), axis=1) > 1))
        slope = np.diff(deck.height(centre)) / np.diff(deck.station)
        self.assertLessEqual(np.max(abs(slope)), 0.12 + 1e-6)

        crossing = elevated.intersection(tram)
        xy = shapely.get_coordinates(crossing)
        road_surface = indexed_surface_elevations(meshes["road"])
        self.assertAlmostEqual(road_surface(xy)[0], deck.height(xy)[0])
        verification = np.stack(
            np.meshgrid(
                np.array([-0.5, 0.5]) * RAIL_HEAD_SPACING_M, np.linspace(-7, 7, 81)
            ),
            axis=-1,
        ).reshape(-1, 2)
        rail_z = indexed_surface_elevations(meshes["rail head"])(verification)
        self.assertTrue(np.isfinite(rail_z).all())
        top_z = deck.height(verification)
        under = np.isfinite(top_z)
        self.assertTrue(under.any())
        clearance = top_z[under] - SLAB_DEPTH - rail_z[under]
        self.assertGreaterEqual(clearance.min(), LOWER_CLEARANCE["transit"])
        vertices = deck.top.vertices
        self.assertGreaterEqual((vertices[:, 2] - ground(vertices[:, :2])).min(), -1e-6)
        self.assertIn("bridge deck", meshes)
