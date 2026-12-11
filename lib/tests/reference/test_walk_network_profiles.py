import unittest
from time import monotonic
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_deck_connection import (
    RoadSpanLayout,
    fit_prepared_road_span,
    prepare_road_span,
)
from outshine.architecture.transport.walk_network_profiles import (
    fit_walk_network,
    fit_walk_network_opening,
    prepare_walk_network,
)
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.lattice import terrain_grid
from outshine.world.geometry_products import (
    LocalGeometry,
    RoadBridgeSurface,
    SupportProducts,
)
from outshine.world.road_walk_passages import keeps_passage


def _flat(xy):
    return np.zeros(len(xy))


class WalkNetworkProfileTest(unittest.TestCase):
    def setUp(self):
        self.pavement = shapely.box(-30, -1, 30, 1).union(shapely.box(-1, 0, 1, 24))
        self.roof = shapely.box(-3, -3, 3, 3)
        self.deck = patch_mesh(
            self.roof, lambda xy: 2.8 + 0.03 * xy[:, 0], np.zeros(2), 1.0
        )
        self.ports = shapely.MultiLineString(
            [((-30, -1), (-30, 1)), ((30, -1), (30, 1)), ((-1, 24), (1, 24))]
        )

    def test_three_connected_arms_share_clearance_and_ground_contacts(self):
        crossing = self.pavement.intersection(self.roof)
        network = fit_walk_network(
            self.pavement,
            self.ports,
            _flat,
            self.deck,
            crossing,
            3.73,
            1.0,
            monotonic() + 4,
        )
        self.assertIsNotNone(network)
        mesh = network.surface.mesh
        points, floor, deck = surface_overlay(mesh, self.deck, crossing)
        self.assertGreater(len(points), 0)
        headroom = face_height(self.deck, deck, points) - face_height(
            mesh, floor, points
        )
        self.assertGreaterEqual(float(headroom.min()), 3.73 - 1e-6)
        slopes = _face_gradients(
            mesh.vertices[:, :2], mesh.triangles, mesh.vertices[:, 2]
        )
        self.assertLessEqual(
            float(np.linalg.norm(slopes, axis=1).max()), MAXIMUM_GRADE + 1e-7
        )
        self.assertTrue(
            np.allclose(
                network.surface.partition_heights([[-30, 0], [30, 0], [0, 24]]), 0
            )
        )
        road = SimpleNamespace(
            lower_walk_network=network, top=self.deck, footprint=self.roof
        )
        surfaces = MeshBuffers()
        surfaces.add("sidewalk", mesh.vertices, mesh.triangles)
        soffit = self.deck.vertices - [0, 0, 1]
        roof_faces = self.deck.triangles[:, ::-1]
        surfaces.add("bridge deck", soffit, roof_faces)
        world = LocalGeometry(
            surfaces,
            support=SupportProducts(
                ground_pavement_faces={"sidewalk": (slice(len(mesh.triangles)),)}
            ),
            road_bridge_surfaces=(
                RoadBridgeSurface(road, {"bridge deck": slice(len(roof_faces))}, ()),
            ),
        )
        self.assertTrue(keeps_passage(world, road))
        surfaces["bridge deck"] = soffit - [0, 0, 0.15], roof_faces
        self.assertFalse(keeps_passage(world, road))
        surfaces["bridge deck"] = soffit, roof_faces
        world.support.ground_pavement_faces["sidewalk"] = (slice(1),)
        self.assertFalse(keeps_passage(world, road))

    def test_rejects_insufficient_length_between_fixed_ports(self):
        pavement = shapely.box(-7, -1, 7, 1)
        ports = shapely.MultiLineString([((-7, -1), (-7, 1)), ((7, -1), (7, 1))])
        self.assertIsNone(
            fit_walk_network(
                pavement,
                ports,
                _flat,
                self.deck,
                pavement.intersection(self.roof),
                3.73,
                1.0,
                monotonic() + 4,
            )
        )

    def test_coupled_road_can_lift_while_both_routes_keep_their_ports(self):
        roadway = shapely.box(-3, -23, 3, 23)
        walkway = shapely.box(-7, -1, 7, 1)
        road_ports = shapely.MultiLineString(
            [((-3, -23), (3, -23)), ((-3, 23), (3, 23))]
        )
        walk_ports = shapely.MultiLineString([((-7, -1), (-7, 1)), ((7, -1), (7, 1))])
        deadline = monotonic() + 4
        road = prepare_walk_network(
            roadway, road_ports, lambda xy: _flat(xy) + 2.8, 1.0, deadline
        )
        walk = prepare_walk_network(walkway, walk_ports, _flat, 1.0, deadline)
        area = roadway.intersection(walkway)
        self.assertIsNone(
            fit_walk_network(
                walkway,
                walk_ports,
                _flat,
                road.problem.surface,
                area,
                3.73,
                1.0,
                deadline,
            )
        )

        fitted, passage = fit_walk_network_opening(
            road.problem, walk, area, 3.73, deadline
        )
        self.assertTrue(road.problem.validate(fitted.vertices[:, 2], 0.0))
        self.assertTrue(walk.problem.validate(passage.surface.mesh.vertices[:, 2], 0.0))
        self.assertGreater(float(fitted.vertices[:, 2].max()), 2.8 + 0.5)
        points, lower, upper = surface_overlay(passage.surface.mesh, fitted, area)
        gap = face_height(fitted, upper, points) - face_height(
            passage.surface.mesh, lower, points
        )
        self.assertGreaterEqual(float(gap.min()), 3.73 - 2e-6)

    def test_departure_span_solves_with_the_walk_below_it(self):
        def road_height(xy):
            return _flat(xy) + 2.8

        source = SimpleNamespace(height=road_height, optimize_bridge_surfaces=False)
        ground = BridgeGround(source, *terrain_grid(source, 40))
        roadway = shapely.box(-3, -23, 3, 23)
        axis = shapely.LineString([(0, -23), (0, 23)])
        road_ports = tuple(shapely.LineString([(-3, y), (3, y)]) for y in (-23, 23))
        layout = RoadSpanLayout((axis,), roadway, road_ports, (), roadway)
        span = prepare_road_span(
            layout,
            {"class": "secondary"},
            ground,
            road_height,
            cut_depth_m=1.0,
            occupied=shapely.Polygon(),
        )
        walkway = shapely.box(-7, -1, 7, 1)
        walk_ports = shapely.MultiLineString([((-7, -1), (-7, 1)), ((7, -1), (7, 1))])
        deadline = monotonic() + 4
        walk = prepare_walk_network(walkway, walk_ports, _flat, 1.0, deadline)
        independent = fit_prepared_road_span(span, 1, ground, deadline=deadline).road
        self.assertIsNone(
            fit_walk_network(
                walkway,
                walk_ports,
                _flat,
                independent.top,
                roadway.intersection(walkway),
                3.73,
                1.0,
                deadline,
            )
        )

        connection = fit_prepared_road_span(
            span, 1, ground, deadline=deadline, walk_opening=(walk, 3.73)
        )
        self.assertIsNotNone(connection)
        road = connection.road
        tread = road.lower_walk_network.surface.mesh
        points, lower, upper = surface_overlay(
            tread, road.top, roadway.intersection(walkway)
        )
        gap = face_height(road.top, upper, points) - face_height(tread, lower, points)
        self.assertGreaterEqual(float(gap.min()), 3.73 - 2e-6)
        np.testing.assert_allclose(road.height([[0, -23], [0, 23]]), [2.8, 2.8])
