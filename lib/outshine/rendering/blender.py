"""Render selected reference views in a single Blender GPU process."""

import json
import sys
from collections import Counter
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace

import bpy
import numpy as np
from mathutils import Vector
from PIL import Image
from shapely import Point

from outshine.geometry.normals import vertex_normals
from outshine.materials.aeolian_sand import BEACH_SAND_SURFACES, SAND_RUT_BASES
from outshine.materials.canopy_material import (
    CANOPY_DETAIL,
    CANOPY_LIGHT_HEIGHT_M,
    CANOPY_SHARED_PATH_COS,
    CANOPY_WARP_STRETCH,
    WOODLAND_LUMA_SCALE,
    canopy_lighting_tile,
    canopy_transfer_texture,
    rooted_lighting,
)
from outshine.materials.channel_bank import (
    CHANNEL_BANK,
    SOIL_WET_ALBEDO_FACTOR,
    SOIL_WET_ROUGHNESS,
)
from outshine.materials.detail_coordinates import (
    METRES_PER_DEGREE,
    UNWARPED_DETAILS,
    VARIED_DETAILS,
    WARP_METRES,
    WAVE_STRETCH,
    WAVES,
)
from outshine.materials.evaporite_mat import EVAPORITE_MAT_BED
from outshine.materials.glazing import GLASS_IOR, PANE_TRANSMISSION, WINDOW_GLAZING
from outshine.materials.ground_detail import (
    BARK_BOX_BLEND,
    BEDROCK_DETAIL,
    FINE_DETAIL_FADE_M,
    MEADOW_DETAIL,
    PLANAR_DETAILS,
    SMOOTH_HEIGHT_DETAILS,
    SURFACE_DETAIL,
    detail_response,
    detail_scale,
    ground_detail,
    surface_detail_scale,
    surface_detail_tint,
    sward_tint,
)
from outshine.materials.leaf_litter import LEAF_LITTER_DETAIL, WOODLAND_RELIEF
from outshine.materials.meadow_material import (
    SWARD_RELIEF_FADE_M,
    SWARD_TINT_FADE_M,
    sward_shadow_tile,
)
from outshine.materials.mineral_finishes import (
    ASPHALT_POLISH,
    REGIONAL_WAVE_WEIGHTS,
    WALK_JOINT,
    aggregate_tint_slope,
    regional_variation,
    regional_waves,
)
from outshine.materials.palette import (
    BACKFACE_REFLECTANCE,
    DIFFUSE_TRANSMISSION,
    EXTERIOR_ENTRANCE_LIGHT_LENS,
    GROUND_BLENDS,
    LANDSCAPE_BLEND,
    LANDSCAPE_SUBSTRATES,
    METALLIC,
    SECONDARY_GROUND_BLENDS,
    SHOULDER_TARGET_BLEND,
    SPECULAR_WEIGHT,
    STONE_MOSS_RGB,
    SUBSTRATE_AREA_BLEND,
    SURFACE_EMISSION,
    SURFACES,
    TREAD_EDGE_BLEND,
    WALK_COVER,
    WALK_DUST_FALLOFF,
    WATER_IOR,
    WATER_MATERIALS,
    surface_emission,
    surface_properties,
)
from outshine.materials.pavement_rain import (
    PAVEMENT_ALBEDO,
    PAVEMENT_BASE,
    wet_pavement_roughness,
)
from outshine.materials.posidonia_matte import MATTE_BED
from outshine.rendering.aurora import visible_aurora
from outshine.rendering.blender_air import (
    capture_without_sun,
    configure_aerial,
    math_node,
    save_linear,
    submerged_reflection,
)
from outshine.rendering.blender_camera import configure_camera
from outshine.rendering.blender_caustics import add_caustic_pass, mix_caustics
from outshine.rendering.blender_cloud import (
    CloudLighting,
    add_cycles_cloud_shadows,
    cloud_reflection,
)
from outshine.rendering.blender_light import (
    add_camera_sky_image,
    add_solar_disk,
    add_spotlights,
    configure_daylight,
    configure_research_view,
)
from outshine.rendering.blender_reflection import (
    apply_reflection,
    apply_submerged_interface,
    apply_swash_reflection,
    capture_images,
    fade_out,
    scalar,
    vector,
)
from outshine.rendering.blender_render import configure_gpu, render_png
from outshine.rendering.blender_transmission import capture_transmission
from outshine.rendering.diffuse_bounce import (
    RECEIVER_REACH_M,
    bake_sun_bounce,
    reflection_index,
    street_receivers,
)
from outshine.rendering.display import (
    DAYLIGHT_BANDS,
    DISPLAY_EXPOSURE_EV,
    daylight_rgb,
    daylight_weight,
    display_parameters,
)
from outshine.rendering.lunar import (
    direct_moonlight,
    lunar_irradiance,
    visible_lunar_image,
)
from outshine.rendering.passage_light import (
    bake_light_probes,
    bake_reference_irradiance,
    near_lower_deck,
)
from outshine.rendering.render_metadata import (
    read_linear_parameters,
    record_render,
    render_parameters,
    write_png_parameters,
)
from outshine.rendering.sky_environment import (
    V_LUMA,
    cloud_veil_radiance,
    environment_path,
    load_environment,
    scene_sky_radiance,
    terrain_airlight,
)
from outshine.rendering.snow import (
    SNOW_COLOUR,
    SNOW_ROUGHNESS,
    SNOW_SLOPE,
    ground_snow,
    snow_radiance,
    visible_snow,
)
from outshine.rendering.stars import visible_stars
from outshine.rendering.street_sky import (
    bake_street_sky,
    capture_probe_diffuse,
    replace_probe_diffuse,
)
from outshine.rendering.water_reflection import reflection_planes
from outshine.rendering.woody_visibility import (
    reference_visibility_test,
    visible_woody_placements,
)
from outshine.terrain.ground_surface import terrain_triangles
from outshine.terrain.land_cover import WEATHERED_CLAY_ROCK
from outshine.terrain.native_tracks import NATIVE_SOIL_ROADS
from outshine.terrain.natural_substrate import SUBSTRATE_PARENTS, SUBSTRATE_SURFACES
from outshine.terrain.sandstone import (
    BEDDED_SANDSTONE_DETAILS,
    BEDDING_AMPLITUDE_M,
    BEDDING_ANGULAR,
    KORBOUS_FRACTURE_DETAIL,
    SANDSTONE_BLENDS,
    WADI_FRACTURE_DETAIL,
    bedding_phase,
    bedding_projection,
)
from outshine.terrain.stone_cover import (
    COLONIZATION_MATERIALS,
    RETAINING_RUNOFF_SURFACE,
    RUNOFF_DROP_M,
    RUNOFF_WARP_M,
    RUNOFF_WAVE_M,
    RUNOFF_WIDTH_M,
    WALL_DEPOSIT_RGB,
    WALL_RUNOFF,
    wall_runoff_drop,
)
from outshine.terrain.volcanic import VOLCANIC_TRACK_BLENDS
from outshine.vegetation.bryophytes import BANK_MOSS, BARK_MOSS, MOSS_MAT
from outshine.vegetation.plant_materials import SMOOTH_PLANT_SURFACES
from outshine.vegetation.plants.nothofagus import nitida
from outshine.vegetation.regional_canopy import crown_batches
from outshine.water.bed_outcrops import OUTCROP_BED_MATERIAL
from outshine.water.optics import BED_ALBEDO, BED_MATERIAL
from outshine.water.shore_substrate import (
    CRUST_GRAIN,
    MINERAL_CRUST,
    MINERAL_GRAVEL,
)
from outshine.water.surveyed_reef import REEF_BED_MATERIALS
from outshine.water.swash import FOAM_SURFACE
from outshine.water.waves import filter_water_sky
from outshine.world.view import CAMERA_CLIP_FAR_M

SUN_SHADOW_MIN_TEXEL_M = 0.016
CYCLES_REFERENCE_SAMPLES = 128
CYCLES_NOISE_THRESHOLD = 0.025
DETAIL_DOMAIN = "Outshine natural material coordinates"
WALK_DEPOSIT_NODE = "Walk soil cover"
LANDSCAPE_SUBSTRATE_NODE = "Landscape substrate"


def configure_detail_domain(frame):
    graph = bpy.data.node_groups.new(DETAIL_DOMAIN, "ShaderNodeTree")
    graph["origin"] = tuple(frame.origin)
    graph["scale"] = tuple(frame.scale)
    graph.interface.new_socket(
        name="Position", in_out="INPUT", socket_type="NodeSocketVector"
    )
    for name in ("Fine", "Broad", "Canopy", "Metric", "Mineral"):
        graph.interface.new_socket(
            name=name, in_out="OUTPUT", socket_type="NodeSocketVector"
        )
    nodes = graph.nodes
    link = graph.links.new
    coordinates = nodes.new("NodeGroupInput")
    output = nodes.new("NodeGroupOutput")
    metric = nodes.new("ShaderNodeVectorMath")
    metric.operation = "MULTIPLY"
    metric.inputs[1].default_value = tuple(frame.scale)
    link(coordinates.outputs["Position"], metric.inputs[0])
    link(metric.outputs["Vector"], output.inputs["Metric"])
    for name, stretch in zip(
        ("Fine", "Broad", "Canopy"), (*WAVE_STRETCH, CANOPY_WARP_STRETCH), strict=True,
    ):
        displacement = nodes.new("ShaderNodeCombineXYZ")
        for axis, (wave, phase, amplitude) in enumerate(
            zip(
                WAVES / stretch,
                frame.phase(stretch),
                WARP_METRES * stretch,
                strict=True,
            )
        ):
            projection = nodes.new("ShaderNodeVectorMath")
            projection.operation = "DOT_PRODUCT"
            link(metric.outputs["Vector"], projection.inputs[0])
            projection.inputs[1].default_value = tuple(wave)
            shift = nodes.new("ShaderNodeMath")
            shift.operation = "ADD"
            link(projection.outputs["Value"], shift.inputs[0])
            shift.inputs[1].default_value = float(phase)
            sine = nodes.new("ShaderNodeMath")
            sine.operation = "SINE"
            link(shift.outputs[0], sine.inputs[0])
            weight = nodes.new("ShaderNodeMath")
            weight.operation = "MULTIPLY"
            link(sine.outputs[0], weight.inputs[0])
            weight.inputs[1].default_value = float(amplitude)
            link(weight.outputs[0], displacement.inputs[axis])
        warped = nodes.new("ShaderNodeVectorMath")
        warped.operation = "ADD"
        link(metric.outputs["Vector"], warped.inputs[0])
        link(displacement.outputs["Vector"], warped.inputs[1])
        link(warped.outputs["Vector"], output.inputs[name])
    field = nodes.new("ShaderNodeCombineXYZ")
    waves, phases = regional_waves(frame, METRES_PER_DEGREE)
    signals = []
    for (east, north), phase in zip(waves, phases, strict=True):
        projection = nodes.new("ShaderNodeVectorMath")
        projection.operation = "DOT_PRODUCT"
        projection.inputs[1].default_value = (east, north, 0)
        link(coordinates.outputs["Position"], projection.inputs[0])
        angle = scalar(graph, "ADD", projection.outputs["Value"], phase)
        signal = nodes.new("ShaderNodeMath")
        signal.operation = "SINE"
        link(angle, signal.inputs[0])
        signals.append(signal.outputs[0])
    first, second = REGIONAL_WAVE_WEIGHTS
    for axis, (a, b) in enumerate(zip(signals, signals[1:] + signals[:1], strict=True)):
        component = scalar(
            graph, "ADD", scalar(graph, "MULTIPLY", a, first),
            scalar(graph, "MULTIPLY", b, second),
        )
        link(component, field.inputs[axis])
    link(field.outputs["Vector"], output.inputs["Mineral"])


def bedding_height(nodes, link, position, gradient, datum):
    projection = nodes.new("ShaderNodeVectorMath")
    projection.operation = "DOT_PRODUCT"
    projection.inputs[1].default_value = tuple(gradient)
    link(position, projection.inputs[0])
    stratigraphic_height = projection.outputs["Value"]
    height = stratigraphic_height
    for angular, phase, amplitude in zip(
        BEDDING_ANGULAR, bedding_phase(datum), BEDDING_AMPLITUDE_M, strict=True
    ):
        angle = nodes.new("ShaderNodeMath")
        angle.operation = "MULTIPLY_ADD"
        link(stratigraphic_height, angle.inputs[0])
        angle.inputs[1].default_value = float(angular)
        angle.inputs[2].default_value = float(phase)
        sine = nodes.new("ShaderNodeMath")
        sine.operation = "SINE"
        link(angle.outputs[0], sine.inputs[0])
        shift = nodes.new("ShaderNodeMath")
        shift.operation = "MULTIPLY_ADD"
        link(sine.outputs[0], shift.inputs[0])
        shift.inputs[1].default_value = float(amplitude)
        link(height, shift.inputs[2])
        height = shift.outputs[0]
    return height


def material_detail_image(name):
    image_name = f"Outshine detail {name}"
    image = bpy.data.images.get(image_name)
    if image is None:
        pixels = ground_detail(name)
        size = pixels.shape[0]
        image = bpy.data.images.new(
            image_name, width=size, height=size, float_buffer=True
        )
        image.colorspace_settings.name = "Non-Color"
        image.alpha_mode = "CHANNEL_PACKED"
        image.pixels.foreach_set(pixels.ravel())
    return image


def detail_texels(material, name, *, bands=("Fine", "Broad"), world_variation=False):
    image = material_detail_image(name)
    nodes = material.node_tree.nodes
    link = material.node_tree.links.new
    position = nodes.new("ShaderNodeNewGeometry").outputs["Position"]
    coordinate_group = bpy.data.node_groups.get(DETAIL_DOMAIN)
    varied = (name in VARIED_DETAILS or world_variation) and coordinate_group is not None
    if varied:
        domain = nodes.new("ShaderNodeGroup")
        domain.node_tree = coordinate_group
        link(position, domain.inputs["Position"])
    planar = name in PLANAR_DETAILS
    bedded = name in BEDDED_SANDSTONE_DETAILS
    if bedded:
        origin = coordinate_group["origin"] if varied else (0, 0, 0)
        scale = coordinate_group["scale"] if varied else (1, 1, 1)
        gradient, datum = bedding_projection(name, origin, scale)
        bedding = bedding_height(nodes, link, position, gradient, datum)
    if planar and name != CANOPY_DETAIL:
        axes = nodes.new("ShaderNodeVectorRotate")
        axes.rotation_type = "Z_AXIS"
        axes.inputs["Angle"].default_value = np.pi / 2
        link(position, axes.inputs["Vector"])
        position = axes.outputs["Vector"]
    fine_span, macro_span, _ = detail_scale(name)
    texels = []
    for band in bands:
        span = fine_span if band == "Fine" else macro_span
        sample_position = position
        if varied:
            phase = nodes.new("ShaderNodeVectorMath")
            phase.operation = "ADD"
            phase.inputs[1].default_value = tuple(
                np.remainder(coordinate_group["origin"], span)
            )
            coordinates = "Metric" if name in UNWARPED_DETAILS else band
            if name == CANOPY_DETAIL:
                coordinates = "Canopy"
            link(domain.outputs[coordinates], phase.inputs[0])
            sample_position = phase.outputs["Vector"]
        if bedded:
            # Side projections follow the beds, including on shallow slopes.
            along = nodes.new("ShaderNodeVectorMath")
            along.operation = "DOT_PRODUCT"
            along.inputs[1].default_value = (1, 1, 0)
            link(sample_position, along.inputs[0])
            height = nodes.new("ShaderNodeMath")
            height.operation = "ADD"
            height.inputs[1].default_value = datum % span
            link(bedding, height.inputs[0])
            section = nodes.new("ShaderNodeCombineXYZ")
            link(along.outputs["Value"], section.inputs["X"])
            link(height.outputs[0], section.inputs["Y"])
            sample_position = section.outputs["Vector"]
        if name in (CANOPY_DETAIL, WOODLAND_RELIEF) or (planar and varied and world_variation):
            axes = nodes.new("ShaderNodeVectorRotate")
            axes.rotation_type = "Z_AXIS"
            axes.inputs["Angle"].default_value = np.pi / 2
            link(sample_position, axes.inputs["Vector"])
            sample_position = axes.outputs["Vector"]
        coords = nodes.new("ShaderNodeVectorMath")
        coords.operation = "SCALE"
        coords.inputs["Scale"].default_value = 1 / span
        link(sample_position, coords.inputs[0])
        sampler = nodes.new("ShaderNodeTexImage")
        sampler.image = image
        sampler.projection = (
            "FLAT" if planar or bedded or name == WOODLAND_RELIEF else "BOX"
        )
        if name.endswith(" bark") or name in (
            "granodiorite",
            BEDROCK_DETAIL,
            "summit granite",
            WADI_FRACTURE_DETAIL,
            KORBOUS_FRACTURE_DETAIL,
        ):
            sampler.projection_blend = BARK_BOX_BLEND
        link(coords.outputs["Vector"], sampler.inputs["Vector"])
        texels.append(sampler)
    return texels


def mineral_region_inputs(material, name):
    gains = regional_variation(name)
    domain = bpy.data.node_groups.get(DETAIL_DOMAIN)
    if not any(gains) or domain is None:
        return 0.0, 0.0, 0.0
    tree = material.node_tree
    sampler = tree.nodes.new("ShaderNodeGroup")
    sampler.node_tree = domain
    position = tree.nodes.new("ShaderNodeNewGeometry").outputs["Position"]
    tree.links.new(position, sampler.inputs["Position"])
    response = tree.nodes.new("ShaderNodeVectorMath")
    response.operation = "MULTIPLY"
    tree.links.new(sampler.outputs["Mineral"], response.inputs[0])
    response.inputs[1].default_value = gains
    channels = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(response.outputs["Vector"], channels.inputs[0])
    return tuple(channels.outputs)


def detail_nodes(material, name, colour, base_roughness, surface):
    tree = material.node_tree
    nodes = material.node_tree.nodes
    link = material.node_tree.links.new
    detail, macro = detail_texels(material, name)
    regional_tone, regional_aggregate, regional_roughness = mineral_region_inputs(material, name)
    packed, accent = detail.outputs["Color"], detail.outputs["Alpha"]
    if start := FINE_DETAIL_FADE_M.get(name):
        distance = nodes.new("ShaderNodeCameraData").outputs["View Distance"]
        fade = nodes.new("ShaderNodeMapRange")
        fade.clamp = True
        fade.interpolation_type = "SMOOTHSTEP"
        fade.inputs["From Min"].default_value = start
        fade.inputs["From Max"].default_value = 2 * start
        link(distance, fade.inputs["Value"])
        packed_mix = nodes.new("ShaderNodeMixRGB")
        packed_mix.inputs[2].default_value = (0.5, 0.9, 0.5, 1)
        link(fade.outputs[0], packed_mix.inputs[0])
        link(packed, packed_mix.inputs[1])
        packed = packed_mix.outputs[0]
        alpha_mix = nodes.new("ShaderNodeMix")
        alpha_mix.data_type = "FLOAT"
        alpha_mix.inputs[3].default_value = 0.5
        link(fade.outputs[0], alpha_mix.inputs[0])
        link(accent, alpha_mix.inputs[2])
        accent = alpha_mix.outputs[0]
    channels = nodes.new("ShaderNodeSeparateColor")
    link(packed, channels.inputs["Color"])
    variance = nodes.new("ShaderNodeMath")
    variance.operation = "MULTIPLY_ADD"
    link(macro.outputs["Alpha"], variance.inputs[0])
    albedo_bias, albedo_variation, roughness_variation, roughness_bias = detail_response(
        name, base_roughness
    )
    variance.inputs[1].default_value = albedo_variation
    variance.inputs[2].default_value = albedo_bias
    roughness = channels.outputs["Green"]
    if roughness_variation or roughness_bias:
        finish = nodes.new("ShaderNodeMath")
        finish.operation = "MULTIPLY_ADD"
        link(macro.outputs["Alpha"], finish.inputs[0])
        finish.inputs[1].default_value = roughness_variation
        finish.inputs[2].default_value = roughness_bias - 0.5 * roughness_variation
        rough = nodes.new("ShaderNodeMath")
        rough.operation = "ADD"
        rough.use_clamp = True
        link(
            scalar(tree, "ADD", finish.outputs[0], regional_roughness)
            if regional_roughness else finish.outputs[0],
            rough.inputs[0],
        )
        link(roughness, rough.inputs[1])
        roughness = rough.outputs[0]
    tint = nodes.new("ShaderNodeMath")
    tint.operation = "MULTIPLY"
    if name == CANOPY_DETAIL:
        tint.name = "Regional canopy reflectance"
    link(channels.outputs["Red"], tint.inputs[0])
    tint_factor = variance.outputs[0]
    if regional_tone:
        tint_factor = scalar(tree, "MULTIPLY", tint_factor, scalar(tree, "ADD", 1, regional_tone))
    link(tint_factor, tint.inputs[1])
    base = nodes.new("ShaderNodeVectorMath")
    base.operation = "SCALE"
    base.inputs[0].default_value = colour
    link(tint.outputs[0], base.inputs["Scale"])
    reflectance = base.outputs["Vector"]
    aggregate = aggregate_tint_slope(name)
    if any(aggregate):
        pigment = nodes.new("ShaderNodeVectorMath")
        pigment.operation = "MULTIPLY_ADD"
        pigment.inputs[1].default_value = aggregate
        pigment.inputs[2].default_value = tuple(1 - 0.5 * channel for channel in aggregate)
        composition = macro.outputs["Alpha"]
        if regional_aggregate:
            composition = scalar(tree, "ADD", composition, regional_aggregate)
        link(composition, pigment.inputs[0])
        mixture = nodes.new("ShaderNodeVectorMath")
        mixture.operation = "MULTIPLY"
        link(pigment.outputs["Vector"], mixture.inputs[0])
        link(reflectance, mixture.inputs[1])
        reflectance = mixture.outputs["Vector"]
    if pigment_tint := surface_detail_tint(name, surface):
        pigment = nodes.new("ShaderNodeMixRGB")
        pigment.blend_type = "MULTIPLY"
        pigment.inputs[2].default_value = (*pigment_tint, 1)
        link(accent, pigment.inputs[0])
        link(reflectance, pigment.inputs[1])
        reflectance = pigment.outputs["Color"]
    relief = nodes.new("ShaderNodeMath")
    relief.operation = "MULTIPLY_ADD"
    height = surface_detail_scale(name, surface)[2]
    height_channel = channels.outputs["Blue"]
    if name in SMOOTH_HEIGHT_DETAILS:
        # The slope of a linearly filtered height jumps at the texel boundaries.
        height_sampler = nodes.new("ShaderNodeTexImage")
        height_sampler.image = detail.image
        height_sampler.projection = detail.projection
        height_sampler.interpolation = "Cubic"
        link(detail.inputs["Vector"].links[0].from_socket, height_sampler.inputs["Vector"])
        height_channels = nodes.new("ShaderNodeSeparateColor")
        link(height_sampler.outputs["Color"], height_channels.inputs["Color"])
        height_channel = height_channels.outputs["Blue"]
    link(height_channel, relief.inputs[0])
    relief.inputs[1].default_value = height
    relief.inputs[2].default_value = -0.5 * height
    combined_height = relief.outputs[0]
    if name == LEAF_LITTER_DETAIL:
        (woodland,) = detail_texels(material, WOODLAND_RELIEF, bands=("Broad",))
        elevation = nodes.new("ShaderNodeSeparateColor")
        link(woodland.outputs["Color"], elevation.inputs["Color"])
        add = nodes.new("ShaderNodeMath")
        add.operation = "ADD"
        link(combined_height, add.inputs[0])
        link(elevation.outputs["Red"], add.inputs[1])
        combined_height = add.outputs[0]
    return (
        reflectance,
        roughness,
        combined_height,
        accent,
    )


def blend_stone_cover(material, target, edge, colour, roughness, height):
    nodes = material.node_tree.nodes
    link = material.node_tree.links.new
    detail, _ = detail_texels(material, target)
    channels = nodes.new("ShaderNodeSeparateColor")
    link(detail.outputs["Color"], channels.inputs[0])
    weight = nodes.new("ShaderNodeMath")
    weight.operation = "MULTIPLY"
    link(edge, weight.inputs[0])
    link(detail.outputs["Alpha"], weight.inputs[1])
    pigment = nodes.new("ShaderNodeMixRGB")
    pigment.inputs[1].default_value = (*SURFACES[target][0], 1)
    pigment.inputs[2].default_value = (*STONE_MOSS_RGB, 1)
    link(channels.outputs["Green"], pigment.inputs[0])
    brightness = nodes.new("ShaderNodeMath")
    brightness.operation = "MULTIPLY"
    brightness.inputs[1].default_value = 2
    link(channels.outputs["Red"], brightness.inputs[0])
    albedo = nodes.new("ShaderNodeVectorMath")
    albedo.operation = "SCALE"
    link(pigment.outputs[0], albedo.inputs[0])
    link(brightness.outputs[0], albedo.inputs["Scale"])
    reflectance = nodes.new("ShaderNodeMixRGB")
    link(weight.outputs[0], reflectance.inputs[0])
    link(colour, reflectance.inputs[1])
    link(albedo.outputs["Vector"], reflectance.inputs[2])
    surface_roughness = nodes.new("ShaderNodeMix")
    surface_roughness.data_type = "FLOAT"
    link(weight.outputs[0], surface_roughness.inputs[0])
    link(roughness, surface_roughness.inputs[2])
    surface_roughness.inputs[3].default_value = SURFACES[target][1]
    relief = nodes.new("ShaderNodeMath")
    relief.operation = "MULTIPLY_ADD"
    relief.inputs[1].default_value = detail_scale(target)[2]
    relief.inputs[2].default_value = -0.5 * relief.inputs[1].default_value
    link(channels.outputs["Blue"], relief.inputs[0])
    combined_height = nodes.new("ShaderNodeMath")
    combined_height.operation = "MULTIPLY_ADD"
    link(relief.outputs[0], combined_height.inputs[0])
    link(weight.outputs[0], combined_height.inputs[1])
    link(height, combined_height.inputs[2])
    return (
        reflectance.outputs[0],
        surface_roughness.outputs[0],
        combined_height.outputs[0],
        edge,
    )


def ground_blend_mask(material, attribute, *, area_weighted=False):
    nodes = material.node_tree.nodes
    link = material.node_tree.links.new
    mask = nodes.new("ShaderNodeAttribute")
    mask.attribute_name = attribute
    if area_weighted:
        return mask.outputs["Fac"]
    edge = nodes.new("ShaderNodeMapRange")
    edge.interpolation_type = "SMOOTHSTEP"
    link(mask.outputs["Fac"], edge.inputs["Value"])
    return edge.outputs[0]


def ground_blend_fields(material, target, edge, *, area_weighted=False, walk=False):
    colour, roughness = SURFACES[target]
    ground, ground_roughness, ground_height, variation = detail_nodes(
        material, SURFACE_DETAIL[target], colour, roughness, target
    )
    if area_weighted:
        return (ground, ground_roughness, ground_height), edge
    tree = material.node_tree
    if walk:
        base, gain, relief, minimum = WALK_DUST_FALLOFF
        exponent = math_node(tree, "MULTIPLY_ADD", variation, gain, base)
        exponent = math_node(tree, "MULTIPLY_ADD", ground_height, relief, exponent)
        exponent = math_node(tree, "MAXIMUM", minimum, exponent)
    else:
        exponent = math_node(tree, "MULTIPLY_ADD", variation, -0.70, 1.35)
    weight = math_node(tree, "POWER", edge, exponent)
    if walk:
        weight.node.name = WALK_DEPOSIT_NODE
    return (ground, ground_roughness, ground_height), weight


def mix_ground_fields(material, factor, interior, exterior):
    nodes = material.node_tree.nodes
    link = material.node_tree.links.new
    mix = nodes.new("ShaderNodeMixRGB")
    link(factor, mix.inputs[0])
    link(interior[0], mix.inputs[1])
    link(exterior[0], mix.inputs[2])
    properties = [mix.outputs[0]]
    for inner, outer in zip(interior[1:], exterior[1:], strict=True):
        blend = nodes.new("ShaderNodeMix")
        blend.data_type = "FLOAT"
        link(factor, blend.inputs[0])
        link(inner, blend.inputs[2])
        link(outer, blend.inputs[3])
        properties.append(blend.outputs[0])
    return tuple(properties)


def blend_ground(material, target, colour, roughness, height, surface):
    secondary = SECONDARY_GROUND_BLENDS.get(surface)
    area_weighted = secondary is not None and secondary[1] == SUBSTRATE_AREA_BLEND
    edge = ground_blend_mask(material, "ground blend", area_weighted=area_weighted)
    if target in COLONIZATION_MATERIALS:
        *combined, _ = blend_stone_cover(material, target, edge, colour, roughness, height)
        if secondary is None:
            return (*combined, edge)
        target, _ = secondary
        secondary_edge = ground_blend_mask(material, "ground secondary blend")
        field, weight_secondary = ground_blend_fields(material, target, secondary_edge)
        return (*mix_ground_fields(material, weight_secondary, combined, field), edge)
    interior = (colour, roughness, height)
    if surface == SUBSTRATE_SURFACES["ground"]:
        litter = ground_blend_mask(material, "litter cover", area_weighted=True)
        fields, _ = ground_blend_fields(material, "forest floor", litter, area_weighted=True)
        interior = mix_ground_fields(material, litter, interior, fields)
    exterior, weight = ground_blend_fields(
        material, target, edge, area_weighted=area_weighted, walk=surface in WALK_COVER,
    )
    if secondary is None:
        return (*mix_ground_fields(material, weight, interior, exterior), edge)
    target, mode = secondary
    secondary_edge = ground_blend_mask(material, "ground secondary blend", area_weighted=area_weighted)
    field, weight_secondary = ground_blend_fields(material, target, secondary_edge, area_weighted=area_weighted)
    if area_weighted:
        tree = material.node_tree
        mineral = scalar(tree, "ADD", edge, secondary_edge)
        fragment_share = scalar(tree, "DIVIDE", secondary_edge, mineral)
        exterior = mix_ground_fields(material, fragment_share, exterior, field)
        return (*mix_ground_fields(material, mineral, interior, exterior), edge)
    if mode == SHOULDER_TARGET_BLEND:
        exterior = mix_ground_fields(material, weight_secondary, exterior, field)
        return (*mix_ground_fields(material, weight, interior, exterior), edge)
    combined = mix_ground_fields(material, weight, interior, exterior)
    if surface in LANDSCAPE_SUBSTRATES:
        combined[0].node.name = LANDSCAPE_SUBSTRATE_NODE
    return (*mix_ground_fields(material, weight_secondary, combined, field), edge)


def wall_runoff_tint(material, reflectance):
    nodes = material.node_tree.nodes
    link = material.node_tree.links.new
    geometry = nodes.new("ShaderNodeNewGeometry")
    domain = bpy.data.node_groups.get(DETAIL_DOMAIN)
    scale = domain["scale"] if domain else (1, 1, 1)
    origin = domain["origin"] if domain else (0, 0, 0)
    position = geometry.outputs["Position"]
    horizontal = nodes.new("ShaderNodeVectorMath")
    horizontal.operation = "MULTIPLY_ADD"
    horizontal.inputs[1].default_value = tuple(np.asarray(scale) / RUNOFF_WIDTH_M)
    horizontal.inputs[2].default_value = tuple(np.remainder(origin, RUNOFF_WIDTH_M) / RUNOFF_WIDTH_M)
    link(position, horizontal.inputs[0])
    wave = nodes.new("ShaderNodeVectorMath")
    wave.operation = "MULTIPLY_ADD"
    wave.inputs[1].default_value = tuple(np.asarray(scale) / RUNOFF_WAVE_M)
    wave.inputs[2].default_value = tuple(
        np.remainder(np.asarray(origin) / RUNOFF_WAVE_M, 2 * np.pi)
    )
    link(position, wave.inputs[0])
    phase = nodes.new("ShaderNodeVectorMath")
    phase.operation = "SINE"
    link(wave.outputs[0], phase.inputs[0])
    anchor = nodes.new("ShaderNodeVectorMath")
    anchor.operation = "MULTIPLY_ADD"
    anchor.inputs[1].default_value = (RUNOFF_WARP_M / RUNOFF_WIDTH_M,) * 3
    link(phase.outputs[0], anchor.inputs[0])
    link(horizontal.outputs[0], anchor.inputs[2])
    xy = nodes.new("ShaderNodeSeparateXYZ")
    link(anchor.outputs[0], xy.inputs[0])
    attr = nodes.new("ShaderNodeAttribute")
    attr.attribute_name = "wall runoff drop"
    drop = nodes.new("ShaderNodeMapRange")
    drop.inputs["From Max"].default_value = RUNOFF_DROP_M
    drop.inputs["To Min"].default_value = 0.001
    drop.inputs["To Max"].default_value = 0.999
    link(attr.outputs["Fac"], drop.inputs["Value"])
    section = nodes.new("ShaderNodeCombineXYZ")
    link(xy.outputs["X"], section.inputs["X"])
    link(xy.outputs["Y"], section.inputs["Y"])
    link(drop.outputs[0], section.inputs["Z"])
    sampler = nodes.new("ShaderNodeTexImage")
    sampler.image = material_detail_image(WALL_RUNOFF)
    sampler.projection = "BOX"
    link(section.outputs[0], sampler.inputs["Vector"])
    axis = nodes.new("ShaderNodeSeparateXYZ")
    link(geometry.outputs["True Normal"], axis.inputs[0])
    up = nodes.new("ShaderNodeMath")
    up.operation = "ABSOLUTE"
    link(axis.outputs["Z"], up.inputs[0])
    vertical = nodes.new("ShaderNodeMath")
    vertical.operation = "LESS_THAN"
    vertical.inputs[1].default_value = 0.25
    link(up.outputs[0], vertical.inputs[0])
    stain = nodes.new("ShaderNodeMath")
    stain.operation = "MULTIPLY"
    link(vertical.outputs[0], stain.inputs[0])
    link(sampler.outputs["Color"], stain.inputs[1])
    response = nodes.new("ShaderNodeMath")
    response.operation = "MULTIPLY_ADD"
    response.inputs[1].default_value = -0.70
    response.inputs[2].default_value = 1.0
    link(stain.outputs[0], response.inputs[0])
    colour = nodes.new("ShaderNodeVectorMath")
    colour.operation = "SCALE"
    link(reflectance, colour.inputs[0])
    link(response.outputs[0], colour.inputs["Scale"])
    return colour.outputs[0]


def damp_channel_bank(material, reflectance, roughness):
    nodes = material.node_tree.nodes
    link = material.node_tree.links.new
    moisture = ground_blend_mask(material, "ground blend")
    attenuation = nodes.new("ShaderNodeMath")
    attenuation.operation = "MULTIPLY_ADD"
    attenuation.inputs[1].default_value = SOIL_WET_ALBEDO_FACTOR - 1
    attenuation.inputs[2].default_value = 1
    link(moisture, attenuation.inputs[0])
    pigment = nodes.new("ShaderNodeVectorMath")
    pigment.operation = "SCALE"
    link(reflectance, pigment.inputs[0])
    link(attenuation.outputs[0], pigment.inputs["Scale"])
    finish = nodes.new("ShaderNodeMix")
    finish.data_type = "FLOAT"
    link(moisture, finish.inputs[0])
    link(roughness, finish.inputs[2])
    finish.inputs[3].default_value = SOIL_WET_ROUGHNESS
    return pigment.outputs["Vector"], finish.outputs[0]


def apply_detail(material, bsdf, name, colour, base_roughness, ground_target, surface):
    nodes = material.node_tree.nodes
    link = material.node_tree.links.new
    if name is None:
        reflectance = nodes.new("ShaderNodeRGB").outputs[0]
        reflectance.default_value = (*colour, 1)
        roughness = nodes.new("ShaderNodeValue").outputs[0]
        roughness.default_value = base_roughness
        height = nodes.new("ShaderNodeValue").outputs[0]
    else:
        reflectance, roughness, height, _ = detail_nodes(
            material, name, colour, base_roughness, surface
        )
    if name == "asphalt":
        tree = material.node_tree
        wear = ground_blend_mask(material, "ground secondary blend", area_weighted=True)
        darkening, smoothing = ASPHALT_POLISH
        gain = scalar(tree, "SUBTRACT", 1, scalar(tree, "MULTIPLY", darkening, wear))
        reflectance = vector(tree, "SCALE", reflectance, scale=gain)
        roughness = scalar(
            tree, "SUBTRACT", roughness, scalar(tree, "MULTIPLY", smoothing, wear)
        )
    if surface == "sidewalk":
        tree = material.node_tree
        station = ground_blend_mask(material, "ground secondary blend", area_weighted=True)
        phase = scalar(tree, "FRACT", station, 0)
        gap = scalar(tree, "ABSOLUTE", scalar(tree, "SUBTRACT", phase, 0.5), 0)
        joint = nodes.new("ShaderNodeMapRange")
        joint.interpolation_type = "SMOOTHSTEP"
        joint.inputs["From Max"].default_value = WALK_JOINT.width_fraction
        joint.inputs["To Min"].default_value = 1
        joint.inputs["To Max"].default_value = 0
        link(gap, joint.inputs["Value"])
        weight = joint.outputs[0]
        gain = scalar(tree, "SUBTRACT", 1, scalar(tree, "MULTIPLY", WALK_JOINT.darkening, weight))
        reflectance = vector(tree, "SCALE", reflectance, scale=gain)
        delta = scalar(tree, "SUBTRACT", WALK_JOINT.roughness, roughness)
        roughness = scalar(tree, "ADD", roughness, scalar(tree, "MULTIPLY", weight, delta))
        height = scalar(tree, "SUBTRACT", height, scalar(tree, "MULTIPLY", WALK_JOINT.depth_m, weight))
    if surface == RETAINING_RUNOFF_SURFACE:
        reflectance = wall_runoff_tint(material, reflectance)
        deposit = nodes.new("ShaderNodeMixRGB")
        link(ground_blend_mask(material, "wall mineral deposit"), deposit.inputs[0])
        link(reflectance, deposit.inputs[1])
        deposit.inputs[2].default_value = (*WALL_DEPOSIT_RGB, 1)
        reflectance = deposit.outputs[0]
    if surface == CHANNEL_BANK:
        reflectance, roughness = damp_channel_bank(material, reflectance, roughness)
    if ground_target is not None:
        reflectance, roughness, height, coverage = blend_ground(
            material, ground_target, reflectance, roughness, height, surface
        )
    link(reflectance, bsdf.inputs["Base Color"])
    link(roughness, bsdf.inputs["Roughness"])
    bump = nodes.new("ShaderNodeBump")
    if name == CANOPY_DETAIL:
        bump.name = "Regional canopy relief"
    bump.inputs["Distance"].default_value = 1.0
    overlay = SURFACE_DETAIL.get(ground_target)
    if name in SMOOTH_HEIGHT_DETAILS or overlay in SMOOTH_HEIGHT_DETAILS:
        bump.inputs["Filter Width"].default_value = 1.0
    link(height, bump.inputs["Height"])
    if overlay in BEDDED_SANDSTONE_DETAILS:
        geometry = nodes.new("ShaderNodeNewGeometry")
        normal = nodes.new("ShaderNodeMix")
        normal.data_type = "VECTOR"
        link(coverage, normal.inputs[0])
        link(geometry.outputs["True Normal"], normal.inputs[4])
        link(geometry.outputs["Normal"], normal.inputs[5])
        link(normal.outputs[1], bump.inputs["Normal"])
    link(bump.outputs["Normal"], bsdf.inputs["Normal"])


def surface_material(name):
    material = bpy.data.materials.get(name)
    if material:
        return material
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    bsdf = material.node_tree.nodes["Principled BSDF"]
    base, colour, roughness = surface_properties(name)
    bsdf.inputs["Base Color"].default_value = (*colour, 1)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = METALLIC.get(name, 0.0)
    if emission := SURFACE_EMISSION.get(name):
        tree = material.node_tree
        path = tree.nodes.new("ShaderNodeLightPath")
        bsdf.inputs["Emission Color"].default_value = (*emission, 1)
        tree.links.new(path.outputs["Is Camera Ray"], bsdf.inputs["Emission Strength"])
    if name in SPECULAR_WEIGHT:
        bsdf.inputs["Specular IOR Level"].default_value = 0.5 * SPECULAR_WEIGHT[name]
    if base in ("glass", WINDOW_GLAZING):
        tree = material.node_tree
        fresnel = tree.nodes.new("ShaderNodeFresnel")
        back = tree.nodes.new("ShaderNodeNewGeometry").outputs["Backfacing"]
        # Both sides of this sheet receive rays from air.
        reverse_eta = scalar(tree, "MULTIPLY", back, 1 / GLASS_IOR - GLASS_IOR)
        tree.links.new(
            scalar(tree, "ADD", GLASS_IOR, reverse_eta), fresnel.inputs["IOR"]
        )
        interface = fresnel.outputs[0]
        reflectance = scalar(
            tree, "DIVIDE",
            scalar(tree, "MULTIPLY", interface, 2),
            scalar(tree, "ADD", interface, 1),
        )
        reflection = tree.nodes.new("ShaderNodeBsdfAnisotropic")
        reflection.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
        reflection.inputs["Roughness"].default_value = roughness
        if name == WINDOW_GLAZING:
            backing = tree.nodes.new("ShaderNodeBsdfTransparent")
            backing.inputs["Color"].default_value = (*PANE_TRANSMISSION, 1.0)
        else:
            backing = tree.nodes.new("ShaderNodeBsdfDiffuse")
            backing.inputs["Color"].default_value = (*colour, 1.0)
        mix = tree.nodes.new("ShaderNodeMixShader")
        tree.links.new(reflectance, mix.inputs[0])
        tree.links.new(backing.outputs[0], mix.inputs[1])
        tree.links.new(reflection.outputs[0], mix.inputs[2])
        tree.links.new(mix.outputs[0], tree.nodes["Material Output"].inputs["Surface"])
    if name in WATER_MATERIALS:
        bsdf.inputs["IOR"].default_value = WATER_IOR
    detail = SURFACE_DETAIL.get(base)
    target = GROUND_BLENDS.get(name, GROUND_BLENDS.get(base))
    if detail is not None or target is not None:
        surface = name if name in SUBSTRATE_PARENTS else base
        apply_detail(material, bsdf, detail, colour, roughness, target, surface)
    if pale_side := BACKFACE_REFLECTANCE.get(base):
        tree = material.node_tree
        backfacing = tree.nodes.new("ShaderNodeNewGeometry").outputs["Backfacing"]
        reflectance = tree.nodes.new("ShaderNodeMixRGB")
        reflectance.inputs[1].default_value = (*colour, 1)
        reflectance.inputs[2].default_value = (*pale_side, 1)
        tree.links.new(backfacing, reflectance.inputs[0])
        tree.links.new(reflectance.outputs[0], bsdf.inputs["Base Color"])
    if transmission := DIFFUSE_TRANSMISSION.get(name):
        tree = material.node_tree
        backlight = tree.nodes.new("ShaderNodeBsdfTranslucent")
        backlight.inputs["Color"].default_value = (*colour, 1)
        mix = tree.nodes.new("ShaderNodeMixShader")
        mix.inputs[0].default_value = transmission
        tree.links.new(bsdf.outputs[0], mix.inputs[1])
        tree.links.new(backlight.outputs[0], mix.inputs[2])
        tree.links.new(mix.outputs[0], tree.nodes["Material Output"].inputs["Surface"])
    return material


def apply_water_bed(bed, *, shade_bed):
    if bed.ripple_loss is None and not shade_bed:
        return {}
    names = WATER_MATERIALS if bed.ripple_loss is not None else ("water",)
    materials = {name: bpy.data.materials.get(name) for name in names}
    if not any(materials.values()):
        return {}
    height, width = bed.transmission.shape[:2]
    image = bpy.data.images.new(
        "Water bed and shallow surface", width, height, alpha=True, float_buffer=False
    )
    image.colorspace_settings.name = "Non-Color"
    image.alpha_mode = "CHANNEL_PACKED"
    image.pixels.foreach_set(bed.packed.ravel())
    losses = {}
    for name, material in materials.items():
        if material is None:
            continue
        texture = cover_texture(material, bed.transform, image, extension="CLIP")
        if bed.ripple_loss is not None:
            losses[name] = texture["Alpha"]
        if shade_bed and name == "water":
            tree = material.node_tree
            colour = tree.nodes.new("ShaderNodeVectorMath")
            colour.operation = "MULTIPLY_ADD"
            water = np.asarray(SURFACES["water"][0])
            colour.inputs[1].default_value = np.asarray(BED_ALBEDO) - water
            colour.inputs[2].default_value = water
            tree.links.new(texture["Color"], colour.inputs[0])
            tree.links.new(colour.outputs[0], tree.nodes["Principled BSDF"].inputs["Base Color"])
    return losses


def apply_coastal_surf(surf):
    height, width = surf.pixels.shape[:2]
    image = bpy.data.images.new(
        "Coastal breakers", width, height, alpha=True, float_buffer=True,
    )
    image.colorspace_settings.name = "Non-Color"
    image.alpha_mode = "CHANNEL_PACKED"
    channels = np.ones((height, width, 4), dtype="f4")
    channels[..., :3] = surf.pixels
    image.pixels.foreach_set(channels.ravel())
    relief = {}
    for name in WATER_MATERIALS:
        material = bpy.data.materials.get(name)
        if material is None:
            continue
        texture = cover_texture(material, surf.transform, image, extension="CLIP")
        tree = material.node_tree
        split = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(texture["Color"], split.inputs["Color"])
        slope = tree.nodes.new("ShaderNodeCombineXYZ")
        tree.links.new(split.outputs["Green"], slope.inputs["X"])
        tree.links.new(split.outputs["Blue"], slope.inputs["Y"])
        relief[name] = (split.outputs["Red"], slope.outputs[0])
    return relief


def cover_image(name, cover):
    if cover.pixels.dtype == np.float32:
        height, width = cover.pixels.shape[:2]
        image = bpy.data.images.new(name, width, height, alpha=True, float_buffer=True)
        image.colorspace_settings.name = "Non-Color"
        image.alpha_mode = "CHANNEL_PACKED"
        image.pixels.foreach_set(cover.pixels.ravel())
        return image
    return packed_cover_image(name, cover.pixels)


def packed_cover_image(name, pixels):
    with TemporaryDirectory(prefix="outshine-land-cover-") as directory:
        path = Path(directory) / f"{name}.png"
        Image.fromarray(pixels[::-1]).save(path)
        image = bpy.data.images.load(str(path))
        image.colorspace_settings.name = "Non-Color"
        image.alpha_mode = "CHANNEL_PACKED"
        image.pack()
    return image


def cover_texture(material, transform, image, *, extension="EXTEND"):
    tree = material.node_tree
    nodes, link = tree.nodes, tree.links.new
    point = nodes.new("ShaderNodeNewGeometry").outputs["Position"]
    coords = nodes.new("ShaderNodeVectorMath")
    coords.operation = "MULTIPLY_ADD"
    x, y, sx, sy = transform
    coords.inputs[1].default_value = (sx, sy, 0)
    coords.inputs[2].default_value = (-x * sx, -y * sy, 0)
    link(point, coords.inputs[0])
    texture = nodes.new("ShaderNodeTexImage")
    texture.extension = extension
    texture.image = image
    link(coords.outputs[0], texture.inputs["Vector"])
    return texture.outputs


def woodland_shading(material, colour, profile, lighting):
    """Use the shared crown proxy with Blender's combined light response."""
    image, transfer_image, beam_share, beam, rooted_light, floor_light = lighting
    tree = material.node_tree
    texel, = detail_texels(material, CANOPY_DETAIL, bands=("Fine",))
    texel.image = image
    optics = texel.outputs["Color"]
    if rooted_light is not None:
        transform, rooted_image = rooted_light
        rooted = cover_texture(material, transform, rooted_image, extension="CLIP")
        fallback = math_node(tree, "SUBTRACT", 1, rooted["Alpha"])
        optics = vector(tree, "ADD", vector(tree, "SCALE", optics, scale=fallback), rooted["Color"])
    channels = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(optics, channels.inputs["Color"])
    parts = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(profile["Color"], parts.inputs["Color"])
    weight, crown, ground = (parts.outputs[name] for name in ("Red", "Green", "Blue"))

    view = tree.nodes.new("ShaderNodeNewGeometry").outputs["Incoming"]
    axes = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(math_node(tree, "DIVIDE", weight, profile["Alpha"]), axes.inputs["X"])
    tree.links.new(vector(tree, "DOT_PRODUCT", view, (0, 0, 1)), axes.inputs["Y"])
    transfer = tree.nodes.new("ShaderNodeTexImage")
    transfer.image = transfer_image
    transfer.extension = "EXTEND"
    tree.links.new(axes.outputs[0], transfer.inputs["Vector"])
    scatter = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(transfer.outputs["Color"], scatter.inputs["Color"])

    overlap = tree.nodes.new("ShaderNodeMapRange")
    overlap.interpolation_type = "SMOOTHSTEP"
    overlap.inputs["From Min"].default_value = CANOPY_SHARED_PATH_COS
    tree.links.new(vector(tree, "DOT_PRODUCT", view, beam), overlap.inputs["Value"])
    separate = math_node(tree, "SUBTRACT", 1, overlap.outputs[0])
    crown_beam = math_node(tree, "MULTIPLY_ADD", separate,
                           math_node(tree, "SUBTRACT", scatter.outputs["Red"], 1), 1)
    ground_beam = math_node(tree, "MULTIPLY_ADD", separate,
                            math_node(tree, "SUBTRACT", scatter.outputs["Green"], 1), 1)
    crown_beam = scalar(tree, "MULTIPLY", crown_beam, channels.outputs["Red"])
    luma = vector(tree, "DOT_PRODUCT", colour, tuple(WOODLAND_LUMA_SCALE * V_LUMA))
    total = math_node(tree, "MAXIMUM", luma, scalar(tree, "ADD", crown, ground))
    floor_loss = scalar(tree, "MULTIPLY", ground, math_node(tree, "SUBTRACT", 1, ground_beam))
    if floor_light is not None:
        transform, floor_image = floor_light
        sample = cover_texture(material, transform, floor_image, extension="CLIP")
        floor = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(sample["Color"], floor.inputs["Color"])
        projected = scalar(tree, "MULTIPLY", separate, floor.outputs["Red"])
        floor_loss = math_node(
            tree, "MULTIPLY_ADD", floor_loss, math_node(tree, "SUBTRACT", 1, sample["Alpha"]),
            scalar(tree, "MULTIPLY", math_node(tree, "SUBTRACT", total, crown), projected),
        )
    loss = math_node(tree, "MULTIPLY_ADD", crown, math_node(tree, "SUBTRACT", 1, crown_beam), floor_loss)
    beam_loss = math_node(tree, "DIVIDE", loss, total)
    sky_loss = math_node(tree, "MULTIPLY_ADD", crown,
                         math_node(tree, "SUBTRACT", 1, channels.outputs["Green"]),
                         scalar(tree, "MULTIPLY", ground, math_node(tree, "SUBTRACT", 1, scatter.outputs["Blue"])))
    sky_loss = math_node(tree, "DIVIDE", sky_loss, total)
    combined_loss = math_node(tree, "MULTIPLY_ADD", beam_loss, beam_share,
                              scalar(tree, "MULTIPLY", sky_loss, 1 - beam_share))
    gain = math_node(tree, "SUBTRACT", 1, combined_loss)

    bump = tree.nodes.new("ShaderNodeBump")
    bump.inputs["Distance"].default_value = CANOPY_LIGHT_HEIGHT_M
    tree.links.new(channels.outputs["Blue"], bump.inputs["Height"])
    tree.links.new(weight, bump.inputs["Strength"])
    normal = tree.nodes["Principled BSDF"].inputs["Normal"]
    if normal.is_linked:
        tree.links.new(normal.links[0].from_socket, bump.inputs["Normal"])
    tree.links.new(bump.outputs["Normal"], normal)
    return vector(tree, "SCALE", colour, scale=gain)


def apply_distant_cover(material, cover, crown_lighting):
    texture = cover_texture(
        material, cover.transform, cover_image("Horizon material", cover)
    )
    tree = material.node_tree
    bsdf = tree.nodes["Principled BSDF"]
    colour = texture["Color"]
    if crown_lighting is not None and cover.woodland_profile is not None:
        image = packed_cover_image("Horizon woodland profile", cover.woodland_profile)
        profile = cover_texture(material, cover.transform, image)
        colour = woodland_shading(material, colour, profile, crown_lighting)
    tree.links.new(colour, bsdf.inputs["Base Color"])
    tree.links.new(texture["Alpha"], bsdf.inputs["Roughness"])


def blend_landscape_detail(material, coarse, detail, level):
    nodes, link = material.node_tree.nodes, material.node_tree.links.new
    position = nodes.new("ShaderNodeNewGeometry").outputs["Position"]
    xy = nodes.new("ShaderNodeVectorMath")
    xy.operation = "MULTIPLY_ADD"
    x, y = level.centre
    xy.inputs[2].default_value = (-x, -y, 0)
    xy.inputs[1].default_value = (1, 1, 0)
    link(position, xy.inputs[0])
    distance = nodes.new("ShaderNodeVectorMath")
    distance.operation = "LENGTH"
    link(xy.outputs[0], distance.inputs[0])
    ramp = nodes.new("ShaderNodeMapRange")
    ramp.interpolation_type = "SMOOTHSTEP"
    ramp.inputs["From Min"].default_value, ramp.inputs["From Max"].default_value = level.fade_m
    link(distance.outputs["Value"], ramp.inputs["Value"])
    colour = nodes.new("ShaderNodeMixRGB")
    link(ramp.outputs[0], colour.inputs[0])
    link(detail["Color"], colour.inputs[1])
    link(coarse[0], colour.inputs[2])
    alpha = nodes.new("ShaderNodeMix")
    alpha.data_type = "FLOAT"
    link(ramp.outputs[0], alpha.inputs[0])
    link(detail["Alpha"], alpha.inputs[2])
    link(coarse[1], alpha.inputs[3])
    return colour.outputs[0], alpha.outputs[0]


def sward_surface_detail(material, colour, alpha):
    tree = material.node_tree
    bsdf = tree.nodes["Principled BSDF"]
    fine, broad = detail_texels(material, MEADOW_DETAIL, world_variation=True)
    channels = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(fine.outputs["Color"], channels.inputs["Color"])
    distance = tree.nodes.new("ShaderNodeCameraData").outputs["View Distance"]
    tint_fade = fade_out(tree, distance, *SWARD_TINT_FADE_M)
    relief_fade = fade_out(tree, distance, *SWARD_RELIEF_FADE_M)
    red_gain, offset, broad_gain = sward_tint()
    broad_tint = math_node(
        tree, "MULTIPLY_ADD", broad.outputs["Alpha"], broad_gain, offset,
    )
    variation = math_node(tree, "MULTIPLY_ADD", channels.outputs["Red"], red_gain, broad_tint)
    gain = math_node(tree, "MULTIPLY_ADD", variation, tint_fade, 1)
    weight = scalar(tree, "MULTIPLY", alpha, relief_fade)
    _, _, height_span = detail_scale(MEADOW_DETAIL)
    height = math_node(tree, "MULTIPLY_ADD", channels.outputs["Blue"], height_span, -0.5 * height_span)
    bump = tree.nodes.new("ShaderNodeBump")
    bump.inputs["Distance"].default_value = 1
    tree.links.new(scalar(tree, "MULTIPLY", height, weight), bump.inputs["Height"])
    normal = bsdf.inputs["Normal"]
    if normal.is_linked:
        tree.links.new(normal.links[0].from_socket, bump.inputs["Normal"])
    tree.links.new(bump.outputs["Normal"], normal)

    roughness = bsdf.inputs["Roughness"]
    blend = tree.nodes.new("ShaderNodeMix")
    blend.data_type = "FLOAT"
    tree.links.new(weight, blend.inputs[0])
    if roughness.is_linked:
        tree.links.new(roughness.links[0].from_socket, blend.inputs[2])
    else:
        blend.inputs[2].default_value = roughness.default_value
    tree.links.new(channels.outputs["Green"], blend.inputs[3])
    tree.links.new(blend.outputs[0], roughness)
    return vector(tree, "SCALE", colour, scale=gain), fine


def sward_shadow_gain(material, coordinates, fields, tile_image, sunlight_share, regrowth):
    tree = material.node_tree
    link = tree.links.new
    tile = tree.nodes.new("ShaderNodeTexImage")
    tile.image = tile_image
    tile.extension = "REPEAT"
    link(coordinates.inputs["Vector"].links[0].from_socket, tile.inputs["Vector"])
    (coarse, coarse_image), *details = fields
    base = cover_texture(material, coarse.transform, coarse_image)
    density = base["Color"], base["Alpha"]
    for detail, image in details:
        texture = cover_texture(material, detail.transform, image)
        density = blend_landscape_detail(material, density, texture, detail)
    occlusion = vector(tree, "MULTIPLY", density[0], tile.outputs["Color"])
    channels = tree.nodes.new("ShaderNodeSeparateXYZ")
    link(occlusion, channels.inputs["Vector"])
    gaps = []
    for axis in ("X", "Y"):
        branch = math_node(tree, "SUBTRACT", 1, channels.outputs[axis])
        branch.node.use_clamp = True
        gaps.append(branch)
    coverage = math_node(tree, "SUBTRACT", 1, scalar(tree, "MULTIPLY", *gaps))
    if regrowth is not None:
        coverage = scalar(tree, "MULTIPLY", coverage, regrowth.outputs[0])
    shaded = scalar(tree, "MULTIPLY", density[1], coverage)
    return math_node(tree, "MULTIPLY_ADD", shaded, -sunlight_share, 1)


def apply_landscape_cover(
    cover, *, ground_transition=False, retain_canopy_detail=False, sward_sun=None,
    crown_lighting=None,
):
    image = cover_image("Landscape vegetation", cover)
    levels = [
        (level, cover_image(name, level))
        for level, name in (
            (cover.intermediate, "Landscape vegetation patches"),
            (cover.detail, "Landscape vegetation detail"),
        )
        if level is not None
    ]
    roughness_image = (
        packed_cover_image("Habitat roughness", cover.roughness)
        if cover.roughness is not None else None
    )
    woodland_image = (
        packed_cover_image("Regional woodland profile", cover.woodland_profile)
        if crown_lighting is not None and cover.woodland_profile is not None else None
    )
    canopy_shadows = None
    if sward_sun is not None and cover.sward_shadows is not None:
        beam, sunlight_share = sward_sun
        if sunlight_share > 0:
            shadows = cover.sward_shadows
            fields = [
                (field, cover_image(f"Unresolved sward density {scale}", field))
                for field, scale in (
                    (shadows, "regional"), (shadows.intermediate, "patch"), (shadows.detail, "local"),
                )
            ]
            tile_image = cover_image("Unresolved sward shadows", SimpleNamespace(pixels=sward_shadow_tile(beam)))
            canopy_shadows = fields, tile_image, sunlight_share
    substrates = {SUBSTRATE_SURFACES[name] for name in cover.materials if name in SUBSTRATE_SURFACES}
    for name in sorted(cover.materials | substrates):
        material = bpy.data.materials.get(name)
        if material is None:
            continue
        texture = cover_texture(material, cover.transform, image)
        tree = material.node_tree
        link = tree.links.new
        substrate = tree.nodes.get(LANDSCAPE_SUBSTRATE_NODE)
        base = (
            substrate.inputs[2]
            if substrate is not None
            else tree.nodes["Principled BSDF"].inputs["Base Color"]
        )
        colour, alpha = texture["Color"], texture["Alpha"]
        for level, level_image in levels:
            detail = cover_texture(material, level.transform, level_image)
            colour, alpha = blend_landscape_detail(material, (colour, alpha), detail, level)
        if retain_canopy_detail and (canopy := tree.nodes.get("Regional canopy reflectance")) is not None:
            shade = tree.nodes.new("ShaderNodeVectorMath")
            shade.operation = "SCALE"
            link(colour, shade.inputs[0])
            link(canopy.outputs[0], shade.inputs["Scale"])
            colour = shade.outputs["Vector"]
        regrowth = None
        if affine := LANDSCAPE_BLEND.get(name):
            masks = tree.nodes.new("ShaderNodeAttribute")
            _, mode = SECONDARY_GROUND_BLENDS.get(name, (None, None))
            masks.attribute_name = (
                "ground secondary blend" if mode == TREAD_EDGE_BLEND else "ground blend"
            )
            regrowth = tree.nodes.new("ShaderNodeMath")
            regrowth.operation = "MULTIPLY_ADD"
            regrowth.inputs[1].default_value, regrowth.inputs[2].default_value = affine
            regrowth.use_clamp = True
            shoulder = masks.outputs["Fac"]
            if deposit := tree.nodes.get(WALK_DEPOSIT_NODE):
                shoulder = math_node(tree, "MINIMUM", shoulder, deposit.outputs[0])
            link(shoulder, regrowth.inputs[0])
            tint = tree.nodes.new("ShaderNodeVectorMath")
            tint.operation = "SCALE"
            link(colour, tint.inputs[0])
            link(regrowth.outputs[0], tint.inputs["Scale"])
            opacity = tree.nodes.new("ShaderNodeMath")
            opacity.operation = "MULTIPLY"
            link(alpha, opacity.inputs[0])
            link(regrowth.outputs[0], opacity.inputs[1])
            colour, alpha = tint.outputs["Vector"], opacity.outputs[0]
        if cover.basal_sward:
            colour, coordinates = sward_surface_detail(material, colour, alpha)
        weight = tree.nodes.new("ShaderNodeMath")
        weight.operation = "SUBTRACT"
        weight.inputs[0].default_value = 1
        link(alpha, weight.inputs[1])
        if ground_transition and (relief := tree.nodes.get("Regional canopy relief")) is not None:
            link(weight.outputs[0], relief.inputs["Strength"])
        mix = tree.nodes.new("ShaderNodeVectorMath")
        mix.operation = "MULTIPLY_ADD"
        if base.is_linked:
            tree.links.new(base.links[0].from_socket, mix.inputs[0])
        else:
            mix.inputs[0].default_value = base.default_value[:3]
        tree.links.new(weight.outputs[0], mix.inputs[1])
        link(colour, mix.inputs[2])
        composited = mix.outputs["Vector"]
        if woodland_image is not None:
            profile = cover_texture(material, cover.transform, woodland_image)
            composited = woodland_shading(material, composited, profile, crown_lighting)
        if canopy_shadows is not None:
            gain = sward_shadow_gain(material, coordinates, *canopy_shadows, regrowth)
            composited = vector(tree, "SCALE", composited, scale=gain)
        link(composited, base)
        if roughness_image is not None:
            roughness = tree.nodes["Principled BSDF"].inputs["Roughness"]
            data = cover_texture(material, cover.transform, roughness_image)
            covered_roughness = data["Color"]
            if regrowth is not None:
                factor = tree.nodes.new("ShaderNodeMath")
                factor.operation = "MULTIPLY"
                link(covered_roughness, factor.inputs[0])
                link(regrowth.outputs[0], factor.inputs[1])
                covered_roughness = factor.outputs[0]
            blend = tree.nodes.new("ShaderNodeMath")
            blend.operation = "MULTIPLY_ADD"
            if roughness.is_linked:
                link(roughness.links[0].from_socket, blend.inputs[0])
            else:
                blend.inputs[0].default_value = roughness.default_value
            link(weight.outputs[0], blend.inputs[1])
            link(covered_roughness, blend.inputs[2])
            link(blend.outputs[0], roughness)


def mix_material_surface(material, weight, colour, roughness, *, relative=False):
    tree = material.node_tree
    bsdf = tree.nodes["Principled BSDF"]
    paint = tree.nodes.new("ShaderNodeMixRGB")
    if relative:
        paint.blend_type = "MULTIPLY"
    fade = tree.nodes.new("ShaderNodeMix")
    fade.data_type = "FLOAT"
    for destination, factor, previous, deposit, output, target in (
        (
            bsdf.inputs["Base Color"],
            paint.inputs[0],
            paint.inputs[1],
            paint.inputs[2],
            paint.outputs[0],
            (*colour, 1),
        ),
        (
            bsdf.inputs["Roughness"],
            fade.inputs[0],
            fade.inputs[2],
            fade.inputs[3],
            fade.outputs[0],
            roughness,
        ),
    ):
        tree.links.new(weight, factor)
        if destination.is_linked:
            dry = destination.links[0].from_socket
            tree.links.new(dry, previous)
        else:
            dry = destination.default_value
            previous.default_value = dry
        deposit.default_value = target
        if relative and destination == bsdf.inputs["Roughness"]:
            tree.links.new(scalar(tree, "MULTIPLY", dry, target), deposit)
        tree.links.new(output, destination)


def apply_shore_appearance(appearance):
    label = "Shore dampness" if appearance.relative_wet else "Shore material weights"
    image = cover_image(label, appearance)
    film = []
    substrates = {SUBSTRATE_SURFACES[name] for name in appearance.materials if name in SUBSTRATE_SURFACES}
    for name in sorted(appearance.materials | substrates):
        material = bpy.data.materials.get(name)
        if material is None:
            continue
        texture = cover_texture(material, appearance.transform, image)
        tree = material.node_tree
        fields = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(texture["Color"], fields.inputs[0])
        if appearance.relative_wet:
            mix_material_surface(material, fields.outputs["Red"], *appearance.wet, relative=True)
            continue
        crust = fields.outputs["Green"]
        detail = SURFACE_DETAIL.get(SUBSTRATE_PARENTS.get(name, name)) if not appearance.has_foam else None
        if detail:
            fine, _ = detail_texels(material, detail)
            grains = tree.nodes.new("ShaderNodeSeparateColor")
            tree.links.new(fine.outputs["Color"], grains.inputs[0])
            contrast = tree.nodes.new("ShaderNodeMath")
            contrast.operation = "MULTIPLY_ADD"
            contrast.use_clamp = True
            contrast.inputs[1].default_value, contrast.inputs[2].default_value = (
                CRUST_GRAIN
            )
            tree.links.new(grains.outputs["Red"], contrast.inputs[0])
            mask = tree.nodes.new("ShaderNodeMath")
            mask.operation = "MULTIPLY"
            tree.links.new(contrast.outputs[0], mask.inputs[0])
            tree.links.new(crust, mask.inputs[1])
            crust = mask.outputs[0]
        mix_material_surface(material, fields.outputs["Blue"], *MINERAL_GRAVEL)
        mix_material_surface(material, fields.outputs["Red"], *appearance.wet)
        mix_material_surface(
            material, crust, *(FOAM_SURFACE if appearance.has_foam else MINERAL_CRUST),
        )
        if appearance.has_film:
            weight = texture["Alpha"]
            if appearance.has_foam:
                weight = scalar(tree, "MULTIPLY", weight, scalar(tree, "SUBTRACT", 1, crust))
            film.append((material, weight))
    return film


def apply_ground_snow(depth_m):
    for material in bpy.data.materials:
        base, _, _ = surface_properties(material.get(PAVEMENT_BASE, material.name))
        weight = ground_snow(base, depth_m)
        if weight <= 0:
            continue
        tree = material.node_tree
        geometry = tree.nodes.new("ShaderNodeNewGeometry")
        normal = tree.nodes.new("ShaderNodeSeparateXYZ")
        tree.links.new(geometry.outputs["True Normal"], normal.inputs[0])
        retention = tree.nodes.new("ShaderNodeMapRange")
        retention.interpolation_type = "SMOOTHSTEP"
        retention.inputs["From Min"].default_value = SNOW_SLOPE[0]
        retention.inputs["From Max"].default_value = SNOW_SLOPE[1]
        retention.inputs["To Max"].default_value = weight
        tree.links.new(normal.outputs["Z"], retention.inputs["Value"])
        mix_material_surface(
            material, retention.outputs["Result"], SNOW_COLOUR, SNOW_ROUGHNESS
        )


def wet_pavement_material(name, response):
    if response is None:
        return None
    albedo, coverage = response
    if not coverage:
        return None
    key = f"{name} in rain"
    if material := bpy.data.materials.get(key):
        return material
    material = surface_material(name).copy()
    material.name = key
    material[PAVEMENT_BASE] = name
    material[PAVEMENT_ALBEDO] = albedo
    tree = material.node_tree
    shader = tree.nodes["Principled BSDF"]
    colour = shader.inputs["Base Color"]
    multiply = tree.nodes.new("ShaderNodeVectorMath")
    multiply.operation = "SCALE"
    multiply.inputs["Scale"].default_value = albedo
    if colour.is_linked:
        tree.links.new(colour.links[0].from_socket, multiply.inputs[0])
    else:
        multiply.inputs[0].default_value = colour.default_value[:3]
    tree.links.new(multiply.outputs["Vector"], colour)
    roughness = shader.inputs["Roughness"]
    blend = tree.nodes.new("ShaderNodeMix")
    blend.data_type = "FLOAT"
    if deposit := tree.nodes.get(WALK_DEPOSIT_NODE):
        soil = deposit.outputs[0]
        gain = math_node(tree, "MULTIPLY_ADD", soil, 1 - albedo, albedo)
        tree.links.new(gain, multiply.inputs["Scale"])
        wet = math_node(tree, "MULTIPLY_ADD", soil, -coverage, coverage)
        tree.links.new(wet, blend.inputs[0])
    else:
        blend.inputs[0].default_value = coverage
    if roughness.is_linked:
        tree.links.new(roughness.links[0].from_socket, blend.inputs[2])
    else:
        blend.inputs[2].default_value = roughness.default_value
    blend.inputs[3].default_value = wet_pavement_roughness(name)
    tree.links.new(blend.outputs[0], roughness)
    return material


def upload(
    name,
    vertices,
    faces,
    *,
    collection,
    smooth=False,
    ground_blend=None,
    material=None,
    shading_normals=None,
):
    mesh = bpy.data.meshes.new(name)
    array_mesh = isinstance(vertices, np.ndarray) and isinstance(faces, np.ndarray)
    if not array_mesh and len(faces) and all(len(face) == 3 for face in faces):
        vertices, faces = np.asarray(vertices), np.asarray(faces)
        array_mesh = True
    if array_mesh:
        positions = np.asarray(vertices, dtype="f4")
        if faces.shape[1] == 3:
            a, b, c = positions[faces].transpose(1, 0, 2)
            faces = faces[np.any(np.cross(b - a, c - a) != 0, axis=1)]
        used, indices = np.unique(faces, return_inverse=True)
        coordinates = positions[used]
        topology = np.asarray(indices, dtype="i4").reshape(faces.shape)
        mesh.vertices.add(len(used))
        mesh.vertices.foreach_set("co", coordinates.ravel())
        mesh.loops.add(faces.size)
        mesh.loops.foreach_set("vertex_index", topology.ravel())
        mesh.polygons.add(len(faces))
        mesh.polygons.foreach_set(
            "loop_start", np.arange(0, faces.size, faces.shape[1], dtype=np.int32)
        )
    else:
        mesh.from_pydata(vertices, [], faces)
    if ground_blend is not None:
        data = np.asarray(ground_blend)
        if array_mesh:
            data = data[used]
        if data.ndim == 1:
            data = data[:, None]
        deposit = (
            "litter cover"
            if name == SUBSTRATE_SURFACES["ground"]
            else "wall mineral deposit"
        )
        fields = ("ground blend", "ground secondary blend", deposit)
        for field, values in zip(fields, data.T, strict=False):
            attribute = mesh.attributes.new(field, "FLOAT", "POINT")
            attribute.data.foreach_set("value", np.ascontiguousarray(values))
    if name == RETAINING_RUNOFF_SURFACE and len(faces):
        fall = wall_runoff_drop(vertices, faces)
        attribute = mesh.attributes.new("wall runoff drop", "FLOAT", "POINT")
        attribute.data.foreach_set("value", fall[used] if array_mesh else fall)
    smooth_faces = smooth or shading_normals is not None
    mesh.polygons.foreach_set("use_smooth", np.full(len(mesh.polygons), smooth_faces, dtype=bool))
    mesh.update(calc_edges=name in BEACH_SAND_SURFACES)
    if shading_normals is not None:
        normals = shading_normals[used] if array_mesh else shading_normals
        mesh.normals_split_custom_set_from_vertices(normals.tolist())
    elif (
        smooth
        and (name in SANDSTONE_BLENDS or name == WEATHERED_CLAY_ROCK)
        and len(faces)
    ):
        if not array_mesh:
            coordinates, topology = np.asarray(vertices, "f4"), np.asarray(faces, "i4")
        triangles = terrain_triangles(topology) if topology.shape[1] == 4 else topology
        normals = vertex_normals(
            coordinates, triangles, area_floor=np.finfo(coordinates.dtype).tiny
        )
        mesh.normals_split_custom_set_from_vertices(normals.tolist())
    mesh.materials.append(material if material is not None else surface_material(name))
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def add_falling_snow(world, radiance, seed, geometry):
    mesh = visible_snow(world, seed)
    if mesh is None:
        return 0
    vertices, faces = mesh
    material = bpy.data.materials.new("Falling snow")
    material.use_nodes = True
    tree = material.node_tree
    emission = tree.nodes.new("ShaderNodeEmission")
    emission.inputs["Color"].default_value = (
        *snow_radiance(cloud_veil_radiance(radiance)),
        1,
    )
    tree.links.new(emission.outputs[0], tree.nodes["Material Output"].inputs["Surface"])
    upload("Falling snow", vertices, faces, collection=geometry, material=material)
    return len(faces)


def smooth_plant_surface(name):
    return name in SMOOTH_PLANT_SURFACES or name.endswith((" bark", " crown")) or name == BARK_MOSS


def place_woody_plants(world, seed, geometry, *, eye_route=None, may_contribute=None):
    count = 0
    for species, group, meshes, placements in world.woody_plants(
        seed, eye_route=eye_route
    ):
        blends = getattr(meshes, "surface_blends", {})
        if group is None:
            for name, (vertices, faces) in meshes.items():
                upload(
                    name, vertices, faces, collection=geometry, smooth=True,
                    ground_blend=blends.get(name),
                )
            continue
        if may_contribute is not None:
            placements = visible_woody_placements(meshes, placements, may_contribute)
            if not len(placements):
                continue
        if len(placements) >= 2048:
            count += place_plant_instances(
                ((f"{species} group {group}", meshes, placements),), geometry
            )
            continue
        collection = bpy.data.collections.new(f"{species} group {group}")
        for name, (vertices, faces) in meshes.items():
            upload(
                name,
                vertices,
                faces,
                collection=collection,
                smooth=smooth_plant_surface(name),
                ground_blend=blends.get(name),
            )
        for x, y, z, angle, scale in placements:
            instance = bpy.data.objects.new(species, None)
            instance.instance_type = "COLLECTION"
            instance.instance_collection = collection
            instance.location = (x, y, z)
            instance.rotation_euler.z = angle
            instance.scale = (scale,) * 3
            geometry.objects.link(instance)
        count += len(placements)
    return count


def place_plant_instances(batches, geometry, *, may_contribute=None):
    count = 0
    for species, meshes, placements in batches:
        if may_contribute is not None:
            placements = visible_woody_placements(meshes, placements, may_contribute)
        if not len(placements):
            continue
        count += len(placements)
        template = bpy.data.collections.new(species)
        blends = getattr(meshes, "surface_blends", {})
        for name, (vertices, faces) in meshes.items():
            upload(
                name,
                vertices,
                faces,
                collection=template,
                smooth=smooth_plant_surface(name),
                ground_blend=blends.get(name),
            )

        mesh = bpy.data.meshes.new(species)
        mesh.vertices.add(len(placements))
        mesh.vertices.foreach_set("co", placements[:, :3].ravel())
        for name, values in (("yaw", placements[:, 3]), ("size", placements[:, 4])):
            attribute = mesh.attributes.new(name, "FLOAT", "POINT")
            attribute.data.foreach_set("value", values.copy())
        mesh.update()
        obj = bpy.data.objects.new(species, mesh)
        geometry.objects.link(obj)

        group = bpy.data.node_groups.new(species, "GeometryNodeTree")
        for direction in ("INPUT", "OUTPUT"):
            group.interface.new_socket(
                name="Geometry", in_out=direction, socket_type="NodeSocketGeometry"
            )
        nodes, link = group.nodes, group.links.new
        info = nodes.new("GeometryNodeCollectionInfo")
        info.inputs["Collection"].default_value = template
        instances = nodes.new("GeometryNodeInstanceOnPoints")
        link(
            nodes.new("NodeGroupInput").outputs["Geometry"], instances.inputs["Points"]
        )
        link(info.outputs["Instances"], instances.inputs["Instance"])
        yaw = nodes.new("ShaderNodeCombineXYZ")
        for name, socket in (
            ("yaw", yaw.inputs["Z"]),
            ("size", instances.inputs["Scale"]),
        ):
            attribute = nodes.new("GeometryNodeInputNamedAttribute")
            attribute.data_type = "FLOAT"
            attribute.inputs["Name"].default_value = name
            link(attribute.outputs["Attribute"], socket)
        link(yaw.outputs["Vector"], instances.inputs["Rotation"])
        link(
            instances.outputs["Instances"],
            nodes.new("NodeGroupOutput").inputs["Geometry"],
        )
        obj.modifiers.new("Plant instances", "NODES").node_group = group
    return count


def sky_radiance_image(name, radiance):
    height, width, _ = radiance.shape
    image = bpy.data.images.new(name, width, height, alpha=False, float_buffer=True)
    image.colorspace_settings.name = "Non-Color"
    rgba = np.ones((height, width, 4), dtype="f4")
    rgba[:, :, :3] = radiance
    image.pixels.foreach_set(rgba.ravel())
    return image


def configure_world_sky(scene, radiance):
    nodes = scene.world.node_tree.nodes
    background = nodes["Background"]
    image = sky_radiance_image("Outshine sky radiance", radiance)
    sky = nodes.new("ShaderNodeTexEnvironment")
    sky.projection = "EQUIRECTANGULAR"
    sky.image = image
    background.inputs["Strength"].default_value = 1.0
    scene.world.sun_threshold = 0.0
    scene.world.node_tree.links.new(sky.outputs["Color"], background.inputs["Color"])
    return image


def configure_cycles_reference(scene, samples, *, cpu=False):
    if cpu:
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        device = {"backend": "CPU", "device": "CPU"}
    else:
        device = configure_gpu(scene, "cycles")
    scene.cycles.samples = samples
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = CYCLES_NOISE_THRESHOLD
    scene.cycles.adaptive_min_samples = min(8, samples)
    scene.cycles.use_denoising = True
    metal = device["backend"] == "METAL"
    # Metal GPU denoising corrupts mixed-geometry overcast reference images.
    scene.cycles.denoising_use_gpu = not cpu and not metal
    if metal:
        scene.render.compositor_device = "CPU"
    return device


def horizontal_beam_share(beam, energy, radiance):
    beam_flux = max(0., beam.z) * energy
    elevation = ((np.arange(len(radiance)) + 0.5) / len(radiance) - 0.5) * np.pi
    solid_angle = np.maximum(np.sin(elevation), 0) * np.cos(elevation)
    sky_y = radiance.mean(axis=1) @ (0.2126, 0.7152, 0.0722)
    sky_flux = 2 * np.pi**2 * np.mean(solid_angle * sky_y)
    return beam_flux / max(1e-6, beam_flux + sky_flux)


def upload_scene_surfaces(surface_draws, geometry, *, exterior_entrance_light_level=1.0):
    for name, verts, faces, blend, rain, normals in surface_draws:
        upload(
            name,
            verts,
            faces,
            collection=geometry,
            smooth=name in (
                BED_MATERIAL,
                EVAPORITE_MAT_BED,
                MATTE_BED,
                OUTCROP_BED_MATERIAL,
                BANK_MOSS,
                MOSS_MAT,
                nitida.ROOT,
                *REEF_BED_MATERIALS,
            )
            or name in NATIVE_SOIL_ROADS
            or name in VOLCANIC_TRACK_BLENDS
            or name in SAND_RUT_BASES
            or name in BEACH_SAND_SURFACES
            or name in SANDSTONE_BLENDS
            or smooth_plant_surface(name)
            or name.endswith(" rock")
            or name.startswith("giant kelp "),
            ground_blend=blend,
            material=wet_pavement_material(name, rain),
            shading_normals=normals,
        )
    if material := bpy.data.materials.get(EXTERIOR_ENTRANCE_LIGHT_LENS):
        shader = material.node_tree.nodes["Principled BSDF"]
        shader.inputs["Emission Color"].default_value = (
            *surface_emission(EXTERIOR_ENTRANCE_LIGHT_LENS, exterior_entrance_light_level),
            1.0,
        )


def render(world, place, config, args):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    if args.engine == "eevee":
        device = configure_gpu(scene, "eevee")
    configure_daylight(scene)
    # Preserve faint sky irradiance in EEVEE's intermediate light buffers.
    exposure_before_shading = (
        max(0.0, min(16.0, world.exposure_ev)) if args.engine == "eevee" else 0.0
    )
    light_scale = 2.0**exposure_before_shading
    scene.view_settings.exposure += world.exposure_ev - exposure_before_shading
    add_spotlights(scene, world, light_scale)
    sun = next(o for o in scene.objects if o.type == "LIGHT" and o.data.type == "SUN")
    solar = world.solar_disk
    beam = Vector(solar.beam_direction)
    sun.rotation_euler = (-beam).to_track_quat("-Z", "Y").to_euler()
    sun.data.angle = 2 * world.celestial.sun.angular_radius_rad
    transmission = solar.transmission
    peak = max(transmission)
    sun.data.energy *= peak * world.celestial.solar_irradiance_scale * light_scale
    if peak > 0:
        sun.data.color = tuple(channel / peak for channel in transmission)
    sun.data.shadow_maximum_resolution = SUN_SHADOW_MIN_TEXEL_M
    sun.data.use_shadow_jitter = True
    sky_path = environment_path(Path(args.sky_dir), place)
    eye_m = world.eye[2] + world.frame.datum
    environment = load_environment(
        sky_path,
        world.sun,
        eye_m,
        aerosol=world.aerosol_extinction,
        clouds=world.clouds,
        moon=world.celestial.moon.direction,
        lunar_irradiance=lunar_irradiance(world.celestial),
    )
    radiance = scene_sky_radiance(environment, world, config)
    if light_scale != 1.0:
        radiance = radiance * light_scale
    sun_energy = sun.data.energy
    cloud_lighting = None
    cycles_cloud_map = None
    cloud_airlight = cloud_veil_radiance(radiance) if world.visibility_layers else None
    if environment.cloud_sun_map is not None and beam.z > 0:
        if args.engine == "cycles":
            cycles_cloud_map = environment.cloud_sun_map
        else:
            cloud_lighting = CloudLighting(world, sun.data, environment.cloud_sun_map)
    sun.data.energy *= environment.cloud_sun
    sky_image = configure_world_sky(scene, radiance)
    show_solar_disk = peak > 0 and environment.cloud_sun > 0
    cloud_moon = environment.cloud_moon
    lunar = visible_lunar_image(world, config["source_cache"], cloud_moon)
    stars = visible_stars(world, environment)
    aurora = visible_aurora(world, environment)
    airlight_world = scene.world.copy() if world.submerged is None else None
    if airlight_world is not None:
        # The sky used for visible rays includes the planet limb. Surface
        # inscattering uses the shared atmospheric lookup instead.
        airlight = terrain_airlight(environment, eye_m) * light_scale
        texture = airlight_world.node_tree.nodes["Background"].inputs["Color"].links[0].from_node
        texture.image = sky_radiance_image("Outshine terrain airlight", airlight)
    if show_solar_disk:
        add_solar_disk(
            scene.world,
            world.celestial.sun,
            solar,
            world.celestial.solar_irradiance_scale * light_scale,
            environment.cloud_sun,
        )
    moonlight = direct_moonlight(world, cloud_moon) * light_scale
    if max(moonlight) > 0:
        moon = world.celestial.moon
        lamp = bpy.data.lights.new("Moon", "SUN")
        lamp.energy = max(moonlight)
        lamp.color = tuple(moonlight / lamp.energy)
        lamp.angle = 2 * moon.angular_radius_rad
        lamp.shadow_maximum_resolution = SUN_SHADOW_MIN_TEXEL_M
        lamp.use_shadow_jitter = True
        light = bpy.data.objects.new("Moon", lamp)
        light.rotation_euler = (
            (-Vector(moon.direction)).to_track_quat("-Z", "Y").to_euler()
        )
        scene.collection.objects.link(light)
    if lunar is not None:
        add_camera_sky_image(scene.world, lunar, "Outshine lunar disk", light_scale)
    if stars:
        add_camera_sky_image(scene.world, stars, "Outshine Hipparcos sky", light_scale)
    if aurora:
        add_camera_sky_image(scene.world, aurora, "Outshine aurora", light_scale)
    scene.cycles.seed = config["seed"]
    geometry = bpy.data.collections.new("World geometry")
    scene.collection.children.link(geometry)
    configure_detail_domain(world.detail_frame)
    upload_scene_surfaces(
        world.take_surface_draws(),
        geometry,
        exterior_entrance_light_level=world.exterior_entrance_light_level,
    )
    crown_sites = world.rendered_crown_sites
    horizon = world.terrain_cover
    vegetation = horizon.regional
    crown_lighting = None
    sun_share = horizontal_beam_share(beam, sun.data.energy, radiance)
    if horizon.woodland_profile is not None or (
        vegetation is not None and vegetation.woodland_profile is not None
    ):
        height = ground_detail(CANOPY_DETAIL)[..., 2]
        tile = canopy_lighting_tile(height, beam)
        transfer = canopy_transfer_texture(beam.z, side_ratio=horizon.crown_side_ratio)
        rooted_light = None
        floor_light = None
        if (envelope := horizon.crown_envelope) is not None:
            pixels, floor = rooted_lighting(
                envelope, beam, horizon.crown_side_ratio, source=world.source,
            )
            rooted_light = envelope.transform, cover_image("Rooted crown light", SimpleNamespace(pixels=pixels))
            if floor is not None:
                floor_light = envelope.transform, cover_image(
                    "Unresolved crown shadows on ground", SimpleNamespace(pixels=floor),
                )
        crown_lighting = (
            cover_image("Unresolved crown light", SimpleNamespace(pixels=tile)),
            cover_image("Crown and floor transport", SimpleNamespace(pixels=transfer)),
            sun_share, tuple(beam), rooted_light, floor_light,
        )
    if material := bpy.data.materials.get("distant terrain"):
        apply_distant_cover(material, horizon, crown_lighting)
    if transition := world.ground_transition:
        apply_landscape_cover(transition, ground_transition=True)
    if cover := world.landscape_cover:
        sward_sun = None
        if cover.sward_shadows is not None and beam.z > 0:
            sward_sun = beam, sun_share
        apply_landscape_cover(cover, sward_sun=sward_sun)
    if vegetation is not None:
        apply_landscape_cover(vegetation, retain_canopy_detail=True, crown_lighting=crown_lighting)
    if cover := world.habitat_cover:
        apply_landscape_cover(cover)
    if cover := world.understory_cover:
        apply_landscape_cover(cover)
    if damp := world.shore_dampness:
        apply_shore_appearance(damp)
    shore = world.shore_appearance
    shore_film = apply_shore_appearance(shore) if shore is not None else ()
    if world.weather_state is not None and world.weather_state.snow_depth_m > 0:
        apply_ground_snow(world.weather_state.snow_depth_m)
    for draw in world.understory_draws():
        upload(draw.material, draw.vertices, draw.faces, collection=geometry)
    eye, look = Vector(world.eye), Vector(world.look)
    scene.camera = configure_camera(
        {
            "eye": eye,
            "target": eye + look,
            "projection": "perspective",
            "vertical_fov_deg": world.fov,
            "clip_near_m": world.clip_near_m,
            "clip_far_m": CAMERA_CLIP_FAR_M,
        }
    )
    scene.render.resolution_x, scene.render.resolution_y = 1280, 720
    scene.render.resolution_percentage = 100
    scene.render.image_settings.compression = 0
    trace_sky = getattr(args, "street_sky", False)
    bounce = getattr(args, "street_bounce", False) and sun.data.energy > 0
    planes = (
        reflection_planes(world)
        if args.engine == "eevee"
        else ()
    )
    may_contribute = None
    # Probe, bounce and cloud captures can sample geometry outside the camera views.
    if (
        args.engine == "eevee"
        and sun.data.energy > 0
        and not (
            trace_sky
            or bounce
            or world.clouds
            or world.local.architecture.covered_walks
        )
    ):
        may_contribute = reference_visibility_test(
            world,
            planes,
            scene.render.resolution_x,
            scene.render.resolution_y,
            sun.data.angle,
            moon=world.celestial.moon
            if world.submerged is not None and max(moonlight) > 0 else None,
        )
    woody_instances = place_woody_plants(
        world, config["seed"], geometry, may_contribute=may_contribute
    )
    visible_crowns = place_plant_instances(
        crown_batches(crown_sites, deciduous_leaf_area=world.deciduous_leaf_area), geometry,
        may_contribute=may_contribute if world.submerged is not None else None,
    )
    place_plant_instances(world.aquatic.aquatic_plants(), geometry)
    place_plant_instances(world.paramo_tufts, geometry)
    water_ripple_loss = (
        apply_water_bed(world.water_bed, shade_bed=world.submerged is None)
        if world.water_bed is not None else {}
    )
    surf = apply_coastal_surf(world.coastal_surf) if world.coastal_surf is not None else {}
    scene.eevee.taa_render_samples = 6
    receiver_start = perf_counter()
    below_deck = (trace_sky or bounce) and near_lower_deck(
        world.viaducts, world.eye, RECEIVER_REACH_M
    )
    woodland_floor = world.woodland_floor if trace_sky and not below_deck else None
    woodland = woodland_floor is not None and woodland_floor.dwithin(
        Point(world.eye[:2]), 4.0
    )
    receivers = (
        street_receivers(scene, below_deck=below_deck, woodland=woodland)
        if args.engine == "eevee" and (trace_sky or bounce)
        else []
    )
    receiver_s = perf_counter() - receiver_start
    probes, bake_s = (
        bake_reference_irradiance(
            scene,
            world.local.architecture.covered_walks,
            world.eye[:2],
            sun.data,
            street_sky=bool(receivers) and not (below_deck or woodland),
            woodland=woodland,
        )
        if args.engine == "eevee"
        else (0, 0.0)
    )
    ray_index = None
    ray_index_s = 0.0
    if trace_sky and receivers:
        start = perf_counter()
        graph = bpy.context.evaluated_depsgraph_get()
        ray_index = reflection_index(
            graph,
            np.asarray(scene.camera.location),
            beam if bounce else np.zeros(3),
            reflected_sky=below_deck or woodland,
        )
        ray_index_s = perf_counter() - start
    bounce_count, bounce_s = (
        bake_sun_bounce(scene, sun, receivers, index=ray_index)
        if bounce and receivers
        else (0, 0.0)
    )
    trace_count, trace_s = (
        bake_street_sky(
            scene,
            receivers,
            radiance,
            index=ray_index,
            below_deck=below_deck,
            woodland=woodland,
        )
        if trace_sky and receivers
        else (0, 0.0)
    )
    images = ()
    capture_s = 0.0
    refraction_start = perf_counter()
    # The aperture texture embeds the attenuated beam before the cloud filter.
    refraction = capture_transmission(
        world,
        (sun.data.energy / light_scale) * np.asarray(sun.data.color),
        light_scale,
        material_detail_image,
    )
    refraction_s = perf_counter() - refraction_start
    if cloud_lighting is not None or cycles_cloud_map is not None:
        sun.data.energy = sun_energy
    if planes:
        reflection_compositor = None
        if world.submerged is not None:
            reflection_compositor = partial(
                submerged_reflection, world=world, light_scale=light_scale
            )
        elif cloud_lighting is not None or cloud_airlight is not None:
            reflection_compositor = partial(
                cloud_reflection,
                world=world,
                lighting=cloud_lighting,
                airlight=cloud_airlight,
            )
        images, capture_s = capture_images(
            scene, geometry, planes, compositor=reflection_compositor,
            swash_receivers=shore_film if world.submerged is None else (),
        )
    if world.submerged is not None:
        capture = (planes[0], images[0]) if images else None
        for name in WATER_MATERIALS:
            if material := bpy.data.materials.get(name):
                apply_submerged_interface(
                    material, world, light_scale, capture=capture,
                    ripple_loss=water_ripple_loss.get(name),
                    surf=surf.get(name, (None, None)),
                )
    else:
        filtered_sky = None
        if args.engine == "eevee" and world.water_plan:
            softened = filter_water_sky(radiance, world.water_waves)
            if softened is not radiance:
                filtered_sky = sky_radiance_image(
                    "Outshine filtered water sky", softened
                )
        for name in WATER_MATERIALS:
            if material := bpy.data.materials.get(name):
                apply_reflection(
                    material,
                    world,
                    planes,
                    images,
                    sky_image=sky_image if args.engine == "eevee" else None,
                    filtered_sky=filtered_sky,
                    transmission=refraction,
                    moonlight=moonlight,
                    ripple_loss=water_ripple_loss.get(name),
                    surf=surf.get(name, (None, None)),
                )
        for material, weight in shore_film:
            apply_swash_reflection(
                material, weight, world, planes, images,
                sky_image if args.engine == "eevee" else None, moonlight, refraction,
            )
    snowflakes = add_falling_snow(world, radiance, config["seed"], geometry)
    if args.engine == "cycles":
        device = configure_cycles_reference(
            scene,
            getattr(args, "cycles_samples", None) or CYCLES_REFERENCE_SAMPLES,
            cpu=getattr(args, "cycles_device", "gpu") == "cpu",
        )
        if cycles_cloud_map is not None:
            add_cycles_cloud_shadows(scene, geometry, world, cycles_cloud_map)
    surface_filter = None
    ambient = None
    cloud_ambient_s = 0.0
    if cloud_lighting is not None:
        start = perf_counter()
        ambient = cloud_lighting.capture_ambient(scene)
        cloud_ambient_s = perf_counter() - start
        surface_filter = partial(cloud_lighting.mix, ambient=ambient)
    caustic_s = 0.0
    if world.submerged is not None and args.engine == "eevee" and sun.data.energy > 0:
        start = perf_counter()
        if field := world.caustics:
            if ambient is None:
                ambient = capture_without_sun(scene, sun.data, "underwater-ambient", samples=2)
            add_caustic_pass(scene.view_layers[0], world, field)
            surface_filter = partial(
                mix_caustics, world=world, ambient=ambient, previous_filter=surface_filter,
            )
            caustic_s = perf_counter() - start
    diffuse_capture_s = 0.0
    if trace_count:
        start = perf_counter()
        captured = capture_probe_diffuse(scene, sun.data)
        diffuse_capture_s = perf_counter() - start
        surface_filter = partial(
            replace_probe_diffuse, captured=captured, surface_filter=surface_filter
        )
    woodland_bounce_s = 0.0
    if (
        woodland
        and args.engine == "eevee"
        and sun.data.energy > 0
        and not bounce
        and cloud_lighting is None
    ):
        # The subtraction image contains only skylight, so reflected sun remains.
        woodland_bounce_s = bake_light_probes()
    sky_s = configure_aerial(
        scene,
        geometry,
        world,
        eye_m,
        airlight_world=airlight_world,
        surface_filter=surface_filter,
        cloud_airlight=cloud_airlight,
        light_scale=light_scale,
    )
    image = Path(args.output)
    image.parent.mkdir(parents=True, exist_ok=True)
    linear = getattr(args, "linear", False)
    if linear:
        start = perf_counter()
        save_linear(scene, image, light_scale=light_scale)
        timing = {"seconds_to_npy": perf_counter() - start}
    else:
        daylight = daylight_weight(world.sun[2])
        if daylight:
            apply_daylight_response(
                scene.compositing_node_group, world.exposure_ev - exposure_before_shading, daylight,
            )
        timing = {"seconds_to_png": render_png(scene, image)}
    postprocessing = {"compositor_device": scene.render.compositor_device}
    if args.engine == "cycles":
        postprocessing["denoising_device"] = (
            "GPU" if scene.cycles.denoising_use_gpu else "CPU"
        )
    parameters = render_parameters(
        world, place, config,
        renderer={
            "backend": "blender",
            "engine": args.engine,
            "version": bpy.app.version_string,
            "graphics_api": device["backend"],
            "device": device["device"],
            **postprocessing,
            "samples": scene.cycles.samples if args.engine == "cycles" else scene.eevee.taa_render_samples,
            "street_bounce": args.street_bounce,
            "street_sky": args.street_sky,
            "lighting_exposure_ev": exposure_before_shading,
        },
        sky_path=sky_path,
    )
    if not linear:
        parameters["display"] = display_parameters(scene.view_settings.exposure, daylight=daylight)
    record_render(image, parameters, linear=linear)
    crossing_gaps = Counter(world.local.architecture.level_crossing_gaps.values())
    road_gaps = len(world.local.architecture.road_crossing_gaps)
    shared_rail_gaps = sum(
        gap.shared_with_light_rail
        for gap in world.local.architecture.road_crossing_gaps
    )
    deck_end_gaps = len(world.local.architecture.road_deck_end_gaps)
    print(
        json.dumps(
            {
                "place": place["id"],
                "weather": world.weather,
                "exposure_before_shading_ev": exposure_before_shading,
                **({"snowflake_quads": snowflakes} if snowflakes else {}),
                "cloud_sun": environment.cloud_sun,
                "spatial_cloud_sun": cloud_lighting is not None or cycles_cloud_map is not None,
                "cloud_ambient_capture_s": round(cloud_ambient_s, 3),
                "submerged_caustic_s": round(caustic_s, 3),
                "sun_angle_rad": sun.data.angle,
                "eevee_sun_jitter": sun.data.use_shadow_jitter
                if args.engine == "eevee"
                else None,
                "eevee_samples": scene.eevee.taa_render_samples
                if args.engine == "eevee"
                else None,
                "cycles_sample_cap": scene.cycles.samples
                if args.engine == "cycles"
                else None,
                "surface": world.support,
                **(
                    {"unresolved_road_bridge_fragments": road_gaps} if road_gaps else {}
                ),
                **(
                    {"unresolved_shared_light_rail_fragments": shared_rail_gaps}
                    if shared_rail_gaps
                    else {}
                ),
                **(
                    {"unresolved_level_crossings": crossing_gaps}
                    if crossing_gaps
                    else {}
                ),
                **({"unjoined_road_deck_ends": deck_end_gaps} if deck_end_gaps else {}),
                "woody_instances": woody_instances,
                "regional_crown_instances": sum(len(sites) for _, sites in crown_sites),
                "visible_regional_crown_instances": visible_crowns,
                "eye_m": eye_m,
                "submerged_depth_m": round(world.submerged.depth, 3)
                if world.submerged is not None
                else None,
                **device,
                **postprocessing,
                "sky_radiance": str(sky_path),
                "passage_irradiance_volumes": probes,
                "passage_irradiance_bake_s": round(bake_s, 3),
                "woodland_sky_volume": args.engine == "eevee" and woodland,
                "woodland_sun_bake_s": round(woodland_bounce_s, 3),
                "street_bounce": {
                    "samples": bounce_count,
                    "seconds": round(receiver_s + bounce_s, 3),
                }
                if bounce_count
                else None,
                "street_sky": {
                    "samples": trace_count,
                    "seconds": round(receiver_s + trace_s, 3),
                    "probe_diffuse_capture_s": round(diffuse_capture_s, 3),
                    "shared_index_s": round(ray_index_s, 3),
                    "shared_index_faces": len(ray_index.face_materials)
                    if ray_index is not None
                    else None,
                    "below_deck": below_deck,
                    "woodland": woodland,
                }
                if trace_count
                else None,
                "reflection_levels_m": [round(plane.height, 3) for plane in planes],
                "reflection_capture_s": round(capture_s, 3),
                "transmission_prepare_s": round(refraction_s, 3),
                "sky_capture_s": round(sky_s, 3),
                **timing,
            }
        ),
        flush=True,
    )


def apply_daylight_response(tree, exposure_ev, daylight):
    """Apply the display response after atmosphere, leaving linear captures untouched."""
    output = next(node for node in tree.nodes if node.type == "GROUP_OUTPUT" and node.is_active_output)
    socket = output.inputs["Image"]
    colour = socket.links[0].from_socket
    y = vector(tree, "DOT_PRODUCT", colour, tuple(V_LUMA))
    y = math_node(tree, "MAXIMUM", y, 0.)
    scale = 1.
    for gain, knee in DAYLIGHT_BANDS:
        denominator = math_node(tree, "MULTIPLY_ADD", y, 2.0**exposure_ev / knee, 1.)
        scale = math_node(tree, "ADD", scale, math_node(tree, "DIVIDE", daylight * gain, denominator))
    tree.links.new(vector(tree, "SCALE", colour, scale=scale), socket)


def display_linear(paths, output):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    view = configure_research_view(scene)
    settings = scene.render.image_settings
    settings.file_format = "PNG"
    settings.color_mode = "RGB"
    settings.color_depth = "16"
    settings.compression = 0
    output.mkdir(parents=True, exist_ok=True)
    for path in paths:
        with path.open("rb") as source:
            parameters = read_linear_parameters(path, source)
            rgb = np.load(source, allow_pickle=False)
        if (
            not isinstance(rgb, np.ndarray)
            or rgb.ndim != 3
            or rgb.shape[2] != 3
            or not rgb.size
            or rgb.dtype.kind != "f"
            or rgb.dtype.itemsize != 4
            or not np.isfinite(rgb).all()
        ):
            raise ValueError(
                f"Expected finite scene-linear float32 RGB pixels in {path}"
            )
        height, width, _ = rgb.shape
        camera = (parameters or {}).get("resolved", {}).get("camera", {})
        compensation = camera.get("exposure_ev", 0.0)
        daylight = daylight_weight(camera.get("sun_up", 0.0))
        exposure_ev = DISPLAY_EXPOSURE_EV + compensation
        scene.view_settings.exposure = exposure_ev
        rgba = np.ones((height, width, 4), dtype="f4")
        rgba[:, :, :3] = daylight_rgb(rgb[::-1], compensation, daylight)
        image = bpy.data.images.new(
            path.stem, width, height, alpha=True, float_buffer=True
        )
        try:
            image.colorspace_settings.name = "Linear Rec.709"
            image.pixels.foreach_set(rgba.ravel())
            destination = (output / path.with_suffix(".png").name).resolve()
            image.save_render(str(destination), scene=scene)
        finally:
            bpy.data.images.remove(image)
        if parameters is not None:
            parameters["display"] = display_parameters(exposure_ev, daylight=daylight)
            write_png_parameters(destination, parameters)
        print(
            json.dumps(
                {"linear": str(path), "png": str(destination), **view, "exposure": exposure_ev}
            ),
            flush=True,
        )


def render_request():
    from outshine.materials.detail_cache import material_tiles
    from outshine.sources.elevation import shared_terrain_rasters
    from outshine.vegetation.template_cache import woodland_templates
    from outshine.world.scene import prepare_view

    place, config, options = json.loads(
        Path(sys.argv[sys.argv.index("--") + 1]).read_text()
    )
    cache = config.get("source_cache")
    with shared_terrain_rasters():
        world = prepare_view(place, config)
        with woodland_templates(cache), material_tiles(cache):
            render(world, place, config, SimpleNamespace(**options))


def display_request():
    paths, output = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text())
    display_linear(tuple(map(Path, paths)), Path(output))
