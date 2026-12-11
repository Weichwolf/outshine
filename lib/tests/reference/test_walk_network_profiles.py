import unittest
from time import monotonic
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.walk_network_profiles import fit_walk_network
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.world.geometry_products import LocalGeometry, SupportProducts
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
        world = LocalGeometry(
            surfaces,
            support=SupportProducts(
                ground_pavement_faces={"sidewalk": (slice(len(mesh.triangles)),)}
            ),
        )
        self.assertTrue(keeps_passage(world, road))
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
