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
    aperture_geometry,
)


def capture_transmission(world, direct_sun, light_scale=1.0):
    geometry = aperture_geometry(world, direct_sun)
    first = next(geometry, None)
    if first is None:
        return None
    info = gpu.types.GPUShaderCreateInfo()
    interface = gpu.types.GPUStageInterfaceInfo("waterAperture")
    interface.smooth("VEC4", "radiance")
    info.vertex_in(0, "VEC4", "aperture")
    info.vertex_in(1, "VEC4", "light")
    info.vertex_out(interface)
    info.fragment_out(0, "VEC4", "fragColor")
    info.vertex_source(CAPTURE_VERTEX)
    info.fragment_source(CAPTURE_FRAGMENT)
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
            for clip, light, triangles in chain((first,), geometry):
                light[:, :3] *= light_scale
                batch_for_shader(
                    shader,
                    "TRIS",
                    {"aperture": clip, "light": light},
                    indices=triangles.astype("i4", copy=False),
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
