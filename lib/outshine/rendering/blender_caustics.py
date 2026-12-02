"""Apply the shared caustic irradiance to Blender's measured solar response."""

import bpy
import numpy as np

from outshine.materials.palette import WATER_MATERIALS
from outshine.rendering.blender_air import math_node, position_path, submerged_depth
from outshine.rendering.blender_reflection import fade_out
from outshine.rendering.refracted_bed import refracted_sun
from outshine.water.caustics import (
    DEPTH_FADE_START_M,
    DEPTH_LAYERS,
    DEPTH_LIMIT_M,
    DEPTH_STEP_M,
    EDGE_FADE_START,
    SIDE_TEXELS,
)
from outshine.water.optics import caustic_decay

CAUSTIC_PASS = "Water solar redistribution"


def irradiance_image(layers, number):
    image = bpy.data.images.new(
        f"Caustic irradiance depths {number + 1}", SIDE_TEXELS, SIDE_TEXELS,
        float_buffer=True,
    )
    image.colorspace_settings.name = "Non-Color"
    image.alpha_mode = "CHANNEL_PACKED"
    pixels = np.moveaxis(layers, 0, -1).astype("f4")
    image.pixels.foreach_set(pixels.ravel())
    image.update()
    return image


def depth_sample(tree, field, coordinates, plane):
    # Each slice shares continuous XY derivatives when a receiver crosses a depth layer.
    irradiance = 0.0
    for index, layers in enumerate(field.layers().reshape(-1, 4, SIDE_TEXELS, SIDE_TEXELS)):
        lookup = tree.nodes.new("ShaderNodeTexImage")
        lookup.image = irradiance_image(layers, index)
        lookup.interpolation = "Linear"
        lookup.extension = "EXTEND"
        tree.links.new(coordinates, lookup.inputs["Vector"])
        channels = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(lookup.outputs["Color"], channels.inputs[0])
        for component, value in enumerate((*channels.outputs, lookup.outputs["Alpha"])):
            distance = math_node(tree, "SUBTRACT", plane, index * 4 + component)
            distance = math_node(tree, "ABSOLUTE", distance)
            weight = math_node(tree, "MAXIMUM", math_node(tree, "SUBTRACT", 1, distance), 0)
            irradiance = math_node(tree, "MULTIPLY_ADD", weight, value, irradiance)
    return irradiance


def caustic_nodes(world, field):
    tree = bpy.data.node_groups.new("Caustics from submerged position", "ShaderNodeTree")
    tree.interface.new_socket(
        name="Solar change", in_out="OUTPUT", socket_type="NodeSocketFloat"
    )
    geometry = tree.nodes.new("ShaderNodeNewGeometry")
    position = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(geometry.outputs["Position"], position.inputs[0])
    offsets = tuple(
        math_node(tree, "SUBTRACT", position.outputs[axis], centre)
        for axis, centre in zip("XYZ", world.eye, strict=True)
    )
    depth = submerged_depth(tree, world.submerged, offsets)
    radial = []
    coordinates = tree.nodes.new("ShaderNodeCombineXYZ")
    half_texel = 0.5 / SIDE_TEXELS
    for axis, origin, inverse, slope in zip(
        "XY", field.transform[:2], field.transform[2:], field.flat_slope, strict=True
    ):
        projected = math_node(tree, "MULTIPLY_ADD", depth, -slope, position.outputs[axis])
        fraction = math_node(tree, "MULTIPLY_ADD", projected, inverse, -origin * inverse)
        centre = math_node(tree, "MULTIPLY_ADD", fraction, 2, -1)
        radial.append(math_node(tree, "ABSOLUTE", centre))
        inset = math_node(tree, "MAXIMUM", fraction, half_texel)
        inset = math_node(tree, "MINIMUM", inset, 1 - half_texel)
        tree.links.new(inset, coordinates.inputs[axis])

    axes = math_node(tree, "MAXIMUM", *radial)
    edges = fade_out(tree, axes, EDGE_FADE_START, 1)
    shallows = fade_out(tree, depth, DEPTH_FADE_START_M, DEPTH_LIMIT_M)
    strength = math_node(tree, "MULTIPLY", edges, shallows)
    layer = math_node(tree, "DIVIDE", depth, DEPTH_STEP_M)
    plane = math_node(tree, "MINIMUM", layer, DEPTH_LAYERS - 1)
    irradiance = depth_sample(tree, field, coordinates.outputs["Vector"], plane)
    change = math_node(tree, "MULTIPLY", strength, math_node(tree, "SUBTRACT", irradiance, 1))
    tree.links.new(change, tree.nodes.new("NodeGroupOutput").inputs[0])
    return tree


def add_caustic_pass(view_layer, world, field):
    pass_definition = view_layer.aovs.add()
    pass_definition.name = CAUSTIC_PASS
    pass_definition.type = "VALUE"
    shared = caustic_nodes(world, field)
    for material in bpy.data.materials:
        if not material.use_nodes or material.name in WATER_MATERIALS:
            continue
        tree = material.node_tree
        samples = tree.nodes.new("ShaderNodeGroup")
        samples.node_tree = shared
        output = tree.nodes.new("ShaderNodeOutputAOV")
        output.aov_name = CAUSTIC_PASS
        tree.links.new(samples.outputs[0], output.inputs["Value"])


def mix_caustics(tree, surface, *, world, ambient, previous_filter):
    lit = previous_filter(tree, surface) if previous_filter else surface.outputs["Image"]
    indirect = tree.nodes.new("CompositorNodeImage")
    indirect.image = ambient
    lit_channels = tree.nodes.new("CompositorNodeSeparateColor")
    ambient_channels = tree.nodes.new("CompositorNodeSeparateColor")
    result = tree.nodes.new("CompositorNodeCombineColor")
    tree.links.new(lit, lit_channels.inputs["Image"])
    tree.links.new(indirect.outputs["Image"], ambient_channels.inputs["Image"])
    offsets, _ = position_path(tree, surface, world.eye)
    depth = submerged_depth(tree, world.submerged, offsets)
    decay = caustic_decay(world.submerged.optics, refracted_sun(world.sun)[2])
    for channel, coefficient in zip(("Red", "Green", "Blue"), decay, strict=True):
        attenuation = math_node(tree, "EXPONENT", math_node(tree, "MULTIPLY", depth, -coefficient))
        change = math_node(tree, "MULTIPLY", surface.outputs[CAUSTIC_PASS], attenuation)
        base = lit_channels.outputs[channel]
        direct = math_node(tree, "SUBTRACT", base, ambient_channels.outputs[channel])
        tree.links.new(math_node(tree, "MULTIPLY_ADD", change, direct, base), result.inputs[channel])
    tree.links.new(lit_channels.outputs["Alpha"], result.inputs["Alpha"])
    return result.outputs["Image"]
