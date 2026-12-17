"""Render the refractive view to a Blender image on the reference GPU."""

from itertools import chain

import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader

from outshine.rendering.refracted_bed import (
    BED_BUFFER_BYTES,
    BED_SAMPLE,
    BED_TYPE,
    bed_parameters,
)
from outshine.rendering.water_transmission import (
    APERTURE_BORDER_FRAGMENT,
    CAPTURE_FRAGMENT,
    CAPTURE_SIZE,
    CAPTURE_VERTEX,
    CAUSTIC_SAMPLE,
    aperture_geometry,
)


def aperture_pixels(texture, width, height):
    info = gpu.types.GPUShaderCreateInfo()
    info.vertex_in(0, "VEC2", "position")
    info.fragment_out(0, "VEC4", "fragColor")
    info.sampler(0, "FLOAT_2D", "apertureImage")
    info.vertex_source("void main() { gl_Position = vec4(position, 0., 1.); }")
    info.fragment_source(APERTURE_BORDER_FRAGMENT)
    shader = gpu.shader.create_from_info(info)
    offscreen = gpu.types.GPUOffScreen(width, height, format="RGBA16F")
    try:
        with offscreen.bind():
            gpu.state.depth_test_set("NONE")
            gpu.state.depth_mask_set(False)
            shader.bind()
            shader.uniform_sampler("apertureImage", texture)
            batch_for_shader(
                shader, "TRIS", {"position": [(-1., -1.), (3., -1.), (-1., 3.)]},
            ).draw(shader)
            target = gpu.state.active_framebuffer_get()
            buffer = target.read_color(0, 0, width, height, 4, 0, "FLOAT")
            buffer.dimensions = width * height * 4
            return np.asarray(buffer, dtype="f4")
    finally:
        offscreen.free()


def capture_transmission(world, direct_sun, light_scale, detail_image):
    geometry = aperture_geometry(world, direct_sun)
    first = next(geometry, None)
    if first is None:
        return None
    # Cycles compute selection does not initialize Blender offscreen drawing.
    gpu.init()
    field = world.caustics if np.any(np.asarray(direct_sun) > 0) else None
    pixels = field.pixels if field is not None else np.ones((1, 1), dtype="f2")
    buffer = gpu.types.Buffer("FLOAT", pixels.size, pixels.astype("f4").ravel())
    caustics = gpu.types.GPUTexture(pixels.shape[::-1], format="R16F", data=buffer)
    caustics.filter_mode(True)
    info = gpu.types.GPUShaderCreateInfo()
    interface = gpu.types.GPUStageInterfaceInfo("waterAperture")
    interface.smooth("VEC4", "radiance")
    interface.smooth("VEC4", "sunlight")
    interface.smooth("VEC4", "scattered")
    interface.smooth("VEC3", "receiver")
    info.vertex_in(0, "VEC4", "aperture")
    info.vertex_in(1, "VEC4", "light")
    info.vertex_in(2, "VEC4", "beam")
    info.vertex_in(3, "VEC4", "veil")
    info.vertex_in(4, "VEC3", "bedPoint")
    info.vertex_out(interface)
    info.fragment_out(0, "VEC4", "fragColor")
    info.sampler(0, "FLOAT_2D", "transmissionMap")
    info.sampler(1, "FLOAT_2D", "bedBaseMap")
    info.sampler(2, "FLOAT_2D", "bedCoverMap")
    info.push_constant("INT", "hasCaustics")
    info.push_constant("VEC4", "causticTransform")
    info.push_constant("VEC2", "causticSlope")
    info.push_constant("VEC3", "causticDecay")
    info.push_constant("INT", "bedMode")
    info.typedef_source(BED_TYPE)
    info.uniform_buf(0, "RefractedBed", "bed")
    info.vertex_source(CAPTURE_VERTEX)
    info.fragment_source(CAUSTIC_SAMPLE + BED_SAMPLE + CAPTURE_FRAGMENT)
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
            shader.uniform_sampler("bedBaseMap", caustics)
            shader.uniform_sampler("bedCoverMap", caustics)
            bed_buffer = gpu.types.GPUUniformBuf(
                gpu.types.Buffer("UBYTE", BED_BUFFER_BYTES)
            )
            shader.uniform_block("bed", bed_buffer)
            shader.uniform_int("hasCaustics", int(field is not None))
            if field is not None:
                shader.uniform_float("causticSlope", field.flat_slope)
            textures = {}
            for batch in chain((first,), geometry):
                mode = 0
                receivers, anchor, transform = batch.local_receivers(field)
                if transform is not None:
                    shader.uniform_float("causticTransform", transform)
                shader.uniform_float("causticDecay", batch.caustic_decay)
                if bed := batch.bed:
                    mode = 1 if bed.cover is None else 2
                    for name, layer in (("bedBaseMap", bed.base), ("bedCoverMap", bed.cover)):
                        if layer is not None:
                            texture = textures.get(layer.recipe)
                            if texture is None:
                                texture = gpu.texture.from_image(detail_image(layer.recipe))
                                texture.extend_mode("REPEAT")
                                textures[layer.recipe] = texture
                            shader.uniform_sampler(name, texture)
                    parameters = bed_parameters(world.detail_frame, bed, world.sun, anchor)
                    bed_buffer.update(gpu.types.Buffer("FLOAT", parameters.size, parameters.ravel()))
                shader.uniform_int("bedMode", mode)
                batch.light[:, :3] *= light_scale
                batch.beam[:, :3] *= light_scale
                batch.scatter_and_cover[:, :3] *= light_scale
                batch_for_shader(
                    shader,
                    "TRIS",
                    {
                        "aperture": batch.clip,
                        "light": batch.light,
                        "beam": batch.beam,
                        "veil": batch.scatter_and_cover,
                        "bedPoint": receivers,
                    },
                    indices=batch.faces.astype("i4", copy=False),
                ).draw(shader)
        pixels = aperture_pixels(offscreen.texture_color, width, height)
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
