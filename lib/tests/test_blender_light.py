"""The agreed Eevee daylight is explicit and does not replace owned local lights."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

import numpy as np
from outshine.rendering.blender_light import configure_daylight


@unittest.skipUnless(
    importlib.util.find_spec("bpy"), "Optional Blender host is unavailable"
)
class BlenderDaylight(unittest.TestCase):
    def setUp(self):
        import bpy

        bpy.ops.wm.read_factory_settings(use_empty=True)
        self.scene = bpy.context.scene
        self.scene.render.engine = (
            "BLENDER_EEVEE" if bpy.app.version >= (5, 0, 0) else "BLENDER_EEVEE_NEXT"
        )

    def test_shared_profile_preserves_owned_area_light(self):
        import bpy

        light = bpy.data.lights.new("owned fill", "AREA")
        light.energy = 900.0
        obj = bpy.data.objects.new("owned fill", light)
        self.scene.collection.objects.link(obj)
        record = configure_daylight(self.scene)
        self.assertEqual(record["profile"], "research-daylight-v2")
        self.assertEqual(light.energy, 900.0)
        self.assertEqual(len([o for o in self.scene.objects if o.type == "LIGHT"]), 2)
        sun = next(
            o for o in self.scene.objects if o.type == "LIGHT" and o.data.type == "SUN"
        )
        np.testing.assert_allclose(sun.rotation_euler, [0.45, -0.65, -0.6], atol=1e-6)
        self.assertEqual(sun.data.energy, 2.5)
        self.assertAlmostEqual(record["sun_angle_radians"], 0.0093084, places=8)
        self.assertAlmostEqual(sun.data.angle, record["sun_angle_radians"], places=8)
        self.assertEqual(self.scene.view_settings.view_transform, "AgX")
        self.assertEqual(self.scene.view_settings.look, "AgX - Medium High Contrast")
        self.assertEqual(self.scene.view_settings.exposure, 1.0)
        background = self.scene.world.node_tree.nodes["Background"]
        np.testing.assert_allclose(
            background.inputs["Color"].default_value[:3], [0.35, 0.45, 0.6], atol=1e-7
        )
        self.assertAlmostEqual(
            background.inputs["Strength"].default_value, 0.35, places=6
        )

    def test_workbench_is_not_silently_presented_as_eevee(self):
        self.scene.render.engine = "BLENDER_WORKBENCH"
        with self.assertRaisesRegex(ValueError, "Eevee"):
            configure_daylight(self.scene)
        self.assertEqual(len(self.scene.objects), 0)

    def test_linear_export_uses_composited_pixels_before_display_exposure(self):
        import bpy
        from outshine.rendering.blender_air import save_linear

        if not hasattr(self.scene, "compositing_node_group"):
            self.skipTest("Requires Blender's compositor node group API")
        configure_daylight(self.scene)
        self.scene.view_settings.exposure = 4.0
        camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
        self.scene.collection.objects.link(camera)
        self.scene.camera = camera
        self.scene.render.resolution_x = self.scene.render.resolution_y = 16
        self.scene.render.resolution_percentage = 100

        light_scale = 8.0
        expected = np.empty((16, 16, 3), dtype=np.float32)
        expected[:8] = (0.5, 0.25, 2.0)
        expected[8:] = (0.125, 0.0625, 0.0)
        rgba = np.ones((16, 16, 4), dtype=np.float32)
        rgba[..., :3] = expected[::-1] * light_scale
        image = bpy.data.images.new("Control", 16, 16, alpha=True, float_buffer=True)
        image.colorspace_settings.name = "Linear Rec.709"
        image.pixels.foreach_set(rgba.ravel())
        tree = bpy.data.node_groups.new("Control", "CompositorNodeTree")
        tree.interface.new_socket(
            name="Image", in_out="OUTPUT", socket_type="NodeSocketColor"
        )
        self.scene.compositing_node_group = tree
        source = tree.nodes.new("CompositorNodeImage")
        source.image = image
        tree.links.new(
            source.outputs["Image"], tree.nodes.new("NodeGroupOutput").inputs["Image"]
        )

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "control.npy"
            save_linear(self.scene, output, light_scale=light_scale)
            rgb = np.load(output, allow_pickle=False)
        self.assertEqual(rgb.dtype, np.float32)
        np.testing.assert_array_equal(rgb, expected)


if __name__ == "__main__":
    unittest.main()
