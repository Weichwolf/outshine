"""Capture scene-linear mirrors once per EEVEE reference camera."""

from contextlib import contextmanager, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import bpy
from mathutils import Matrix

from outshine.materials.palette import WATER_IOR, WATER_MATERIALS
from outshine.rendering.lunar import reflected_moon_parameters
from outshine.rendering.water_reflection import (
    LEVEL_TOLERANCE_M,
    reflection_axes,
)
from outshine.rendering.water_transmission import MAX_WARP_UV, transmission_axes
from outshine.water.coastal_surf import FOAM_UNDERSIDE
from outshine.water.optics import SKY_WINDOW_HORIZON, SKY_WINDOW_ZENITH, daylight
from outshine.water.swash import FILM_REFLECTION_TOLERANCE_M, FOAM_SURFACE
from outshine.water.waves import (
    FILTER_END,
    FILTER_START,
    GRAVITY_WAVE_START,
    GRAZING_COSINE,
    MAX_REFLECTION_SHIFT,
)


def scalar(tree, operation, a, b):
    node = tree.nodes.new("ShaderNodeMath")
    node.operation = operation
    for target, source in zip(node.inputs, (a, b)):
        if isinstance(source, (int, float)):
            target.default_value = source
        else:
            tree.links.new(source, target)
    return node.outputs[0]


def vector(tree, operation, a, b=None, *, scale=None):
    node = tree.nodes.new("ShaderNodeVectorMath")
    node.operation = operation
    for target, source in zip(node.inputs, (a, b)):
        if isinstance(source, bpy.types.NodeSocket):
            tree.links.new(source, target)
        elif source is not None:
            target.default_value = source
    if isinstance(scale, bpy.types.NodeSocket):
        tree.links.new(scale, node.inputs["Scale"])
    elif scale is not None:
        node.inputs["Scale"].default_value = scale
    return node.outputs[
        "Value" if operation in ("DOT_PRODUCT", "DISTANCE") else "Vector"
    ]


def fade_out(tree, source, start, end):
    node = tree.nodes.new("ShaderNodeMapRange")
    node.interpolation_type = "SMOOTHSTEP"
    tree.links.new(source, node.inputs["Value"])
    node.inputs["From Min"].default_value = start
    node.inputs["From Max"].default_value = end
    node.inputs["To Min"].default_value = 1
    node.inputs["To Max"].default_value = 0
    return node.outputs[0]


def ripple_normal(tree, geometry, world, *, filter_sky=False, ripple_loss=None, whitecaps=False,
                  swell=None):
    position = geometry.outputs["Position"]
    view = geometry.outputs["Incoming"]
    base = geometry.outputs["True Normal"]
    cosine = vector(tree, "DOT_PRODUCT", view, base)
    facing = scalar(tree, "LESS_THAN", cosine, 0)
    orientation = scalar(tree, "SUBTRACT", 1, scalar(tree, "MULTIPLY", facing, 2))
    base = vector(tree, "SCALE", base, scale=orientation)
    distance = vector(tree, "DISTANCE", position, tuple(world.eye))
    incidence = scalar(
        tree, "MAXIMUM", scalar(tree, "ABSOLUTE", cosine, 0), GRAZING_COSINE
    )
    pixel_width = scalar(tree, "MULTIPLY", distance, 1 / world.focal)
    normal_over_incidence = vector(
        tree, "SCALE", base, scale=scalar(tree, "DIVIDE", 1, incidence)
    )
    gradient = (0.0, 0.0, 0.0)
    resolved_variance = total_variance = 0.0
    crest = crest_variance = crest_resolved = 0.0
    coverage, threshold, width = world.water_whitecaps if whitecaps else (0.0, 0.0, 0.0)
    for index, (east, north, phase, amplitude) in enumerate(world.water_waves):
        wave = (east, north, 0.0)
        projected = vector(tree, "DOT_PRODUCT", position, wave)
        argument = scalar(tree, "ADD", projected, phase)
        oscillation = scalar(tree, "COSINE", argument, 0)
        frequency = float((east * east + north * north) ** 0.5)
        along_view = vector(tree, "DOT_PRODUCT", view, wave)
        correction = vector(tree, "SCALE", normal_over_incidence, scale=along_view)
        projected_gradient = vector(tree, "SUBTRACT", wave, correction)
        pixel_phase = scalar(
            tree,
            "MULTIPLY",
            vector(tree, "DISTANCE", projected_gradient, (0.0, 0.0, 0.0)),
            pixel_width,
        )
        weight = fade_out(
            tree,
            pixel_phase,
            FILTER_START,
            FILTER_END,
        )
        strength = scalar(
            tree, "MULTIPLY", amplitude, scalar(tree, "MULTIPLY", oscillation, weight)
        )
        gradient = vector(
            tree, "ADD", gradient, vector(tree, "SCALE", wave, scale=strength)
        )
        cap = coverage > 0 and index >= GRAVITY_WAVE_START
        if filter_sky or cap:
            variance = float((amplitude * frequency) ** 2)
            weight_squared = scalar(tree, "MULTIPLY", weight, weight)
            resolved = scalar(tree, "MULTIPLY", variance, weight_squared)
        if filter_sky:
            total_variance += variance
            resolved_variance = scalar(tree, "ADD", resolved_variance, resolved)
        if cap:
            crest_variance += variance
            crest_resolved = scalar(tree, "ADD", crest_resolved, resolved)
            crest = scalar(
                tree, "ADD", crest,
                scalar(tree, "MULTIPLY", scalar(tree, "SINE", argument, 0),
                       scalar(tree, "MULTIPLY", amplitude * frequency, weight)),
            )
    z = vector(tree, "DOT_PRODUCT", base, (0.0, 0.0, 1.0))
    side = scalar(tree, "SIGN", z, 0)
    change = vector(tree, "SCALE", gradient, scale=side)
    unresolved = 0.0
    if total_variance > 0:
        fraction = scalar(tree, "MULTIPLY", resolved_variance, 1 / total_variance)
        unresolved = scalar(tree, "SUBTRACT", 1, fraction)
    retained = scalar(tree, "SUBTRACT", 1, ripple_loss) if ripple_loss is not None else 1.0
    retained_variance = 1.0
    if ripple_loss is not None:
        retained_variance = scalar(tree, "MULTIPLY", retained, retained)
        change = vector(tree, "SCALE", change, scale=retained)
        unresolved = scalar(tree, "MULTIPLY", unresolved, retained_variance)
    if swell is not None:
        change = vector(tree, "ADD", change, vector(tree, "SCALE", swell, scale=side))
    foam = None
    if crest_variance > 0:
        strength = scalar(tree, "MULTIPLY", crest, retained)
        resolved = scalar(tree, "MULTIPLY", crest_resolved, 1 / crest_variance)
        bright = scalar(tree, "SUBTRACT", 1, fade_out(tree, strength, threshold - width,
                                                      threshold + width))
        mix = scalar(tree, "ADD", coverage, scalar(
            tree, "MULTIPLY", resolved, scalar(tree, "SUBTRACT", bright, coverage)
        ))
        foam = scalar(tree, "MULTIPLY", mix, retained_variance)
    normal = vector(tree, "NORMALIZE", vector(tree, "SUBTRACT", base, change))
    return base, normal, unresolved, foam


def warped_window(tree, window, delta, plane, axes):
    mirrored = vector(tree, "REFLECT", delta, tuple(plane.normal))
    uv = tree.nodes.new("ShaderNodeCombineXYZ")
    for axis, direction in zip(("X", "Y"), (axes[0], -axes[1]), strict=True):
        shift = vector(tree, "DOT_PRODUCT", mirrored, tuple(direction))
        capped = scalar(tree, "MAXIMUM", shift, -MAX_REFLECTION_SHIFT)
        tree.links.new(
            scalar(tree, "MINIMUM", capped, MAX_REFLECTION_SHIFT), uv.inputs[axis]
        )
    return vector(tree, "ADD", window, uv.outputs[0])


@contextmanager
def capture_clip(materials, swash_receivers):
    patches = []
    coefficients = []
    film = {material.name: weight for material, weight in swash_receivers}
    try:
        for material in materials:
            tree = material.node_tree
            target = tree.nodes["Material Output"].inputs["Surface"]
            source = target.links[0].from_socket
            nodes = tree.nodes
            position = nodes.new("ShaderNodeNewGeometry")
            normal = nodes.new("ShaderNodeVectorMath")
            normal.operation = "DOT_PRODUCT"
            clip = nodes.new("ShaderNodeMath")
            clip.operation = "LESS_THAN"
            transparent = nodes.new("ShaderNodeBsdfTransparent")
            mix = nodes.new("ShaderNodeMixShader")
            added = [position, normal, clip, transparent, mix]
            patches.append((tree, target, source, added))
            # Keep the existing cut plane and make its own shallow wet
            # receiver transparent to the mirror camera.
            weight = clip.outputs[0]
            threshold = clip.inputs[1]
            if material.name in film:
                cutoff = nodes.new("ShaderNodeValue")
                added.append(cutoff)
                threshold = cutoff.outputs[0]
                tree.links.new(threshold, clip.inputs[1])
                clearance = scalar(tree, "SUBTRACT", normal.outputs["Value"], threshold)
                height = scalar(tree, "SUBTRACT", clearance, LEVEL_TOLERANCE_M / 2)
                depth = scalar(tree, "ABSOLUTE", height, 0)
                match = fade_out(
                    tree, depth, 0.75 * FILM_REFLECTION_TOLERANCE_M, FILM_REFLECTION_TOLERANCE_M,
                )
                receiver = scalar(tree, "MULTIPLY", film[material.name], match)
                weight = scalar(tree, "MAXIMUM", weight, receiver)
                added.extend(socket.node for socket in (clearance, height, depth, match, receiver, weight))
            coefficients.append((normal.inputs[1], threshold))
            tree.links.new(position.outputs["Position"], normal.inputs[0])
            tree.links.new(normal.outputs["Value"], clip.inputs[0])
            tree.links.new(weight, mix.inputs[0])
            tree.links.new(source, mix.inputs[1])
            tree.links.new(transparent.outputs[0], mix.inputs[2])
            tree.links.new(mix.outputs[0], target)
        yield coefficients
    finally:
        for tree, target, source, nodes in patches:
            for node in reversed(nodes):
                tree.nodes.remove(node)
            tree.links.new(source, target)


def mirrored_camera(scene, plane, pose):
    mirror = Matrix(plane.mirror().tolist())
    flip_up = Matrix.Diagonal((1, -1, 1, 1))
    scene.camera.matrix_world = mirror @ pose @ flip_up


def capture_images(scene, geometry, planes, *, compositor=None, swash_receivers=()):
    start = perf_counter()
    settings = scene.render
    format_before = settings.image_settings.file_format
    color_before = settings.image_settings.color_mode
    original = (
        settings.resolution_percentage,
        settings.filepath,
        settings.film_transparent,
    )
    samples = scene.eevee.taa_render_samples
    bpy.context.view_layer.update()
    pose = scene.camera.matrix_world.copy()
    water = [
        obj
        for obj in geometry.objects
        if obj.type == "MESH"
        and any(m.name in WATER_MATERIALS for m in obj.data.materials)
    ]
    visible = [obj.hide_render for obj in water]
    materials = [
        m for m in bpy.data.materials if m.node_tree and m.name not in WATER_MATERIALS
    ]
    images = []
    try:
        scene.eevee.taa_render_samples = 6
        settings.resolution_percentage = 50
        settings.film_transparent = True
        settings.image_settings.file_format = "OPEN_EXR"
        settings.image_settings.color_mode = "RGBA"
        for obj in water:
            obj.hide_render = True
        with (
            TemporaryDirectory(prefix="outshine-vienna-reflection-") as tmp,
            capture_clip(materials, swash_receivers) as clips,
        ):
            for i, plane in enumerate(planes):
                mirrored_camera(scene, plane, pose)
                for normal, threshold in clips:
                    normal.default_value = plane.normal
                    threshold.default_value = -plane.offset - LEVEL_TOLERANCE_M / 2
                with compositor(scene, plane) if compositor else nullcontext():
                    settings.filepath = str(Path(tmp) / f"plane-{i}.exr")
                    if "FINISHED" not in bpy.ops.render.render(
                        write_still=True, scene=scene.name
                    ):
                        raise RuntimeError("EEVEE water capture did not finish")
                image = bpy.data.images.load(settings.filepath)
                image.alpha_mode = "PREMUL"
                image.pack()
                images.append(image)
    finally:
        scene.camera.matrix_world = pose
        settings.resolution_percentage, settings.filepath, settings.film_transparent = (
            original
        )
        settings.image_settings.file_format = format_before
        settings.image_settings.color_mode = color_before
        scene.eevee.taa_render_samples = samples
        for obj, hidden in zip(water, visible, strict=True):
            obj.hide_render = hidden
    return images, perf_counter() - start


def shared_water_shaders(
    tree, sky_image, normal, ray, world, moonlight, filtered_sky, unresolved
):
    nodes, link = tree.nodes, tree.links.new
    original = nodes["Principled BSDF"].inputs["Base Color"]
    body = nodes.new("ShaderNodeBsdfDiffuse")
    if original.is_linked:
        link(original.links[0].from_socket, body.inputs["Color"])
    else:
        body.inputs["Color"].default_value = original.default_value
    link(normal, body.inputs["Normal"])
    return body.outputs[0], sky_reflection(
        tree, sky_image, ray, world, moonlight, filtered_sky, unresolved,
    )


def sky_reflection(tree, sky_image, ray, world, moonlight, filtered_sky=None, unresolved=None):
    nodes, link = tree.nodes, tree.links.new
    sky = nodes.new("ShaderNodeTexEnvironment")
    sky.image = sky_image
    sky.projection = "EQUIRECTANGULAR"
    link(ray, sky.inputs["Vector"])
    radiance = sky.outputs["Color"]
    if filtered_sky is not None:
        filtered = nodes.new("ShaderNodeTexEnvironment")
        filtered.image = filtered_sky
        filtered.projection = "EQUIRECTANGULAR"
        link(ray, filtered.inputs["Vector"])
        mix = nodes.new("ShaderNodeMixRGB")
        link(unresolved, mix.inputs[0])
        link(radiance, mix.inputs[1])
        link(filtered.outputs["Color"], mix.inputs[2])
        radiance = mix.outputs[0]
    if moonlight is not None and max(moonlight) > 0:
        moon = world.celestial.moon
        edge, disk_radiance = reflected_moon_parameters(moon, world.focal, moonlight)
        cosine = vector(tree, "DOT_PRODUCT", ray, tuple(moon.direction))
        disk = scalar(tree, "SUBTRACT", 1, fade_out(tree, cosine, *edge))
        glint = vector(tree, "SCALE", tuple(disk_radiance), scale=disk)
        radiance = vector(tree, "ADD", radiance, glint)
    emission = nodes.new("ShaderNodeEmission")
    link(radiance, emission.inputs["Color"])
    return emission.outputs[0]


def submerged_reflection_colour(
    tree, geometry, world, base, normal, incoming, capture, fallback, light_scale
):
    plane, image = capture
    coordinates = tree.nodes.new("ShaderNodeTexCoord")
    window = vector(tree, "MULTIPLY", coordinates.outputs["Window"], (1, -1, 1))
    window = vector(tree, "ADD", window, (0, 1, 0))
    ray = vector(tree, "REFLECT", incoming, normal)
    flat = vector(tree, "REFLECT", incoming, base)
    delta = vector(tree, "SUBTRACT", ray, flat)
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.extension = "CLIP"
    axes = reflection_axes(world.look, world.focal)
    tree.links.new(warped_window(tree, window, delta, plane, axes), texture.inputs[0])
    position = geometry.outputs["Position"]
    signed = scalar(
        tree,
        "ADD",
        vector(tree, "DOT_PRODUCT", position, tuple(plane.normal)),
        plane.offset,
    )
    error = scalar(tree, "ABSOLUTE", signed, 0)
    match = fade_out(tree, error, 0.75 * LEVEL_TOLERANCE_M, LEVEL_TOLERANCE_M)
    xy = vector(tree, "MULTIPLY", position, (1, 1, 0))
    distance = vector(tree, "DISTANCE", xy, (*world.eye[:2], 0))
    reach = plane.reach_m
    coverage = scalar(
        tree, "MULTIPLY", match, fade_out(tree, distance, 0.8 * reach, reach)
    )
    masked = scalar(tree, "MULTIPLY", texture.outputs["Alpha"], coverage)
    scale = scalar(tree, "DIVIDE", coverage, light_scale)
    reflected = vector(tree, "SCALE", texture.outputs["Color"], scale=scale)
    background = vector(
        tree, "SCALE", fallback, scale=scalar(tree, "SUBTRACT", 1, masked)
    )
    return vector(tree, "ADD", reflected, background)


def apply_submerged_interface(material, world, light_scale=1.0, *, capture=None, ripple_loss=None,
                              surf=(None, None)):
    tree = material.node_tree
    nodes, link = tree.nodes, tree.links.new
    geometry = nodes.new("ShaderNodeNewGeometry")
    coastal_foam, swell = surf
    base, normal, _, _ = ripple_normal(tree, geometry, world, ripple_loss=ripple_loss, swell=swell)
    ray = vector(tree, "SCALE", geometry.outputs["Incoming"], scale=-1)
    exit_ray = vector(tree, "REFRACT", ray, normal, scale=WATER_IOR)
    axes = nodes.new("ShaderNodeSeparateXYZ")
    link(exit_ray, axes.inputs[0])
    sky = nodes.new("ShaderNodeMixRGB")
    sky.use_clamp = True
    link(
        scalar(tree, "MINIMUM", scalar(tree, "DIVIDE", axes.outputs["Z"], 0.7), 1),
        sky.inputs[0],
    )
    sun_up = world.sun[2]
    amount = daylight(sun_up)
    sky.inputs[1].default_value = (*(amount * c for c in SKY_WINDOW_HORIZON), 1)
    sky.inputs[2].default_value = (*(amount * c for c in SKY_WINDOW_ZENITH), 1)
    fresnel = nodes.new("ShaderNodeFresnel")
    fresnel.inputs["IOR"].default_value = WATER_IOR
    link(normal, fresnel.inputs["Normal"])
    colour = nodes.new("ShaderNodeMixRGB")
    link(fresnel.outputs[0], colour.inputs[0])
    link(sky.outputs[0], colour.inputs[1])
    scatter = world.submerged.scatter_radiance(sun_up)
    if capture is None:
        colour.inputs[2].default_value = (*scatter, 1)
    else:
        link(
            submerged_reflection_colour(
                tree,
                geometry,
                world,
                base,
                normal,
                ray,
                capture,
                scatter,
                light_scale,
            ),
            colour.inputs[2],
        )
    emission = nodes.new("ShaderNodeEmission")
    emission.inputs["Strength"].default_value = light_scale
    interface = colour.outputs[0]
    if coastal_foam is not None:
        foam_mix = nodes.new("ShaderNodeMixRGB")
        link(coastal_foam, foam_mix.inputs[0])
        link(interface, foam_mix.inputs[1])
        foam_mix.inputs[2].default_value = (*(amount * c for c in FOAM_UNDERSIDE), 1)
        interface = foam_mix.outputs[0]
    link(interface, emission.inputs["Color"])
    light_path = nodes.new("ShaderNodeLightPath")
    transparent = nodes.new("ShaderNodeBsdfTransparent")
    shadow = nodes.new("ShaderNodeMixShader")
    link(light_path.outputs["Is Shadow Ray"], shadow.inputs[0])
    link(emission.outputs[0], shadow.inputs[1])
    link(transparent.outputs[0], shadow.inputs[2])
    link(shadow.outputs[0], nodes["Material Output"].inputs["Surface"])


def transmitted_body(
    tree, world, image, incoming, normal, base, window, fallback, weight
):
    nodes, link = tree.nodes, tree.links.new
    ray = vector(tree, "REFRACT", incoming, normal, scale=1 / WATER_IOR)
    flat_ray = vector(tree, "REFRACT", incoming, base, scale=1 / WATER_IOR)
    change = vector(tree, "SUBTRACT", ray, flat_ray)
    shift = nodes.new("ShaderNodeCombineXYZ")
    for axis, direction in zip(
        ("X", "Y"), transmission_axes(world.look, world.focal), strict=True
    ):
        offset = vector(tree, "DOT_PRODUCT", change, tuple(direction))
        capped = scalar(tree, "MAXIMUM", offset, -MAX_WARP_UV)
        link(scalar(tree, "MINIMUM", capped, MAX_WARP_UV), shift.inputs[axis])
    samples = []
    for uv in (window, vector(tree, "ADD", window, shift.outputs[0])):
        texture = nodes.new("ShaderNodeTexImage")
        texture.image = image
        texture.extension = "EXTEND"
        link(uv, texture.inputs["Vector"])
        alpha = texture.outputs["Alpha"]
        divisor = scalar(tree, "MAXIMUM", alpha, 1.0e-6)
        colour = vector(
            tree,
            "SCALE",
            texture.outputs["Color"],
            scale=scalar(tree, "DIVIDE", 1, divisor),
        )
        samples.append((colour, alpha))

    (flat, coverage), (warped, shifted_coverage) = samples
    colours = nodes.new("ShaderNodeMixRGB")
    for value, socket in zip(
        (shifted_coverage, flat, warped), colours.inputs, strict=True
    ):
        link(value, socket)
    emission = nodes.new("ShaderNodeEmission")
    link(colours.outputs[0], emission.inputs["Color"])
    mix = nodes.new("ShaderNodeMixShader")
    link(scalar(tree, "MULTIPLY", coverage, weight), mix.inputs[0])
    link(fallback, mix.inputs[1])
    link(emission.outputs[0], mix.inputs[2])
    return mix.outputs[0]


def planar_reflections(
    tree, world, geometry, window, delta, planes, images, shaded, strength, tolerance,
):
    if not planes:
        return shaded
    nodes, link = tree.nodes, tree.links.new
    position = geometry.outputs["Position"]
    axes = reflection_axes(world.look, world.focal)
    horizontal = vector(tree, "MULTIPLY", position, (1, 1, 0))
    distance = vector(tree, "DISTANCE", horizontal, (*world.eye[:2], 0))
    squared = vector(tree, "MULTIPLY", horizontal, horizontal) if any(
        any(plane.curvature) for plane in planes
    ) else None
    errors = []
    for plane in planes:
        height = vector(tree, "DOT_PRODUCT", position, tuple(plane.normal))
        signed = scalar(tree, "ADD", height, plane.offset)
        if any(plane.curvature):
            sag = vector(tree, "DOT_PRODUCT", squared, (*plane.curvature, 0.0))
            signed = scalar(tree, "ADD", signed, sag)
        errors.append(scalar(tree, "ABSOLUTE", signed, 0))
    selection = [1] * len(errors)
    if len(errors) == 2:
        second = scalar(tree, "LESS_THAN", errors[1], errors[0])
        selection = [scalar(tree, "SUBTRACT", 1, second), second]
    for plane, error, belongs, image in zip(
        planes, errors, selection, images, strict=True
    ):
        texture = nodes.new("ShaderNodeTexImage")
        texture.image = image
        texture.extension = "CLIP"
        uv = warped_window(tree, window, delta, plane, axes) if delta is not None else window
        link(uv, texture.inputs[0])
        match = fade_out(tree, error, 0.75 * tolerance, tolerance)
        match = scalar(tree, "MULTIPLY", match, belongs)
        fade = fade_out(tree, distance, 0.8 * plane.reach_m, plane.reach_m)
        match = scalar(tree, "MULTIPLY", match, fade)
        alpha = texture.outputs["Alpha"]
        opacity = scalar(tree, "MULTIPLY", alpha, match)
        mix = nodes.new("ShaderNodeMixShader")
        emission = nodes.new("ShaderNodeEmission")
        straight = nodes.new("ShaderNodeVectorMath")
        straight.operation = "SCALE"
        link(texture.outputs["Color"], straight.inputs[0])
        # Transfer coverage to the shader mix once, including filtered silhouette texels.
        divisor = scalar(tree, "MAXIMUM", alpha, 1.0e-6)
        link(scalar(tree, "DIVIDE", 1, divisor), straight.inputs["Scale"])
        link(straight.outputs[0], emission.inputs["Color"])
        link(scalar(tree, "MULTIPLY", opacity, strength), mix.inputs[0])
        link(shaded, mix.inputs[1])
        link(emission.outputs[0], mix.inputs[2])
        shaded = mix.outputs[0]
    return shaded


def reflection_window(tree, window):
    flipped = vector(tree, "MULTIPLY", window, (1, -1, 1))
    return vector(tree, "ADD", flipped, (0, 1, 0))


def apply_swash_reflection(
    material, weight, world, planes, images, sky_image, moonlight, transmission,
):
    tree = material.node_tree
    nodes, link = tree.nodes, tree.links.new
    geometry = nodes.new("ShaderNodeNewGeometry")
    up = nodes.new("ShaderNodeCombineXYZ")
    up.inputs["Z"].default_value = 1.
    level = up.outputs[0]
    incoming = vector(tree, "SCALE", geometry.outputs["Incoming"], scale=-1)
    ray = vector(tree, "REFLECT", incoming, level)
    if sky_image is None:
        reflected = nodes.new("ShaderNodeBsdfAnisotropic")
        reflected.inputs["Roughness"].default_value = 0.03
        reflected.inputs["Color"].default_value = (1., 1., 1., 1.)
        link(level, reflected.inputs["Normal"])
        shaded = reflected.outputs[0]
    else:
        shaded = sky_reflection(tree, sky_image, ray, world, moonlight)
    coordinates = nodes.new("ShaderNodeTexCoord")
    shaded = planar_reflections(
        tree, world, geometry, reflection_window(tree, coordinates.outputs["Window"]),
        None, planes, images, shaded, 1., FILM_REFLECTION_TOLERANCE_M,
    )
    fresnel = nodes.new("ShaderNodeFresnel")
    fresnel.inputs["IOR"].default_value = WATER_IOR
    link(level, fresnel.inputs["Normal"])
    target = nodes["Material Output"].inputs["Surface"]
    ground = target.links[0].from_socket
    body = ground
    if transmission is not None:
        body = transmitted_body(
            tree, world, transmission, incoming, level, level,
            coordinates.outputs["Window"], body, 1,
        )
    sheet = nodes.new("ShaderNodeMixShader")
    link(fresnel.outputs[0], sheet.inputs[0])
    link(body, sheet.inputs[1])
    link(shaded, sheet.inputs[2])
    mix = nodes.new("ShaderNodeMixShader")
    link(weight, mix.inputs[0])
    link(ground, mix.inputs[1])
    link(sheet.outputs[0], mix.inputs[2])
    link(mix.outputs[0], target)


def apply_reflection(
    material,
    world,
    planes,
    images,
    *,
    sky_image=None,
    filtered_sky=None,
    transmission=None,
    moonlight=None,
    ripple_loss=None,
    surf=(None, None),
):
    tree = material.node_tree
    nodes, link = tree.nodes, tree.links.new
    geometry = nodes.new("ShaderNodeNewGeometry")
    coastal_foam, swell = surf
    base, ripple, unresolved, foam = ripple_normal(
        tree, geometry, world, filter_sky=filtered_sky is not None,
        ripple_loss=ripple_loss, whitecaps=True, swell=swell,
    )
    if coastal_foam is not None:
        foam = coastal_foam if foam is None else scalar(tree, "MAXIMUM", foam, coastal_foam)
    link(ripple, nodes["Principled BSDF"].inputs["Normal"])
    if not planes and sky_image is None and transmission is None and foam is None:
        return
    coordinates = nodes.new("ShaderNodeTexCoord")
    window = reflection_window(tree, coordinates.outputs["Window"])
    incoming = vector(tree, "SCALE", geometry.outputs["Incoming"], scale=-1)
    ray = vector(tree, "REFLECT", incoming, ripple)
    flat_ray = vector(tree, "REFLECT", incoming, base)
    delta = vector(tree, "SUBTRACT", ray, flat_ray)
    fresnel = nodes.new("ShaderNodeFresnel")
    fresnel.inputs["IOR"].default_value = WATER_IOR
    link(ripple, fresnel.inputs["Normal"])
    target = nodes["Material Output"].inputs["Surface"]
    shaded = target.links[0].from_socket
    strength = fresnel.outputs[0]
    if sky_image is not None:
        body, shaded = shared_water_shaders(
            tree, sky_image, ripple, ray, world, moonlight, filtered_sky, unresolved
        )
        strength = 1.
    shaded = planar_reflections(
        tree, world, geometry, window, delta, planes, images, shaded, strength,
        LEVEL_TOLERANCE_M,
    )
    if sky_image is not None:
        if transmission is not None:
            body = transmitted_body(
                tree,
                world,
                transmission,
                incoming,
                ripple,
                base,
                coordinates.outputs["Window"],
                body,
                1,
            )
        mix = nodes.new("ShaderNodeMixShader")
        link(fresnel.outputs[0], mix.inputs[0])
        link(body, mix.inputs[1])
        link(shaded, mix.inputs[2])
        shaded = mix.outputs[0]
    elif transmission is not None:
        weight = scalar(tree, "SUBTRACT", 1, fresnel.outputs[0])
        shaded = transmitted_body(
            tree,
            world,
            transmission,
            incoming,
            ripple,
            base,
            coordinates.outputs["Window"],
            shaded,
            weight,
        )
    if foam is not None:
        diffuse = nodes.new("ShaderNodeBsdfDiffuse")
        diffuse.inputs["Color"].default_value = (*FOAM_SURFACE[0], 1)
        link(base, diffuse.inputs["Normal"])
        mix = nodes.new("ShaderNodeMixShader")
        link(foam, mix.inputs[0])
        link(shaded, mix.inputs[1])
        link(diffuse.outputs[0], mix.inputs[2])
        shaded = mix.outputs[0]
    link(shaded, target)
