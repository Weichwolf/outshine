"""Explicit common research daylight; callers retain ownership of other lights and materials."""

from math import cos, pi, radians, sin

import numpy as np

from outshine.rendering.display import DISPLAY_EXPOSURE_EV, DISPLAY_LOOK, DISPLAY_VIEW
from outshine.rendering.sky_environment import REFERENCE_SOLAR_IRRADIANCE


def configure_research_view(scene):
    """Use the same view for rendered and imported scene-linear pixels."""
    settings = {
        "view_transform": DISPLAY_VIEW,
        "look": DISPLAY_LOOK,
        "exposure": DISPLAY_EXPOSURE_EV,
    }
    scene.display_settings.display_device = "sRGB"
    scene.view_settings.view_transform = settings["view_transform"]
    scene.view_settings.look = settings["look"]
    scene.view_settings.exposure = settings["exposure"]
    return settings


def configure_daylight(scene):
    import bpy

    if scene.render.engine not in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        raise ValueError("Research daylight presentation requires the Eevee profile")
    settings = {
        "profile": "research-daylight-v2",
        "sun_rotation_radians": [0.45, -0.65, -0.6],
        "sun_energy": REFERENCE_SOLAR_IRRADIANCE,
        "sun_angle_radians": 0.0093084,  # Twice the shared atmosphere's kSunHalfAngleRad.
        "world_linear_rgb": [0.35, 0.45, 0.6],
        "world_strength": 0.35,
        **configure_research_view(scene),
    }
    light = bpy.data.lights.new("research sun", "SUN")
    light.energy, light.angle = settings["sun_energy"], settings["sun_angle_radians"]
    obj = bpy.data.objects.new("research sun", light)
    obj.rotation_euler = settings["sun_rotation_radians"]
    scene.collection.objects.link(obj)
    scene.world = bpy.data.worlds.new("neutral research studio")
    scene.world.use_nodes = True
    background = scene.world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value = (*settings["world_linear_rgb"], 1.0)
    background.inputs["Strength"].default_value = settings["world_strength"]
    return settings


def add_spotlights(scene, world, light_scale):
    import bpy
    from mathutils import Vector

    for spotlight in world.spotlights:
        lamp = bpy.data.lights.new("Geodetic spotlight", "SPOT")
        intensity = spotlight.reference_intensity
        peak = max(intensity)
        lamp.energy = 4 * pi * peak * light_scale
        lamp.color = tuple(channel / peak for channel in intensity)
        if hasattr(lamp, "normalize"):
            lamp.normalize = True
        lamp.shadow_soft_size = spotlight.radius_m
        lamp.spot_size = radians(spotlight.beam_deg)
        lamp.spot_blend = spotlight.blend
        lamp.use_custom_distance = True
        lamp.cutoff_distance = spotlight.reach_m
        lamp.use_shadow_jitter = True
        obj = bpy.data.objects.new("Geodetic spotlight", lamp)
        obj.location = spotlight.position(world.frame)
        obj.rotation_euler = (
            Vector(spotlight.direction).to_track_quat("-Z", "Y").to_euler()
        )
        scene.collection.objects.link(obj)


def _world_dot(tree, incoming, axis):
    dot = tree.nodes.new("ShaderNodeVectorMath")
    dot.operation = "DOT_PRODUCT"
    tree.links.new(incoming, dot.inputs[0])
    dot.inputs[1].default_value = tuple(-component for component in axis)
    return dot.outputs["Value"]


def _camera_sky_layer(tree, forward, cutoff, clip=None):
    from outshine.rendering.blender_air import math_node

    mask = tree.nodes.new("ShaderNodeMath")
    mask.operation = "GREATER_THAN"
    tree.links.new(forward, mask.inputs[0])
    mask.inputs[1].default_value = cutoff
    camera = tree.nodes.new("ShaderNodeLightPath").outputs["Is Camera Ray"]
    visible = math_node(tree, "MULTIPLY", mask.outputs[0], camera)
    if clip is not None:
        visible = math_node(tree, "MULTIPLY", visible, clip)
    disk = tree.nodes.new("ShaderNodeBackground")
    tree.links.new(visible, disk.inputs["Strength"])
    surface = tree.nodes["World Output"].inputs["Surface"]
    previous = surface.links[0].from_socket
    sky = tree.nodes.new("ShaderNodeAddShader")
    tree.links.new(previous, sky.inputs[0])
    tree.links.new(disk.outputs[0], sky.inputs[1])
    tree.links.new(sky.outputs[0], surface)
    return disk.inputs["Color"]


def add_solar_disk(world, sun, transport, irradiance_scale, cloud_transmission):
    """Add the camera-visible disk while the sun lamp supplies direct light."""
    import bpy

    from outshine.rendering.blender_air import math_node

    tree = world.node_tree
    direction = tree.nodes.new("ShaderNodeNewGeometry").outputs["Incoming"]
    forward = _world_dot(tree, direction, sun.direction)
    vertical = _world_dot(tree, direction, (0, 0, 1))
    skyline = math_node(tree, "GREATER_THAN", vertical, transport.horizon)
    color = _camera_sky_layer(tree, forward, cos(sun.angular_radius_rad), skyline)
    solid_angle = 4 * pi * sin(sun.angular_radius_rad * 0.5) ** 2
    radiance = (
        REFERENCE_SOLAR_IRRADIANCE
        * irradiance_scale
        * cloud_transmission
        / (1.2 * solid_angle)
    )
    width = len(transport.profile)
    image = bpy.data.images.new("Solar disk extinction", width, 1, float_buffer=True)
    image.colorspace_settings.name = "Non-Color"
    pixels = np.ones((width, 4), dtype="f4")
    pixels[:, :3] = transport.profile * radiance
    image.pixels.foreach_set(pixels.ravel())
    lower, scale, bias = transport.texture_coordinate
    offset = math_node(tree, "SUBTRACT", vertical, lower)
    coordinate = math_node(tree, "MULTIPLY_ADD", offset, scale, bias)
    uv = tree.nodes.new("ShaderNodeCombineXYZ")
    uv.inputs["Y"].default_value = 0.5
    tree.links.new(coordinate, uv.inputs["X"])
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.extension = "EXTEND"
    tree.links.new(uv.outputs[0], texture.inputs["Vector"])
    tree.links.new(texture.outputs["Color"], color)


def add_camera_sky_image(world, projection, name, light_scale=1.0):
    import bpy

    tree = world.node_tree
    nodes, links = tree.nodes, tree.links
    direction = nodes.new("ShaderNodeNewGeometry").outputs["Incoming"]
    forward = _world_dot(tree, direction, projection.direction)
    reciprocal = nodes.new("ShaderNodeMath")
    reciprocal.operation = "DIVIDE"
    reciprocal.inputs[0].default_value = 1.0
    links.new(forward, reciprocal.inputs[1])
    tangent = nodes.new("ShaderNodeVectorMath")
    tangent.operation = "SCALE"
    links.new(direction, tangent.inputs[0])
    links.new(reciprocal.outputs[0], tangent.inputs["Scale"])
    uv = nodes.new("ShaderNodeCombineXYZ")
    links.new(_world_dot(tree, tangent.outputs[0], projection.right), uv.inputs["X"])
    links.new(_world_dot(tree, tangent.outputs[0], projection.up), uv.inputs["Y"])
    offset = nodes.new("ShaderNodeVectorMath")
    offset.operation = "ADD"
    links.new(uv.outputs[0], offset.inputs[0])
    offset.inputs[1].default_value = (0.5, 0.5, 0.0)

    height, width = projection.radiance.shape[:2]
    image = bpy.data.images.new(name, width, height, float_buffer=True)
    image.colorspace_settings.name = "Non-Color"
    rgba = np.ones((height, width, 4), dtype=np.float32)
    rgba[..., :3] = projection.radiance * light_scale
    image.pixels.foreach_set(rgba.ravel())
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.extension = "CLIP"
    links.new(offset.outputs[0], texture.inputs["Vector"])
    links.new(texture.outputs["Color"], _camera_sky_layer(tree, forward, 0.0))
