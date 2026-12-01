"""Render the refractive view to a Blender image on the reference GPU."""

from itertools import chain

import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader

from outshine.rendering.water_transmission import (
    CAPTURE_FRAGMENT,
    CAPTURE_SIZE,
    CAPTURE_VERTEX,
    CAUSTIC_SAMPLE,
    SEDIMENT_BUFFER_BYTES,
    SEDIMENT_SAMPLE,
    SEDIMENT_TYPE,
    aperture_geometry,
    sediment_parameters,
)
from outshine.water.optics import BED_MATERIAL


def capture_transmission(world, direct_sun, light_scale, detail_image):
    geometry = aperture_geometry(world, direct_sun)
    first = next(geometry, None)
    if first is None:
        return None
    field = world.caustics if np.any(np.asarray(direct_sun) > 0) else None
    pixels = field.pixels if field is not None else np.ones((1, 1), dtype="f2")
    buffer = gpu.types.Buffer("FLOAT", pixels.size, pixels.astype("f4").ravel())
    caustics = gpu.types.GPUTexture(pixels.shape[::-1], format="R16F", data=buffer)
    caustics.filter_mode(True)
    info = gpu.types.GPUShaderCreateInfo()
    interface = gpu.types.GPUStageInterfaceInfo("waterAperture")
    interface.smooth("VEC4", "radiance")
    interface.smooth("VEC4", "sunlight")
    interface.smooth("VEC3", "scattered")
    interface.smooth("VEC3", "receiver")
    info.vertex_in(0, "VEC4", "aperture")
    info.vertex_in(1, "VEC4", "light")
    info.vertex_in(2, "VEC4", "beam")
    info.vertex_in(3, "VEC3", "veil")
    info.vertex_in(4, "VEC3", "bedPoint")
    info.vertex_out(interface)
    info.fragment_out(0, "VEC4", "fragColor")
    info.sampler(0, "FLOAT_2D", "transmissionMap")
    info.sampler(1, "FLOAT_2D", "sedimentMap")
    info.push_constant("INT", "hasCaustics")
    info.push_constant("VEC4", "causticTransform")
    info.push_constant("VEC2", "causticSlope")
    info.push_constant("INT", "hasSediment")
    info.typedef_source(SEDIMENT_TYPE)
    info.uniform_buf(0, "SedimentDetail", "sediment")
    info.vertex_source(CAPTURE_VERTEX)
    info.fragment_source(CAUSTIC_SAMPLE + SEDIMENT_SAMPLE + CAPTURE_FRAGMENT)
    shader = gpu.shader.create_from_info(info)
    width, height = CAPTURE_SIZE
    offscreen = gpu.types.GPUOffScreen(width, height, format="RGBA16F")
    depth_test, depth_mask = gpu.state.depth_test_get(), gpu.state.depth_mask_get()
    try:
        with offscreen.bind():
            target = gpu.state.active_framebuffer_get()
            target.clear(color=(0, 0, 0, 0), depth=1)
            gpu.state.depth_test_set("LESS_EQUAL")
            gpu.state.depth_mask_set(True)
            shader.bind()
            shader.uniform_sampler("transmissionMap", caustics)
            shader.uniform_sampler("sedimentMap", caustics)
            sediment_buffer = gpu.types.GPUUniformBuf(
                gpu.types.Buffer("UBYTE", SEDIMENT_BUFFER_BYTES)
            )
            shader.uniform_block("sediment", sediment_buffer)
            shader.uniform_int("hasCaustics", int(field is not None))
            if field is not None:
                shader.uniform_float("causticTransform", field.transform)
                shader.uniform_float("causticSlope", field.flat_slope)
            sediment = None
            for batch in chain((first,), geometry):
                level = batch.sediment_level
                shader.uniform_int("hasSediment", int(level is not None))
                if level is not None:
                    if sediment is None:
                        sediment = gpu.texture.from_image(detail_image(BED_MATERIAL))
                        sediment.extend_mode("REPEAT")
                        shader.uniform_sampler("sedimentMap", sediment)
                    parameters = sediment_parameters(world.detail_frame, level, world.sun)
                    sediment_buffer.update(
                        gpu.types.Buffer("FLOAT", parameters.size, parameters.ravel())
                    )
                batch.light[:, :3] *= light_scale
                batch.beam[:, :3] *= light_scale
                batch.scatter[:] *= light_scale
                batch_for_shader(
                    shader,
                    "TRIS",
                    {
                        "aperture": batch.clip,
                        "light": batch.light,
                        "beam": batch.beam,
                        "veil": batch.scatter,
                        "bedPoint": batch.receiver,
                    },
                    indices=batch.faces.astype("i4", copy=False),
                ).draw(shader)
            buffer = target.read_color(0, 0, width, height, 4, 0, "FLOAT")
            buffer.dimensions = width * height * 4
            pixels = np.asarray(buffer, dtype="f4")
    finally:
        offscreen.free()
        gpu.state.depth_test_set(depth_test)
        gpu.state.depth_mask_set(depth_mask)
    image = bpy.data.images.new("Submerged scene", width, height, float_buffer=True)
    image.colorspace_settings.name = "Non-Color"
    image.alpha_mode = "CHANNEL_PACKED"
    image.pixels.foreach_set(pixels)
    image.update()
    return image
