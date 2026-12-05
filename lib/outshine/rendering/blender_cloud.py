"""Spatial cloud transmission in the Cycles and EEVEE references."""

from contextlib import contextmanager
from math import cos

import bpy
import numpy as np

from outshine.rendering.blender_air import (
    attenuate_colour,
    capture_without_sun,
    math_node,
    visibility_depth,
)
from outshine.weather.air_profile import EARTH_RADIUS_KM
from outshine.weather.cloud_profile import SUN_MAP_RADIUS_KM
from outshine.world.view import CAMERA_CLIP_FAR_M

SUN_MAP_SCALE = 1e-3 / (2 * SUN_MAP_RADIUS_KM)
CLOUD_SHADOW_SLICES = 4


def cloud_transmission_image(transmission):
    height, width = transmission.shape[:2]
    image = bpy.data.images.new("Cloud transmission", width, height, float_buffer=True)
    image.colorspace_settings.name = "Non-Color"
    pixels = np.ones((height, width, 4), dtype="f4")
    if transmission.ndim == 2:
        pixels[..., :3] = transmission[..., None]
    else:
        pixels[..., :transmission.shape[-1]] = transmission
    image.pixels.foreach_set(pixels.ravel())
    return image


def cycles_shadow_material(image, channel, exponent, beam, half_angle):
    material = bpy.data.materials.new(f"Sun through cloud band {channel + 1}")
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.extension = "EXTEND"
    texture.interpolation = "Linear"
    colour = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(texture.outputs["Color"], colour.inputs["Color"])
    transmission = colour.outputs[channel]
    if exponent < 1:
        transmission = math_node(tree, "POWER", transmission, exponent)

    direction = tree.nodes.new("ShaderNodeNewGeometry").outputs["Incoming"]
    alignment = tree.nodes.new("ShaderNodeVectorMath")
    alignment.operation = "DOT_PRODUCT"
    tree.links.new(direction, alignment.inputs[0])
    alignment.inputs[1].default_value = beam
    solar_ray = math_node(
        tree, "GREATER_THAN", math_node(tree, "ABSOLUTE", alignment.outputs["Value"]),
        cos(1.1 * half_angle),
    )
    # Other shadow rays pass through with unit transmission.
    value = math_node(
        tree, "MULTIPLY_ADD", solar_ray, math_node(tree, "SUBTRACT", transmission, 1), 1
    )
    transparent = tree.nodes.new("ShaderNodeBsdfTransparent")
    tree.links.new(value, transparent.inputs["Color"])
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    tree.links.new(transparent.outputs[0], output.inputs["Surface"])
    return material


def add_cycles_cloud_shadows(scene, collection, world, transmission):
    """Trace the sun through the same per-band transmission used by GLSL."""
    origin = world.clouds.sun_map_origin(world.eye, world.frame.datum)
    beam = np.asarray(world.solar_disk.beam_direction)
    drift = beam[:2] / beam[2]
    radius = CAMERA_CLIP_FAR_M * np.sqrt(1 + drift**2)
    offsets = np.array(((-1, -1), (1, -1), (1, 1), (-1, 1))) * radius
    uv = offsets * SUN_MAP_SCALE + 0.5
    bounds = world.clouds.shadow_bounds(world.frame.datum)
    # A single band retains the full-depth convention below its top. Split the
    # optical depth of stacked bands to model receivers at intermediate heights.
    slices = 1 if len(bounds) == 1 else CLOUD_SHADOW_SLICES
    image = cloud_transmission_image(transmission)
    for band, (bottom, top) in enumerate(bounds):
        material = cycles_shadow_material(
            image, band, 1 / slices, beam, world.celestial.sun.angular_radius_rad,
        )
        heights = (top,) if slices == 1 else bottom + (np.arange(slices) + 0.5) * (top - bottom) / slices
        for height in heights:
            centre = origin[:2] + (height - origin[2]) * drift
            points = np.column_stack((offsets + centre, np.full(4, height)))
            mesh = bpy.data.meshes.new("Cloud shadow sheet")
            mesh.from_pydata(points, [], [(0, 1, 2, 3)])
            mesh.uv_layers.new().uv.foreach_set("vector", uv.ravel())
            mesh.materials.append(material)
            obj = bpy.data.objects.new("Cloud shadow sheet", mesh)
            collection.objects.link(obj)
            for name in ("camera", "diffuse", "glossy", "transmission", "volume_scatter"):
                setattr(obj, f"visible_{name}", False)
    scene.cycles.transparent_max_bounces += slices * len(bounds)


class CloudLighting:
    def __init__(self, world, sun, transmission):
        self.world = world
        self.sun = sun
        self.image = cloud_transmission_image(transmission)

    def capture_ambient(self, scene):
        return capture_without_sun(scene, self.sun, "cloud-ambient")

    def mix(self, tree, surface, *, ambient):
        world = self.world
        origin = world.clouds.sun_map_origin(world.eye, world.frame.datum)
        beam = np.asarray(world.solar_disk.beam_direction)
        direction = beam[:2] / max(beam[2], 0.01)
        scale = SUN_MAP_SCALE

        position = tree.nodes.new("ShaderNodeSeparateXYZ")
        tree.links.new(surface.outputs["Position"], position.inputs[0])
        height = math_node(tree, "SUBTRACT", position.outputs["Z"], origin[2])
        uv = tree.nodes.new("ShaderNodeCombineXYZ")
        uv.inputs["Z"].default_value = 1
        for i, axis in enumerate(("X", "Y")):
            drift = math_node(tree, "MULTIPLY", height, direction[i])
            projected = math_node(tree, "SUBTRACT", position.outputs[axis], drift)
            mapped = math_node(
                tree, "MULTIPLY_ADD", projected, scale, 0.5 - origin[i] * scale
            )
            margin = 0.5 / self.image.size[i]
            inner = math_node(tree, "MAXIMUM", mapped, margin)
            clamped = math_node(tree, "MINIMUM", inner, 1 - margin)
            tree.links.new(clamped, uv.inputs[axis])

        texture = tree.nodes.new("CompositorNodeImage")
        texture.image = self.image
        lookup = tree.nodes.new("CompositorNodeMapUV")
        tree.links.new(texture.outputs["Image"], lookup.inputs["Image"])
        tree.links.new(uv.outputs["Vector"], lookup.inputs["UV"])
        bounds = world.clouds.shadow_bounds(world.frame.datum)
        if len(bounds) == 1:
            above = math_node(tree, "GREATER_THAN", position.outputs["Z"], bounds[0][1])
            transmission = math_node(tree, "MAXIMUM", lookup.outputs["Image"], above)
        else:
            channels = tree.nodes.new("CompositorNodeSeparateColor")
            tree.links.new(lookup.outputs["Image"], channels.inputs["Image"])
            transmission = 1.0
            for (bottom, top), channel in zip(
                bounds, ("Red", "Green", "Blue")[:len(bounds)], strict=True
            ):
                height = position.outputs["Z"]
                uplift = math_node(tree, "SUBTRACT", top, height)
                fraction = math_node(tree, "MULTIPLY", uplift, 1 / (top - bottom))
                fraction = math_node(
                    tree, "MINIMUM", math_node(tree, "MAXIMUM", fraction, 0), 1
                )
                value = math_node(tree, "MAXIMUM", channels.outputs[channel], 1e-30)
                transmission = math_node(
                    tree,
                    "MULTIPLY",
                    transmission,
                    math_node(tree, "POWER", value, fraction),
                )

        indirect = tree.nodes.new("CompositorNodeImage")
        indirect.image = ambient
        mix = tree.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        tree.links.new(transmission, mix.inputs[0])
        tree.links.new(indirect.outputs["Image"], mix.inputs[6])
        tree.links.new(surface.outputs["Image"], mix.inputs[7])
        return mix.outputs[2]


def reflected_veil(tree, surface, colour, world, plane, airlight):
    eye = (plane.mirror() @ np.r_[world.eye, 1.0])[:3]
    altitude = eye[2] + world.frame.datum
    radius = EARTH_RADIUS_KM + altitude * 0.001
    position = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(surface.outputs["Position"], position.inputs[0])
    delta = [
        math_node(tree, "SUBTRACT", position.outputs[axis], origin)
        for axis, origin in zip(("X", "Y", "Z"), eye, strict=True)
    ]
    square, projection = 0.0, 0.0
    for component, normal in zip(delta, plane.normal, strict=True):
        square = math_node(tree, "MULTIPLY_ADD", component, component, square)
        projection = math_node(tree, "MULTIPLY_ADD", component, normal, projection)
    distance_m = math_node(tree, "SQRT", square)
    distance = math_node(tree, "MULTIPLY", distance_m, 0.001)
    vertical = math_node(
        tree, "DIVIDE", delta[2], math_node(tree, "MAXIMUM", distance_m, 1e-6)
    )
    horizontal_squared = math_node(
        tree, "MULTIPLY_ADD", vertical, math_node(tree, "MULTIPLY", vertical, -1), 1
    )
    curvature = math_node(tree, "MULTIPLY", horizontal_squared, 1 / (2 * radius))
    gap = max(0.0, -(plane.normal @ eye + plane.offset))
    fraction = math_node(
        tree, "DIVIDE", gap, math_node(tree, "MAXIMUM", projection, 1e-6)
    )
    start = math_node(
        tree, "MULTIPLY", math_node(tree, "MINIMUM", fraction, 1), distance
    )
    depth = visibility_depth(
        tree,
        world.visibility_layers,
        altitude,
        distance,
        vertical,
        curvature,
        start=start,
    )
    return attenuate_colour(
        tree,
        colour,
        (*airlight, 1),
        0,
        math_node(tree, "MULTIPLY", depth, -1),
        premultiply_airlight=True,
    )


@contextmanager
def cloud_reflection(scene, plane, *, world, lighting, airlight):
    ambient = lighting.capture_ambient(scene) if lighting else None
    layer = scene.view_layers[0]
    original = (
        scene.compositing_node_group,
        scene.render.use_compositing,
        layer.use_pass_position,
    )
    tree = bpy.data.node_groups.new("Cloud light in reflection", "CompositorNodeTree")
    try:
        scene.compositing_node_group = tree
        scene.render.use_compositing = True
        layer.use_pass_position = True
        tree.interface.new_socket(
            name="Image", in_out="OUTPUT", socket_type="NodeSocketColor"
        )
        surface = tree.nodes.new("CompositorNodeRLayers")
        surface.layer = layer.name
        colour = (
            lighting.mix(tree, surface, ambient=ambient)
            if lighting
            else surface.outputs["Image"]
        )
        if airlight is not None:
            colour = reflected_veil(tree, surface, colour, world, plane, airlight)
        tree.links.new(colour, tree.nodes.new("NodeGroupOutput").inputs["Image"])
        yield
    finally:
        (
            scene.compositing_node_group,
            scene.render.use_compositing,
            layer.use_pass_position,
        ) = original
        bpy.data.node_groups.remove(tree)
        if ambient is not None:
            bpy.data.images.remove(ambient)
