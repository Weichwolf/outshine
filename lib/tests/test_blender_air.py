"""A window backed by a room must not acquire kilometres of atmospheric haze."""

import importlib.util
import unittest
from types import SimpleNamespace

import numpy as np


@unittest.skipUnless(importlib.util.find_spec("bpy"), "Requires Blender")
class WindowAirlight(unittest.TestCase):
    def test_glazing_against_an_opaque_room_and_distant_landscape(self):
        import bpy
        from outshine.materials.glazing import WINDOW_GLAZING
        from outshine.rendering.blender import surface_material
        from outshine.rendering.blender_air import (
            aerial_rays,
            air_distance_km,
            capture_linear,
        )

        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.world = bpy.data.worlds.new("Sky")
        bpy.ops.object.camera_add(location=(0, 0, 4), rotation=(np.pi / 2, 0, 0))
        scene.camera = bpy.context.object
        camera = scene.camera.data
        camera.clip_end = 240_000
        size = 96
        scene.render.resolution_percentage = 100
        scene.render.resolution_x = scene.render.resolution_y = size
        scene.render.engine = "CYCLES"
        scene.cycles.samples = 16
        scene.cycles.use_denoising = False
        for depth, span, material in [
            (4, 2, WINDOW_GLAZING),
            (7, 3, "wall"),
            (1000, 2000, "wall"),
        ]:
            bpy.ops.mesh.primitive_plane_add(
                size=span, location=(0, depth, 4), rotation=(np.pi / 2, 0, 0)
            )
            bpy.context.object.data.materials.append(surface_material(material))

        layer = scene.view_layers[0]
        layer.use_pass_mist = layer.use_pass_z = True
        mist = scene.world.mist_settings
        mist.start, mist.depth, mist.falloff = 0, camera.clip_end, "LINEAR"
        tree = bpy.data.node_groups.new("Air distance", "CompositorNodeTree")
        tree.interface.new_socket(
            name="Image", in_out="OUTPUT", socket_type="NodeSocketColor"
        )
        scene.compositing_node_group = tree
        surface = tree.nodes.new("CompositorNodeRLayers")
        world = SimpleNamespace(
            focal=size * camera.lens / camera.sensor_width,
            look=np.array([0.0, 1.0, 0.0]),
        )
        _, ray = aerial_rays(tree, scene, world)
        path = air_distance_km(tree, surface, mist.depth, ray, cycles=True)
        tree.links.new(path, tree.nodes.new("NodeGroupOutput").inputs["Image"])
        image = capture_linear(scene, "air-distance", composite=True)
        km = np.asarray(image.pixels[:]).reshape(size, size, 4)[:, :, 0]
        self.assertLess(km[24:72, 24:72].max(), 0.008)
        self.assertGreater(km[:6, :6].min(), 0.95)
