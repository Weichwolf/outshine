"""Explicit common research daylight; callers retain ownership of other lights and materials."""

from math import cos, pi, sin


def configure_research_view(scene):
    """Use the same view for rendered and imported scene-linear pixels."""
    settings = {"view_transform": "AgX", "exposure": 1.5}
    scene.view_settings.view_transform = settings["view_transform"]
    scene.view_settings.exposure = settings["exposure"]
    return settings


def configure_daylight(scene):
    import bpy

    if scene.render.engine not in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        raise ValueError("Research daylight presentation requires the Eevee profile")
    settings = {
        "profile": "research-daylight-v2",
        "sun_rotation_radians": [0.45, -0.65, -0.6],
        "sun_energy": 2.5,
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


def add_solar_disk(world, sun, irradiance_scale, transmission):
    """Add the camera-visible disk while the sun lamp supplies direct light."""
    nodes = world.node_tree.nodes
    links = world.node_tree.links
    direction = nodes.new("ShaderNodeNewGeometry").outputs["Incoming"]
    cosine = nodes.new("ShaderNodeVectorMath")
    cosine.operation = "DOT_PRODUCT"
    links.new(direction, cosine.inputs[0])
    cosine.inputs[1].default_value = tuple(-sun.direction)
    mask = nodes.new("ShaderNodeMath")
    mask.operation = "GREATER_THAN"
    links.new(cosine.outputs["Value"], mask.inputs[0])
    mask.inputs[1].default_value = cos(sun.angular_radius_rad)
    camera = nodes.new("ShaderNodeLightPath").outputs["Is Camera Ray"]
    visible = nodes.new("ShaderNodeMath")
    visible.operation = "MULTIPLY"
    links.new(mask.outputs[0], visible.inputs[0])
    links.new(camera, visible.inputs[1])

    solid_angle = 4 * pi * sin(sun.angular_radius_rad * 0.5) ** 2
    radiance = (2.5 / 1.2) * irradiance_scale / solid_angle
    disk = nodes.new("ShaderNodeBackground")
    disk.inputs["Color"].default_value = (
        *(radiance * channel for channel in transmission),
        1.0,
    )
    links.new(visible.outputs[0], disk.inputs["Strength"])
    sky = nodes.new("ShaderNodeAddShader")
    links.new(nodes["Background"].outputs[0], sky.inputs[0])
    links.new(disk.outputs[0], sky.inputs[1])
    links.new(sky.outputs[0], nodes["World Output"].inputs["Surface"])
