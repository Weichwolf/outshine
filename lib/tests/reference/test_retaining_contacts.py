import unittest

import numpy as np
import shapely
from outshine.architecture.transport.retaining_contacts import (
    pavement_retaining_contacts,
)
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers, vertical_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.wall_ground import WallGround


def strip(stations, heights, half_width):
    xy = np.c_[
        np.repeat(stations, 2), np.tile([-half_width, half_width], len(stations))
    ]
    offsets = 2 * np.arange(len(stations) - 1)
    faces = np.vstack((offsets[:, None] + [0, 2, 1], offsets[:, None] + [1, 2, 3]))
    return Mesh(np.c_[xy, np.repeat(heights, 2)], faces)


class RetainingContactTest(unittest.TestCase):
    def test_contact_range_includes_nearby_faces_along_a_pavement_edge(self):
        first = strip([0, 1], [0.0, 0.1], 1)
        last = strip([1, 2], [0.1, 0.2], 1)
        edge = shapely.LineString([(0, 1), (2, 1)])

        def ground(gap):
            return WallGround.from_triangles(
                np.concatenate(
                    (
                        first.vertices[first.triangles],
                        last.vertices[last.triangles] - [0, gap, 0],
                    )
                )
            )

        np.testing.assert_allclose(
            ground(CONTACT_TOLERANCE_M / 2).height_range(edge), (0.0, 0.2)
        )
        self.assertIsNone(ground(2 * CONTACT_TOLERANCE_M).height_range(edge))

    def test_wall_seats_on_exterior_ground_at_a_discontinuous_contact(self):
        pavement = strip([-4, 4], [0.8, 0.8], 1)
        inside = strip([-5, 5], [0.4, 0.4], 1)
        lower = strip([-5, 5], [-0.2, -0.2], 1)
        ground = Mesh(
            np.vstack((inside.vertices, lower.vertices + [0, -2, 0])),
            np.vstack((inside.triangles, lower.triangles + len(inside.vertices))),
        )
        side = shapely.box(-3, -1.5, 3, -0.5)
        edges, heights = pavement_retaining_contacts(pavement, ground, side)
        np.testing.assert_allclose(edges[:, :, 2], 0.8)
        np.testing.assert_allclose(heights, -0.2)
        self.assertIsNone(pavement_retaining_contacts(pavement, inside, side))

    def test_faces_follow_ground_breaks_and_keep_opening_clear(self):
        pavement = strip([-4, 4], [0.5, 0.5], 1)
        ground = strip([-5, 0, 5], [-0.5, 0.25, 2.0], 3)
        opening = shapely.box(-1.4, -1.5, -0.7, -0.5)
        permitted = shapely.box(-3, -1.5, 3, -0.5).difference(opening)
        segments, native = pavement_retaining_contacts(pavement, ground, permitted)
        lines = shapely.linestrings(segments[:, :, :2])
        np.testing.assert_allclose(segments[:, :, 1], -1.0)
        self.assertAlmostEqual(
            shapely.length(shapely.intersection(lines, opening)).sum(), 0.0
        )
        self.assertAlmostEqual(shapely.length(lines).sum(), 5.3)
        self.assertTrue(np.any(np.isclose(segments[:, :, 0], 0.0)))
        difference = segments[:, :, 2] - native
        self.assertGreaterEqual((difference[:, 0] * difference[:, 1]).min(), 0.0)
        self.assertLess(difference.min(), 0.0)
        self.assertGreater(difference.max(), 0.0)
        meshes = MeshBuffers()
        vertical_faces(meshes, "retaining wall", segments, native)
        vertices, faces = meshes["retaining wall"]
        triangles = np.asarray(vertices)[faces]
        area = np.linalg.norm(
            np.cross(
                triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
            ),
            axis=1,
        )
        self.assertTrue((area > 0).all())

    def test_wall_cannot_span_a_gap_in_the_native_support(self):
        pavement = strip([-4, 4], [1, 1], 1)
        first = strip([-5, -1], [0, 0], 3)
        last = strip([1, 5], [0, 0], 3)
        gap = Mesh(
            np.concatenate((first.vertices, last.vertices)),
            np.concatenate((first.triangles, last.triangles + len(first.vertices))),
        )
        self.assertIsNone(
            pavement_retaining_contacts(pavement, gap, shapely.box(-3, -1.5, 3, -0.5))
        )
