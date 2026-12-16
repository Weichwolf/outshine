"""Blender retains supplied topology, point/corner normals and UVs through import."""

import importlib.util
import unittest

import numpy as np
from outshine.rendering.blender_mesh import mesh_object
from outshine.terrain.sandstone import PARACAS_YUMAQUE_UNIT, SANDSTONE_RECIPES


@unittest.skipUnless(
    importlib.util.find_spec("bpy"), "Optional Blender host is unavailable"
)
class BlenderMeshes(unittest.TestCase):
    def setUp(self):
        import bpy

        bpy.ops.wm.read_factory_settings(use_empty=True)
        self.surface = bpy.data.materials.new("control")
        self.vertices = np.array(
            [[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [2.0, 3.0, 0.0], [0.0, 3.0, 0.0]]
        )
        self.faces = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.uint32)
        self.normals = np.tile([0.0, 0.0, 1.0], (4, 1))

    def test_supplied_point_normals_uv_and_topology(self):
        uv = self.vertices[:, :2] / [2.0, 3.0]
        obj = mesh_object(
            "control", self.vertices, self.faces, self.normals, self.surface, uv=uv
        )
        positions = np.empty(self.vertices.size, dtype=np.float32)
        obj.data.vertices.foreach_get("co", positions)
        np.testing.assert_array_equal(
            positions.reshape(-1, 3), self.vertices.astype(np.float32)
        )
        indices = np.empty(self.faces.size, dtype=np.int32)
        obj.data.loops.foreach_get("vertex_index", indices)
        np.testing.assert_array_equal(indices.reshape(-1, 3), self.faces)
        actual = np.empty(self.faces.size * 2, dtype=np.float32)
        obj.data.uv_layers.active.data.foreach_get("uv", actual)
        np.testing.assert_array_equal(
            actual.reshape(-1, 2), uv[self.faces].reshape(-1, 2)
        )

    def test_explicit_corner_normals_remain_different(self):
        normals = np.array([[0.0, 0.0, 1.0]] * 3 + [[0.0, 0.6, 0.8]] * 3)
        obj = mesh_object(
            "corners",
            self.vertices,
            self.faces,
            normals,
            self.surface,
            corner_normals=True,
        )
        actual = np.empty(normals.size, dtype=np.float32)
        obj.data.corner_normals.foreach_get("vector", actual)
        np.testing.assert_allclose(actual.reshape(-1, 3), normals, rtol=0, atol=1e-4)

    def test_facade_members_keep_flat_faces_unless_smoothing_is_requested(self):
        import bpy
        from outshine.architecture.buildings.facade_geometry import members
        from outshine.rendering.blender import upload

        vertices, faces = members([[0, 0.06]], [[0.8, 2.3]], -0.01, 0.65)
        for smooth in (False, True):
            mesh = upload(
                "painted iron",
                vertices,
                faces,
                collection=bpy.context.scene.collection,
                smooth=smooth,
                material=self.surface,
            ).data
            alignment = [
                face.normal.dot(mesh.corner_normals[index].vector)
                for face in mesh.polygons
                for index in face.loop_indices
            ]
            if smooth:
                self.assertLess(min(alignment), 0.9)
            else:
                np.testing.assert_allclose(alignment, 1.0, atol=1e-6)

    def test_small_and_instanced_plant_groups_preserve_smooth_leaf_recipes(self):
        from unittest.mock import Mock

        import bpy
        from outshine.rendering.blender import place_woody_plants
        from outshine.vegetation.plants.neoregelia.cruenta import LEAF

        for count in (1, 2048):
            placements = np.tile(np.array([0, 0, 0, 0, 1], dtype="f4"), (count, 1))
            meshes = {LEAF: (self.vertices, self.faces)}
            world = Mock()
            world.woody_plants.return_value = [("test", count, meshes, placements)]
            place_woody_plants(world, 0, bpy.context.scene.collection)
            collection = bpy.data.collections[f"test group {count}"]
            self.assertTrue(collection.objects[0].data.polygons[0].use_smooth)

    def test_bedded_terrain_uses_face_area_to_weight_shared_normals(self):
        import bpy
        from outshine.rendering.blender import upload

        vertices = np.array(
            [[0, 0, 0], [8, 0, 0], [0, 6, 0], [0, -0.04, 0.09]], dtype="f4"
        )
        faces = np.array([[0, 1, 2], [0, 3, 1]], dtype="i4")
        name = SANDSTONE_RECIPES[PARACAS_YUMAQUE_UNIT][1]["sand"]
        obj = upload(
            name,
            vertices,
            faces,
            smooth=True,
            material=self.surface,
            collection=bpy.context.scene.collection,
        )
        expected = np.array([0, 0.72, 48.32])
        expected /= np.linalg.norm(expected)
        for corner in (0, 1, 3, 5):
            np.testing.assert_allclose(
                obj.data.corner_normals[corner].vector, expected, rtol=0, atol=3e-4
            )

    def test_upload_removes_faces_that_collapse_at_blender_precision(self):
        import bpy
        from outshine.rendering.blender import upload

        vertices = np.array(
            [
                [-228, 0, 0],
                [-227, 0, 0],
                [-228, 1, 0],
                [-228 + 1e-6, 0, 0],
                [-226, 0, 0],
            ]
        )
        faces = np.array([[0, 1, 2], [0, 3, 2], [0, 1, 4]])
        for convert in (np.asarray, np.ndarray.tolist):
            with self.subTest(container=convert.__name__):
                obj = upload(
                    "ground",
                    convert(vertices),
                    convert(faces),
                    material=self.surface,
                    collection=bpy.context.scene.collection,
                    ground_blend=np.linspace(0, 1, len(vertices)),
                )
                self.assertEqual(len(obj.data.polygons), 1)
                self.assertEqual(len(obj.data.vertices), 3)
                self.assertEqual(tuple(obj.data.polygons[0].vertices), (0, 1, 2))
                blend = obj.data.attributes["ground blend"].data
                np.testing.assert_allclose(
                    [item.value for item in blend], [0, 0.25, 0.5]
                )

    def test_invalid_domains_and_indices_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "point/corner"):
            mesh_object(
                "bad",
                self.vertices,
                self.faces,
                self.normals,
                self.surface,
                corner_normals=True,
            )
        with self.assertRaisesRegex(ValueError, "UVs"):
            mesh_object(
                "bad",
                self.vertices,
                self.faces,
                self.normals,
                self.surface,
                uv=np.zeros((3, 2)),
            )
        with self.assertRaisesRegex(ValueError, "indices"):
            mesh_object(
                "bad", self.vertices, self.faces + 100, self.normals, self.surface
            )


if __name__ == "__main__":
    unittest.main()
