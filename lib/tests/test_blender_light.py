"""The agreed Eevee daylight is explicit and does not replace owned local lights."""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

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

    def test_cycles_window_sheet_has_two_air_facing_sides(self):
        import bpy
        from mathutils import Vector
        from outshine.materials.glazing import WINDOW_GLAZING
        from outshine.rendering.blender import surface_material
        from outshine.rendering.blender_air import capture_linear

        scene = self.scene
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 1
        scene.cycles.use_denoising = False
        scene.render.resolution_x = scene.render.resolution_y = 8
        scene.render.resolution_percentage = 100
        bpy.ops.mesh.primitive_plane_add(size=20)
        material = surface_material(WINDOW_GLAZING)
        bpy.context.object.data.materials.append(material)
        tree = material.node_tree
        mix = next(node for node in tree.nodes if node.type == "MIX_SHADER")
        coefficient = mix.inputs[0].links[0].from_socket
        emission = tree.nodes.new("ShaderNodeEmission")
        tree.links.new(coefficient, emission.inputs[0])
        tree.links.new(emission.outputs[0], tree.nodes["Material Output"].inputs[0])
        camera = bpy.data.cameras.new("Window probe")
        camera.type = "ORTHO"
        camera.ortho_scale = 0.02
        scene.camera = bpy.data.objects.new("Window probe", camera)
        scene.collection.objects.link(scene.camera)
        for side in (-1, 1):
            scene.camera.location = (np.sqrt(0.75), 0, side * 0.5)
            scene.camera.rotation_euler = (
                (-Vector(scene.camera.location)).to_track_quat("-Z", "Y").to_euler()
            )
            image = capture_linear(scene, "Window reflectance at sixty degrees")
            red = np.asarray(image.pixels[:]).reshape(8, 8, 4)[4, 4, 0]
            bpy.data.images.remove(image)
            self.assertAlmostEqual(red, 0.16931, delta=0.001)

    def test_linear_export_uses_composited_pixels_before_display_exposure(self):
        import bpy
        from outshine.rendering.blender import apply_daylight_response
        from outshine.rendering.blender_air import save_linear
        from outshine.rendering.display import daylight_rgb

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
        expected[12:] = (2**-10, 2**-9, 2**-11)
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
            apply_daylight_response(tree, 1., 0.75)
            save_linear(self.scene, output, light_scale=light_scale)
            displayed = np.load(output, allow_pickle=False)
        self.assertEqual(rgb.dtype, np.float32)
        np.testing.assert_array_equal(rgb, expected)
        np.testing.assert_allclose(displayed, daylight_rgb(expected, 4., 0.75), rtol=0.002)

    def test_linear_replay_keeps_legacy_and_night_views_unchanged(self):
        from outshine.rendering.blender import display_linear
        from outshine.rendering.render_metadata import PNG_KEYWORD, record_render
        from PIL import Image

        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            paths = []
            for name, sun in (("legacy", {}), ("night", {"sun_up": -0.1}), ("day", {"sun_up": 0.6})):
                path = folder / (name + ".npy")
                np.save(path, np.full((8, 8, 3), 0.002, dtype="f4"))
                camera = {"exposure_ev": 0.25, **sun}
                record_render(path, {"resolved": {"camera": camera}}, linear=True)
                paths.append(path)
            display_linear(paths, folder)
            views = []
            for path in paths:
                with Image.open(path.with_suffix(".png")) as image:
                    views.append(np.array(image))
                    display = json.loads(image.text[PNG_KEYWORD])["display"]
                    self.assertEqual("daylight_response" in display, path.stem == "day")
            np.testing.assert_array_equal(views[0], views[1])
            self.assertTrue((views[2] > views[1]).all())

    def test_cycles_clouds_transmit_solar_rays_at_the_receiver(self):
        import bpy
        from mathutils import Vector
        from outshine.rendering.blender_air import capture_linear
        from outshine.rendering.blender_cloud import add_cycles_cloud_shadows

        scene = self.scene
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 12
        scene.cycles.use_adaptive_sampling = False
        scene.render.resolution_x, scene.render.resolution_y = 80, 60
        scene.render.resolution_percentage = 100
        scene.render.threads_mode = "FIXED"
        scene.render.threads = 4
        scene.world = bpy.data.worlds.new("Black test environment")
        scene.world.use_nodes = True
        scene.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.0

        beam = Vector((0.26, 0, 0.96)).normalized()

        def sun(name, direction):
            light = bpy.data.lights.new(name, "SUN")
            light.angle = 0.009
            light.energy = 1.0
            lamp = bpy.data.objects.new(name, light)
            scene.collection.objects.link(lamp)
            lamp.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
            return light

        solar = sun("Solar probe", beam)
        other = sun("Off-axis probe", Vector((0, 0.4, 0.9165)).normalized())
        other.energy = 0.0
        material = bpy.data.materials.new("Diffuse target")
        material.use_nodes = True
        material.node_tree.nodes.clear()
        nodes = material.node_tree.nodes
        diffuse = nodes.new("ShaderNodeBsdfDiffuse")
        diffuse.inputs["Color"].default_value = (0.6, 0.6, 0.6, 1)
        material.node_tree.links.new(diffuse.outputs[0], nodes.new("ShaderNodeOutputMaterial").inputs[0])
        bpy.ops.mesh.primitive_plane_add(size=80000)
        ground = bpy.context.object
        ground.data.materials.append(material)
        camera = bpy.data.cameras.new("Nadir")
        camera.type = "ORTHO"
        camera.ortho_scale = 32000
        camera.clip_end = 60000
        scene.camera = bpy.data.objects.new("Nadir", camera)
        scene.collection.objects.link(scene.camera)
        scene.camera.location.z = 22000

        profile = SimpleNamespace(
            sun_map_origin=lambda *_: np.zeros(3), shadow_bounds=lambda _: ((500., 1000.),),
        )
        world = SimpleNamespace(
            frame=SimpleNamespace(datum=0.), eye=np.zeros(3), clouds=profile,
            solar_disk=SimpleNamespace(beam_direction=beam),
            celestial=SimpleNamespace(sun=SimpleNamespace(angular_radius_rad=0.0045)),
        )

        def capture(name):
            image = capture_linear(scene, name)
            pixels = np.empty(len(image.pixels), "f4")
            image.pixels.foreach_get(pixels)
            bpy.data.images.remove(image)
            red = pixels.reshape(60, 80, 4)[22:37, :, 0]
            return np.array([red[:, 12:25].mean(), red[:, 55:68].mean()])

        clear = capture("Clear solar probe")
        solar.energy, other.energy = 0, 1
        clear_other = capture("Clear off-axis probe")
        solar.energy, other.energy = 1, 0
        transmission = np.full((32, 32), 0.23, "f4")
        transmission[:, 16:] = 0.77
        collection = bpy.data.collections.new("Cloud sheets")
        scene.collection.children.link(collection)
        add_cycles_cloud_shadows(scene, collection, world, transmission)
        expected = np.array([0.23, 0.77])
        np.testing.assert_allclose(capture("Cloud probe") / clear, expected, atol=0.008)
        solar.energy, other.energy = 0, 1
        np.testing.assert_allclose(capture("Cloud off-axis probe") / clear_other, 1, atol=0.008)
        solar.energy, other.energy = 1, 0
        ground.location.z = 1200
        np.testing.assert_allclose(capture("Above cloud probe") / clear, 1, atol=0.008)

        for sheet in tuple(collection.objects):
            bpy.data.objects.remove(sheet, do_unlink=True)
        profile.shadow_bounds = lambda _: ((500., 1000.), (1500., 2100.))
        stacked = np.stack((transmission, np.full_like(transmission, 0.49)), axis=-1)
        add_cycles_cloud_shadows(scene, collection, world, stacked)
        ground.location.z = 0
        np.testing.assert_allclose(capture("Below both cloud bands") / clear, expected * 0.49, atol=0.008)
        ground.location.z = 750
        np.testing.assert_allclose(capture("Inside lower cloud band") / clear, expected**0.5 * 0.49, atol=0.008)
        ground.location.z = 1200
        np.testing.assert_allclose(capture("Between cloud bands") / clear, 0.49, atol=0.008)


if __name__ == "__main__":
    unittest.main()
