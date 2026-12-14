"""Composite atmospheric extinction and airlight using the render's distance pass."""

from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import bpy
import numpy as np

from outshine.rendering.water_reflection import camera_axes
from outshine.weather.air_profile import (
    AEROSOL_COLUMN_HEIGHT_KM,
    AEROSOL_HEIGHT_KM,
    COLUMN_SAMPLES,
    EARTH_RADIUS_KM,
    RAYLEIGH_HEIGHT_KM,
    RAYLEIGH_SCATTERING_PER_KM,
)


def capture_linear(scene, name, *, composite=False):
    settings = scene.render
    image_settings = settings.image_settings
    original = (
        image_settings.file_format,
        image_settings.color_mode,
        image_settings.color_depth,
        settings.filepath,
        settings.use_compositing,
        image_settings.exr_codec,
    )
    try:
        settings.use_compositing = composite
        image_settings.file_format = "OPEN_EXR"
        image_settings.color_mode = "RGBA"
        image_settings.color_depth = "32"
        image_settings.exr_codec = "NONE"
        with TemporaryDirectory(prefix="outshine-linear-capture-") as tmp:
            settings.filepath = str(Path(tmp) / f"{name}.exr")
            if "FINISHED" not in bpy.ops.render.render(
                write_still=True, scene=scene.name
            ):
                raise RuntimeError(f"Blender {name} capture did not finish")
            image = bpy.data.images.load(settings.filepath)
            image.pack()
            return image
    finally:
        (
            image_settings.file_format,
            image_settings.color_mode,
            image_settings.color_depth,
            settings.filepath,
            settings.use_compositing,
            image_settings.exr_codec,
        ) = original


def save_linear(scene, output, *, light_scale):
    """Write composited, top-down scene-linear Rec. 709 RGB before exposure."""
    image = capture_linear(scene, "reference", composite=True)
    try:
        width, height = image.size
        rgba = np.empty((height, width, 4), dtype=np.float32)
        image.pixels.foreach_get(rgba.ravel())
        with output.open("wb") as file:
            np.save(file, rgba[::-1, :, :3] / light_scale)
    finally:
        bpy.data.images.remove(image)


def capture_sky(scene, ground):
    enabled = ground.use
    try:
        ground.use = False
        return capture_linear(scene, "sky")
    finally:
        ground.use = enabled


def capture_without_sun(scene, sun, name, *, samples=None):
    energy, original_samples = sun.energy, scene.eevee.taa_render_samples
    try:
        sun.energy = 0
        if samples is not None:
            scene.eevee.taa_render_samples = min(samples, original_samples)
        return capture_linear(scene, name)
    finally:
        sun.energy = energy
        if samples is not None:
            scene.eevee.taa_render_samples = original_samples


def math_node(tree, op, *inputs):
    node = tree.nodes.new("ShaderNodeMath")
    node.operation = op
    for socket, source in zip(node.inputs, inputs):
        if isinstance(source, bpy.types.NodeSocket):
            tree.links.new(source, socket)
        else:
            socket.default_value = float(source)
    return node.outputs[0]


def aerial_rays(tree, scene, world):
    settings = scene.render
    scale = settings.resolution_percentage / 100
    width, height = (
        int(settings.resolution_x * scale),
        int(settings.resolution_y * scale),
    )
    right, up = camera_axes(world.look)
    focal = world.focal * scale
    x = (np.arange(width) + 0.5 - width / 2) / focal
    y = (np.arange(height) + 0.5 - height / 2)[:, None] / focal
    length = np.sqrt(1 + x * x + y * y)
    vertical = (world.look[2] + x * right[2] + y * up[2]) / length
    image = bpy.data.images.new("Air rays", width, height, float_buffer=True)
    image.colorspace_settings.name = "Non-Color"
    pixels = np.ones((height, width, 4), dtype="f4")
    pixels[..., 0] = 0.5 + 0.5 * vertical
    pixels[..., 1] = length
    image.pixels.foreach_set(pixels.ravel())
    rays = tree.nodes.new("CompositorNodeImage")
    rays.image = image
    channels = tree.nodes.new("CompositorNodeSeparateColor")
    tree.links.new(rays.outputs["Image"], channels.inputs[0])
    return math_node(
        tree, "MULTIPLY_ADD", channels.outputs[0], 2, -1
    ), channels.outputs[1]


def air_distance_km(tree, surface, clip_m, ray_length, *, cycles):
    distance = math_node(tree, "MULTIPLY", surface.outputs["Mist"], clip_m * 0.001)
    if cycles:
        # A glossy sample through thin glass can put the far clip into Mist.
        # Bound the filtered path by the visible surface along the camera ray.
        path = math_node(tree, "MULTIPLY", surface.outputs["Depth"], ray_length)
        distance = math_node(
            tree, "MINIMUM", distance, math_node(tree, "MULTIPLY", path, 0.001)
        )
    return distance


def density_column(tree, vertical, curvature, eye_km, distance, scale_height):
    column = 0.0
    for fraction, weight in COLUMN_SAMPLES:
        s = math_node(tree, "MULTIPLY", distance, fraction)
        slope = math_node(tree, "MULTIPLY_ADD", s, curvature, vertical)
        altitude = math_node(tree, "MULTIPLY_ADD", s, slope, eye_km)
        height = math_node(tree, "MAXIMUM", altitude, 0)
        density = math_node(
            tree,
            "EXPONENT",
            math_node(tree, "MULTIPLY", height, -1 / scale_height),
        )
        column = math_node(tree, "MULTIPLY_ADD", density, weight, column)
    return math_node(tree, "MULTIPLY", distance, column)


def atmospheric_columns(tree, world, eye_m, distance, vertical):
    eye_km = tree.nodes.new("ShaderNodeValue")
    eye_km.name = "Observer altitude km"
    eye_km = eye_km.outputs[0]
    eye_km.default_value = eye_m * 0.001
    horizontal_squared = math_node(
        tree, "MULTIPLY_ADD", vertical, math_node(tree, "MULTIPLY", vertical, -1), 1
    )
    diameter = math_node(tree, "MULTIPLY_ADD", eye_km, 2, 2 * EARTH_RADIUS_KM)
    curvature = math_node(tree, "DIVIDE", horizontal_squared, diameter)
    molecular = density_column(
        tree, vertical, curvature, eye_km, distance, RAYLEIGH_HEIGHT_KM
    )
    aerosol_depth = 0.0
    if world.aerosol_extinction:
        above = math_node(tree, "MAXIMUM", vertical, 1e-5)
        cutoff = math_node(tree, "DIVIDE", AEROSOL_COLUMN_HEIGHT_KM, above)
        aerosol_distance = math_node(tree, "MINIMUM", distance, cutoff)
        aerosol = density_column(
            tree, vertical, curvature, eye_km, aerosol_distance, AEROSOL_HEIGHT_KM
        )
        aerosol_depth = math_node(tree, "MULTIPLY", aerosol, -world.aerosol_extinction)
    return molecular, aerosol_depth, curvature


def veil_ramp(tree, altitude, start, end):
    relative = math_node(tree, "SUBTRACT", altitude, start)
    ramp = math_node(tree, "MULTIPLY", relative, 1 / (end - start))
    return math_node(tree, "MINIMUM", 1, math_node(tree, "MAXIMUM", 0, ramp))


def veil_area(tree, altitude):
    altitude = math_node(tree, "MINIMUM", 1, math_node(tree, "MAXIMUM", 0, altitude))

    def ramp_area(start, end):
        ramp = veil_ramp(tree, altitude, start, end)
        square = math_node(tree, "MULTIPLY", ramp, ramp)
        tail = math_node(tree, "MAXIMUM", 0, math_node(tree, "SUBTRACT", altitude, end))
        return math_node(tree, "MULTIPLY_ADD", square, 0.5 * (end - start), tail)

    return math_node(tree, "SUBTRACT", ramp_area(0, 0.18), ramp_area(0.58, 1))


def veil_mean_density(tree, start, end):
    span = math_node(tree, "SUBTRACT", end, start)
    area = math_node(tree, "SUBTRACT", veil_area(tree, end), veil_area(tree, start))
    mean = math_node(tree, "DIVIDE", area, span)
    mean = math_node(tree, "MINIMUM", 1, math_node(tree, "MAXIMUM", 0, mean))
    mid = math_node(tree, "MULTIPLY", math_node(tree, "ADD", start, end), 0.5)
    density = math_node(
        tree, "SUBTRACT", veil_ramp(tree, mid, 0, 0.18), veil_ramp(tree, mid, 0.58, 1)
    )
    short_span = math_node(tree, "LESS_THAN", math_node(tree, "ABSOLUTE", span), 0.001)
    difference = math_node(tree, "SUBTRACT", density, mean)
    return math_node(tree, "MULTIPLY_ADD", short_span, difference, mean)


def cloud_veil_depth(tree, parameters, distance, vertical, curvature, *, start=0.0):
    base, inverse_thickness, extinction = parameters
    mid_distance = math_node(
        tree, "MULTIPLY", math_node(tree, "ADD", start, distance), 0.5
    )

    def altitude(reach):
        slope = math_node(tree, "MULTIPLY_ADD", reach, curvature, vertical)
        delta = math_node(tree, "MULTIPLY", reach, slope)
        return math_node(tree, "MULTIPLY_ADD", delta, inverse_thickness, base)

    entry, mid, end = altitude(start), altitude(mid_distance), altitude(distance)
    densities = math_node(
        tree,
        "ADD",
        veil_mean_density(tree, entry, mid),
        veil_mean_density(tree, mid, end),
    )
    span = math_node(tree, "SUBTRACT", distance, start)
    optical_length = math_node(tree, "MULTIPLY", span, densities)
    return math_node(tree, "MULTIPLY", optical_length, 0.5 * extinction)


def visibility_depth(tree, layers, eye_m, distance, vertical, curvature, *, start=0.0):
    depths = [
        cloud_veil_depth(
            tree, layer.parameters(eye_m), distance, vertical, curvature, start=start
        )
        for layer in layers
    ]
    depth, *remaining = depths
    for other in remaining:
        depth = math_node(tree, "ADD", depth, other)
    return depth


def fog_background_depth(tree, layer, eye_m, distance, vertical, curvature):
    eye_km = eye_m * 0.001
    radius = EARTH_RADIUS_KM + eye_km
    rise = layer.top_km - eye_km
    radial = rise * (2 * radius + rise)
    slope = math_node(tree, "MULTIPLY", vertical, radius)
    discriminant = math_node(tree, "MULTIPLY_ADD", slope, slope, radial)
    root = math_node(tree, "SQRT", math_node(tree, "MAXIMUM", discriminant, 0))
    near = math_node(tree, "DIVIDE", radial, math_node(tree, "ADD", root, slope))
    far = math_node(tree, "SUBTRACT", root, slope)
    ascending = math_node(tree, "GREATER_THAN", slope, 0)
    reach = math_node(
        tree, "MULTIPLY_ADD", ascending, math_node(tree, "SUBTRACT", near, far), far
    )
    reach = math_node(tree, "MINIMUM", distance, math_node(tree, "MAXIMUM", reach, 0))
    intersects = math_node(tree, "GREATER_THAN", discriminant, 0)
    reach = math_node(tree, "MULTIPLY", reach, intersects)
    return cloud_veil_depth(tree, layer.parameters(eye_m), reach, vertical, curvature)


def attenuate_colour(
    tree,
    surface,
    airlight,
    distance,
    optical_bias,
    coefficients=RAYLEIGH_SCATTERING_PER_KM,
    *,
    premultiply_airlight=False,
):
    foreground = tree.nodes.new("CompositorNodeSeparateColor")
    background = tree.nodes.new("CompositorNodeSeparateColor")
    result = tree.nodes.new("CompositorNodeCombineColor")
    tree.links.new(surface, foreground.inputs["Image"])
    if isinstance(airlight, bpy.types.NodeSocket):
        tree.links.new(airlight, background.inputs["Image"])
    else:
        background.inputs["Image"].default_value = airlight
    for channel, scattering in zip(("Red", "Green", "Blue"), coefficients, strict=True):
        air = background.outputs[channel]
        if premultiply_airlight:
            air = math_node(tree, "MULTIPLY", air, foreground.outputs["Alpha"])
        depth = math_node(tree, "MULTIPLY_ADD", distance, -scattering, optical_bias)
        transmission = math_node(tree, "EXPONENT", depth)
        contrast = math_node(tree, "SUBTRACT", foreground.outputs[channel], air)
        colour = math_node(tree, "MULTIPLY_ADD", transmission, contrast, air)
        tree.links.new(colour, result.inputs[channel])
    tree.links.new(foreground.outputs["Alpha"], result.inputs["Alpha"])
    return result.outputs["Image"]


def underwater_compositor(name, layer):
    tree = bpy.data.node_groups.new(name, "CompositorNodeTree")
    tree.interface.new_socket(
        name="Image", in_out="OUTPUT", socket_type="NodeSocketColor"
    )
    surface = tree.nodes.new("CompositorNodeRLayers")
    surface.layer = layer.name
    return tree, surface


def position_path(tree, surface, eye):
    position = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(surface.outputs["Position"], position.inputs[0])
    squared = 0.0
    offsets = tuple(
        math_node(tree, "SUBTRACT", position.outputs[axis], origin)
        for axis, origin in zip(("X", "Y", "Z"), eye, strict=True)
    )
    for delta in offsets:
        squared = math_node(tree, "MULTIPLY_ADD", delta, delta, squared)
    return offsets, math_node(tree, "SQRT", squared)


@contextmanager
def submerged_reflection(scene, plane, *, world, light_scale):
    layer = scene.view_layers[0]
    previous = (
        scene.compositing_node_group,
        scene.render.use_compositing,
        layer.use_pass_position,
    )
    tree, surface = underwater_compositor("Reflected water extinction", layer)
    try:
        layer.use_pass_position = True
        scene.compositing_node_group = tree
        scene.render.use_compositing = True
        mirror = (plane.mirror() @ np.r_[world.eye, 1])[:3]
        offsets, distance = position_path(tree, surface, mirror)
        signed = float(mirror @ plane.normal + plane.offset)
        height = max(-signed, 0.0)
        depth = signed
        for direction, offset in zip(plane.normal, offsets, strict=True):
            depth = math_node(tree, "MULTIPLY_ADD", offset, direction, depth)
        depth = math_node(tree, "MAXIMUM", depth, 0)
        total = math_node(tree, "ADD", depth, height)
        fraction = math_node(
            tree, "DIVIDE", depth, math_node(tree, "MAXIMUM", total, 1e-5)
        )
        distance = math_node(tree, "MULTIPLY", distance, fraction)
        column = math_node(tree, "DIVIDE", depth, abs(plane.normal[2]))
        colour = underwater_transport(
            tree,
            surface.outputs["Image"],
            distance,
            column,
            world.submerged,
            world.sun[2],
            light_scale,
            start_depth=0.0,
            premultiply_airlight=True,
        )
        tree.links.new(colour, tree.nodes.new("NodeGroupOutput").inputs["Image"])
        yield
    finally:
        (
            scene.compositing_node_group,
            scene.render.use_compositing,
            layer.use_pass_position,
        ) = previous
        bpy.data.node_groups.remove(tree)


def configure_submerged(scene, world, surface_filter, light_scale):
    ground = scene.view_layers[0]
    ground.use_pass_position = True
    ground.use_pass_z = True
    tree, surface = underwater_compositor("Water extinction", ground)
    scene.compositing_node_group = tree
    colour = (
        surface.outputs["Image"]
        if surface_filter is None
        else surface_filter(tree, surface)
    )
    offsets, distance = position_path(tree, surface, world.eye)
    background = math_node(
        tree, "GREATER_THAN", surface.outputs["Depth"], scene.camera.data.clip_end
    )
    distance = math_node(tree, "MULTIPLY_ADD", background, 1000, distance)
    view = world.submerged
    depth = submerged_depth(tree, view, offsets)
    depth = math_node(
        tree,
        "MULTIPLY_ADD",
        background,
        math_node(tree, "SUBTRACT", view.depth, depth),
        depth,
    )
    water = underwater_transport(
        tree, colour, distance, depth, view, world.sun[2], light_scale
    )
    tree.links.new(water, tree.nodes.new("NodeGroupOutput").inputs["Image"])


def submerged_depth(tree, view, offsets):
    depth = math_node(tree, "SUBTRACT", view.depth, offsets[2])
    for offset, slope in zip(offsets[:2], view.surface_slope, strict=True):
        depth = math_node(tree, "MULTIPLY_ADD", offset, slope, depth)
    return math_node(tree, "MAXIMUM", depth, 0)


def underwater_transport(
    tree,
    colour,
    distance,
    depth,
    view,
    sun_up,
    light_scale,
    *,
    start_depth=None,
    premultiply_airlight=False,
):
    surface = tree.nodes.new("CompositorNodeSeparateColor")
    result = tree.nodes.new("CompositorNodeCombineColor")
    tree.links.new(colour, surface.inputs["Image"])
    start_depth = view.depth if start_depth is None else start_depth
    for channel, beam, diffuse, scatter in zip(
        ("Red", "Green", "Blue"),
        view.optics.extinction,
        view.optics.diffuse_extinction,
        view.scatter_radiance(sun_up),
        strict=True,
    ):
        tau = math_node(tree, "MULTIPLY", distance, beam)
        start = np.exp(-diffuse * start_depth)
        end = math_node(
            tree,
            "EXPONENT",
            math_node(
                tree,
                "MULTIPLY_ADD",
                depth,
                -diffuse,
                math_node(tree, "MULTIPLY", tau, -1),
            ),
        )
        difference = math_node(tree, "SUBTRACT", depth, start_depth)
        delta = math_node(
            tree, "ABSOLUTE", math_node(tree, "MULTIPLY_ADD", difference, diffuse, tau)
        )
        denominator = math_node(tree, "MAXIMUM", delta, 1e-4)
        magnitude = math_node(tree, "ABSOLUTE", math_node(tree, "SUBTRACT", start, end))
        mean = math_node(tree, "DIVIDE", magnitude, denominator)
        equal = math_node(tree, "LESS_THAN", delta, 1e-4)
        limit = math_node(tree, "SQRT", math_node(tree, "MULTIPLY", start, end))
        mean = math_node(
            tree, "MULTIPLY_ADD", equal, math_node(tree, "SUBTRACT", limit, mean), mean
        )
        airlight = math_node(
            tree,
            "MULTIPLY",
            mean,
            math_node(tree, "MULTIPLY", tau, scatter * light_scale),
        )
        if premultiply_airlight:
            airlight = math_node(tree, "MULTIPLY", airlight, surface.outputs["Alpha"])
        light = math_node(tree, "MULTIPLY_ADD", surface.outputs[channel], end, airlight)
        tree.links.new(light, result.inputs[channel])
    tree.links.new(surface.outputs["Alpha"], result.inputs["Alpha"])
    return result.outputs["Image"]


def configure_aerial(
    scene,
    geometry,
    world,
    eye_altitude_m,
    *,
    cache_sky=False,
    airlight_world=None,
    surface_filter=None,
    cloud_airlight=None,
    light_scale=1.0,
):
    if world.submerged is not None:
        configure_submerged(scene, world, surface_filter, light_scale)
        return 0.0
    ground = scene.view_layers[0]
    ground.use_pass_mist = True
    cycles = scene.render.engine == "CYCLES"
    if cycles or airlight_world is not None or cloud_airlight is not None:
        ground.use_pass_z = True
    if surface_filter is not None:
        ground.use_pass_position = True
    sky = scene.view_layers.new("Clear sky")
    sky.layer_collection.children[geometry.name].exclude = True
    if airlight_world is not None:
        sky.world_override = airlight_world
    sky_image, sky_seconds = None, 0.0
    if cache_sky:
        start = perf_counter()
        sky_image = capture_sky(scene, ground)
        scene.view_layers.remove(sky)
        sky_seconds = perf_counter() - start
    mist = scene.world.mist_settings
    mist.start = 0
    mist.depth = scene.camera.data.clip_end
    mist.falloff = "LINEAR"

    tree = bpy.data.node_groups.new("Clear air", "CompositorNodeTree")
    tree.interface.new_socket(
        name="Image", in_out="OUTPUT", socket_type="NodeSocketColor"
    )
    scene.compositing_node_group = tree
    surface = tree.nodes.new("CompositorNodeRLayers")
    surface.layer = ground.name
    colour = surface.outputs["Image"]
    if surface_filter is not None:
        colour = surface_filter(tree, surface)
    if sky_image is None:
        airlight = tree.nodes.new("CompositorNodeRLayers")
        airlight.layer = sky.name
    else:
        airlight = tree.nodes.new("CompositorNodeImage")
        airlight.image = sky_image

    vertical, ray_length = aerial_rays(tree, scene, world)
    distance = air_distance_km(tree, surface, mist.depth, ray_length, cycles=cycles)
    clear_distance = distance
    if airlight_world is not None or cloud_airlight is not None:
        has_surface = math_node(
            tree, "LESS_THAN", surface.outputs["Depth"], scene.camera.data.clip_end
        )
    if airlight_world is not None:
        # Camera-visible sky is already transported to the observer.
        clear_distance = math_node(tree, "MULTIPLY", has_surface, distance)
    molecular, aerosol_depth, curvature = atmospheric_columns(
        tree, world, eye_altitude_m, clear_distance, vertical
    )
    composed = attenuate_colour(
        tree, colour, airlight.outputs["Image"], molecular, aerosol_depth
    )
    if cloud_airlight is not None:
        depth = visibility_depth(
            tree, world.visibility_layers, eye_altitude_m, distance, vertical, curvature
        )
        depth = math_node(tree, "MULTIPLY", has_surface, depth)
        if world.ground_fog is not None:
            background_depth = fog_background_depth(
                tree, world.ground_fog, eye_altitude_m, distance, vertical, curvature
            )
            depth = math_node(
                tree,
                "MULTIPLY_ADD",
                math_node(tree, "SUBTRACT", 1, has_surface),
                background_depth,
                depth,
            )
        optical_bias = math_node(tree, "MULTIPLY", depth, -1)
        composed = attenuate_colour(
            tree, composed, (*cloud_airlight, 1), 0, optical_bias
        )
    tree.links.new(composed, tree.nodes.new("NodeGroupOutput").inputs["Image"])
    return sky_seconds
