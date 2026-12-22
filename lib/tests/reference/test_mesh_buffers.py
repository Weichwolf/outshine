import unittest
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.mesh_buffers import (
    GrowingMeshBuffers,
    MeshBuffers,
    cap_coordinates,
    face_polygons,
)
from outshine.geometry.normals import (
    _weld_groups,
    face_vectors,
    vertex_normals,
    welded_vertex_normals,
)


class MeshBufferTests(unittest.TestCase):
    def test_face_polygons_preserve_strided_coordinates_and_ring_order(self):
        rng = np.random.default_rng(579)
        for corners in (3, 4):
            for dtype in (np.float32, np.float64):
                xy = rng.normal(size=(513, corners, 3)).astype(dtype)[..., :2]
                xy[0, -1] = xy[0, 0]
                xy[1] = xy[1, 0]
                for batch in (xy[:0], xy[:511], xy):
                    expected = shapely.to_wkb(shapely.polygons(batch))
                    np.testing.assert_array_equal(shapely.to_wkb(face_polygons(batch)), expected)

    def test_face_vectors_keep_strided_bed_positions_and_partial_blocks(self):
        rng = np.random.default_rng(345)
        faces = rng.integers(0, 5000, (16385, 3), dtype=np.int32)
        for dtype in (np.float32, np.float64):
            bed = rng.normal(size=(5000, 4)).astype(dtype)
            original = bed.copy()
            vertices = bed[:, :3]
            a, b, c = vertices[faces].transpose(1, 0, 2)
            expected = np.cross(b - a, c - a)
            np.testing.assert_array_equal(face_vectors(vertices, faces), expected, strict=True)
            np.testing.assert_array_equal(bed, original, strict=True)

    def test_shared_normals_keep_component_sums_in_corner_order(self):
        rng = np.random.default_rng(249)
        faces = rng.integers(0, 50, (150, 3))
        used = np.arange(51) % 2 == 0
        for dtype in (np.float32, np.float64):
            vertices = rng.normal(size=(51, 3)).astype(dtype)
            a, b, c = vertices[faces].transpose(1, 0, 2)
            area = np.cross(b - a, c - a)
            expected = np.zeros_like(vertices)
            for corner in faces.T:
                np.add.at(expected, corner, area)
            expected /= np.maximum(1e-15, np.linalg.norm(expected, axis=1, keepdims=True))
            np.testing.assert_array_equal(vertex_normals(vertices, faces), expected, strict=True)
            np.testing.assert_array_equal(
                vertex_normals(vertices, faces, used=used), expected[used], strict=True,
            )

    def test_welded_normals_keep_first_position_across_draws(self):
        rng = np.random.default_rng(916)
        vertices = rng.integers(-1000000, 1000000, (6000, 3)) * 1e-5
        corners = rng.integers(0, len(vertices), (8000, 3))
        copied = rng.integers(0, len(vertices), 4200)
        shifted = vertices[copied] + rng.uniform(-4e-6, 4e-6, (len(copied), 3))
        extra = rng.integers(0, len(copied), (6100, 3))
        reference = vertex_normals(vertices, np.vstack((corners, copied[extra]))).astype("f4")
        with patch("outshine.geometry.normals.ordered_rows", side_effect=AssertionError):
            a, b = welded_vertex_normals([(vertices, corners), (shifted, extra)], tolerance=1e-5)
        np.testing.assert_array_equal(a, reference, strict=True)
        np.testing.assert_array_equal(b, reference[copied], strict=True)

    def test_weld_distinguishes_hash_collisions_and_stacked_positions(self):
        keys = np.zeros((10000, 3), dtype=np.int64)
        # Exchanging the two multipliers makes the XOR cancel at a second point.
        keys[1::3] = (19349663, 73856093, 0)
        keys[2::3] = (0, 0, -1)
        first, groups = _weld_groups(keys)
        np.testing.assert_array_equal(first[groups], np.arange(len(keys)) % 3)

    def test_weld_unique_rows_retains_mesh_order(self):
        keys = np.zeros((10000, 3), dtype=np.int64)
        keys[:, 0] = np.arange(len(keys))[::-1]
        first, groups = _weld_groups(keys)
        np.testing.assert_array_equal(keys[first], keys)
        np.testing.assert_array_equal(groups, np.arange(len(keys)))

    def test_cap_keeps_triangle_order_across_sections_and_holes(self):
        empty = shapely.Polygon()
        self.assertEqual(cap_coordinates(empty).shape, (0, 2))
        pieces = [
            shapely.box(0, 0, 4, 5).difference(shapely.box(1, 1, 2, 3)),
            empty, shapely.box(4, 0, 6, 5),
        ]
        triangles = shapely.get_parts(shapely.constrained_delaunay_triangles(pieces))
        expected = [t.exterior.coords[:3] for t in shapely.orient_polygons(triangles)]
        np.testing.assert_array_equal(cap_coordinates(pieces), np.reshape(expected, (-1, 2)))

    def test_growing_meshes_keep_only_live_rows_across_replacement_and_pack(self):
        plain, growing = MeshBuffers(), GrowingMeshBuffers()
        rng = np.random.default_rng(831)
        saved = []
        for step in range(60):
            material = ("wall", "deck")[step % 2]
            size = 3 + step
            vertices = rng.normal(size=(size, 3)).astype(np.float32)
            faces = rng.integers(0, size, size=(size // 2, 3), dtype=np.int32)
            for meshes in (plain, growing):
                if step < 2:
                    meshes.add(material, [], [])
                if step == 18:
                    # Replace the current mesh with a shorter cut of the same material.
                    meshes[material] = vertices[:3].copy(), np.array([[0, 1, 2]])
                if step == 27:
                    meshes[material] = vertices.tolist(), faces.tolist()
                if step == 55:
                    meshes.pack()
                meshes.add(material, vertices, faces)
            vertices[:] = -10
            faces[:] = 0
            for actual, expected in zip(growing[material], plain[material], strict=True):
                np.testing.assert_array_equal(actual, np.asarray(expected), strict=True)
                saved.append((actual, actual.copy()))
        for rows, original in saved:
            np.testing.assert_array_equal(rows, original, strict=True)

    def test_pack_releases_unused_capacity(self):
        meshes = GrowingMeshBuffers()
        for _ in range(11):
            meshes.add("frame", np.eye(3), [[0, 1, 2]])
        meshes.pack()
        for rows in meshes["frame"]:
            if rows.base is not None:
                self.assertEqual(rows.nbytes, rows.base.nbytes)

    def test_packing_preserves_indices_and_late_appends(self):
        vertices = np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0]])
        faces = np.array([[0, 1, 2]])
        plain, packed = MeshBuffers(), MeshBuffers()
        for meshes in (plain, packed):
            meshes.add("deck", vertices, faces)
            meshes.add("empty", [], [])
        packed.pack()
        earlier_vertices, earlier_faces = packed["deck"]
        for meshes in (plain, packed):
            meshes.add("deck", vertices + [0, 0, 1], faces)
            meshes.add("empty", vertices, faces)
            meshes.add("deck", [], [])
        for material in plain:
            for actual, expected in zip(packed[material], plain[material], strict=True):
                self.assertIsInstance(actual, np.ndarray)
                np.testing.assert_array_equal(actual, expected)
        np.testing.assert_array_equal(earlier_vertices, vertices)
        np.testing.assert_array_equal(earlier_faces, faces)
