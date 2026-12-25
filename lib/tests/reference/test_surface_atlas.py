import unittest
from unittest.mock import patch

import numpy as np
from outshine.rendering.image import gl_context


class SurfaceAtlasTest(unittest.TestCase):
    def test_ground_window_keeps_original_mip_coordinates(self):
        try:
            from outshine.rendering import glsl
            from outshine.rendering.surface_atlas import (
                SurfaceMap,
                atlas_defines,
                ground_windows,
                upload_surface_atlas,
            )

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx:
            fragment = "\n".join(("#version 410 core", *atlas_defines())) + "\n"
            fragment += glsl.shader(glsl.HERE / "surface_atlas.glsl")
            fragment += """
            uniform vec2 uv;
            uniform int level;
            out vec4 colour;
            void main() { colour = surfaceMapLevel(SURFACE_MAP_HABITAT_ROUGHNESS, uv, level); }
            """
            program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
            quad = ctx.vertex_array(program, [])
            target = ctx.simple_framebuffer((1, 1), components=4, dtype="f4")
            target.use()
            pixels = np.random.default_rng(16).random((137, 257, 4), dtype="f4")
            texture = ctx.texture((257, 137), 4, pixels, dtype="f4")
            texture.build_mipmaps()
            maps = {SurfaceMap.HABITAT_ROUGHNESS: texture}
            transforms = {SurfaceMap.HABITAT: (-.85, .94, 1., -1.)}
            window = ground_windows(maps, transforms, (0., 0.), .07)
            runs = []
            for bounds, dtype in ((None, "f4"), (window, "f4"), (None, "f2")):
                atlas, layout = upload_surface_atlas(ctx, program, maps, 1, windows=bounds, dtype=dtype)
                self.assertEqual(atlas.dtype, dtype)
                samples = []
                for level in range(9):
                    program["level"].value = level
                    for uv in ((.78, .87), (.85, .94), (.92, 1.01)):
                        program["uv"].value = uv
                        quad.render(vertices=3)
                        samples.append(np.frombuffer(target.read(components=4, dtype="f4"), dtype="f4"))
                runs.append((atlas.width * atlas.height, samples))
                atlas.release()
                layout.release()
            for resource in (texture, target, quad, program):
                resource.release()
            self.assertLess(runs[1][0], runs[0][0] / 8)
            np.testing.assert_allclose(runs[1][1], runs[0][1], atol=5e-5)
            np.testing.assert_allclose(runs[2][1], runs[0][1], atol=1e-3)

    def test_padded_mip_regions_match_native_sampling(self):
        try:
            from outshine.rendering import glsl
            from outshine.rendering.surface_atlas import (
                MAX_LEVELS,
                SurfaceMap,
                atlas_defines,
                mip_sizes,
                upload_surface_atlas,
            )

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx:
            fragment = "\n".join(("#version 410 core", *atlas_defines())) + "\n"
            fragment += glsl.shader(glsl.HERE / "surface_atlas.glsl")
            fragment += """
            uniform sampler2D nativeMap;
            uniform int role;
            uniform vec2 uv, dx, dy;
            layout(location=0) out vec4 reference;
            layout(location=1) out vec4 packedSample;
            void main() {
                reference = textureGrad(nativeMap, uv, dx, dy);
                vec2 localUV = role == SURFACE_MAP_SWARD_DETAIL ? fract(uv) : uv;
                packedSample = surfaceMapSample(role, localUV, dx, dy);
            }
            """
            program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
            quad = ctx.vertex_array(program, [])
            images = [ctx.texture((1, 1), 4, dtype="f4") for _ in range(2)]
            target = ctx.framebuffer(images)
            rng = np.random.default_rng(1965)
            maps = {}
            for role, dtype, size, channels in (
                (SurfaceMap.GROUND_TRANSITION, "f1", (13, 7), 4),
                (SurfaceMap.UNDERSTORY, "f1", (16, 8), 2),
                (SurfaceMap.COASTAL_SURF, "f2", (5, 17), 3),
                (SurfaceMap.SOLAR_SKY, "f4", (11, 6), 4),
                (SurfaceMap.HABITAT_ROUGHNESS, "f1", (9, 8), 1),
                (SurfaceMap.SWARD_DETAIL, "f4", (16, 8), 4),
            ):
                values = rng.random((*size[::-1], channels))
                data = (
                    (values * 255).astype("u1")
                    if dtype == "f1"
                    else values.astype(dtype)
                )
                texture = ctx.texture(size, channels, data, dtype=dtype)
                texture.repeat_x = texture.repeat_y = role == SurfaceMap.SWARD_DETAIL
                if role != SurfaceMap.SOLAR_SKY:
                    texture.build_mipmaps()
                maps[role] = texture
            maps[SurfaceMap.LUNAR_SKY] = maps[SurfaceMap.SOLAR_SKY]
            target.use()
            allocate = ctx.texture

            def filled_atlas(size, channels, *, dtype):
                # New texture storage may already contain zeros on some drivers.
                data = np.ones((*size[::-1], channels), dtype=dtype)
                return allocate(size, channels, data, dtype=dtype)

            with (
                patch.object(ctx, "texture", side_effect=filled_atlas),
                patch.object(type(texture), "read", side_effect=AssertionError("CPU readback")),
                patch.object(type(texture), "write", side_effect=AssertionError("CPU texture upload")),
            ):
                atlas, layout = upload_surface_atlas(
                    ctx, program, maps, 1, repeat=(SurfaceMap.SWARD_DETAIL,),
                )
            try:
                self.assertEqual(ctx.viewport, (0, 0, 1, 1))
                directory = np.frombuffer(layout.read(), dtype="i4").reshape(-1, 4)
                pixels = np.frombuffer(atlas.read(), dtype="f4").reshape(atlas.height, atlas.width, 4)
                x, y = directory[SurfaceMap.HORIZON * MAX_LEVELS, :2]
                np.testing.assert_array_equal(pixels[y-1:y+2, x-1:x+2], 0)
                for role, texture in maps.items():
                    for level, (w, h) in enumerate(mip_sizes(texture)):
                        x, y = directory[role * MAX_LEVELS + level, :2]
                        data = texture.read(level=level, alignment=1)
                        dtype = "u1" if texture.dtype == "f1" else texture.dtype
                        values = np.frombuffer(data, dtype=dtype).reshape(h, w, texture.components)
                        expected = np.zeros((h, w, 4), dtype="f4")
                        expected[..., 3] = 1
                        expected[..., :texture.components] = values
                        if texture.dtype == "f1":
                            expected[..., :texture.components] /= 255
                        mode = "wrap" if texture.repeat_x else "edge"
                        np.testing.assert_array_equal(
                            pixels[y-1:y+h+1, x-1:x+w+1],
                            np.pad(expected, ((1, 1), (1, 1), (0, 0)), mode=mode),
                        )
                program["nativeMap"].value = 0
                for role, texture in maps.items():
                    program["role"].value = role
                    texture.use(0)
                    for uv in ((0.37, 0.64), (0.0, 1.0), (1.0, 0.0), (1.3, -0.2)):
                        program["uv"].value = uv
                        for footprint in (0.5, 2.0, 3.1, 4.0, 64.0):
                            with self.subTest(role=role, uv=uv, footprint=footprint):
                                program["dx"].value = (footprint / texture.width, 0.0)
                                program["dy"].value = (0.0, 0.5 / texture.height)
                                quad.render(vertices=3)
                                expected, packed = [
                                    np.frombuffer(image.read(), dtype="f4")
                                    for image in images
                                ]
                                tolerance = 2 / 255 if texture.dtype == "f1" else 0.002
                                np.testing.assert_allclose(
                                    packed, expected, atol=tolerance
                                )
                program["role"].value = SurfaceMap.HORIZON
                quad.render(vertices=3)
                np.testing.assert_array_equal(
                    np.frombuffer(images[1].read(), dtype="f4"), 0
                )
            finally:
                for resource in (
                    quad,
                    target,
                    *images,
                    program,
                    atlas,
                    layout,
                    *set(maps.values()),
                ):
                    resource.release()

    def test_reserved_mips_keep_layout_and_bind_zero(self):
        try:
            from outshine.rendering import glsl
            from outshine.rendering.surface_atlas import (
                ReservedMipChain,
                SurfaceMap,
                atlas_defines,
                upload_surface_atlas,
            )

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx:
            fragment = "\n".join(("#version 410 core", *atlas_defines())) + "\n"
            fragment += glsl.shader(glsl.HERE / "surface_atlas.glsl")
            fragment += """
            uniform int role;
            out vec4 colour;
            void main() { colour = surfaceMapLevel(role, vec2(.5), 0); }
            """
            program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
            quad = ctx.vertex_array(program, [])
            target = ctx.simple_framebuffer((1, 1))
            size = (31, 19)
            images = [ctx.texture(size, 4, bytes([255]) * (31 * 19 * 4)) for _ in range(3)]
            for texture in images:
                texture.build_mipmaps()
            layouts = []
            roles = (SurfaceMap.HORIZON, SurfaceMap.HORIZON_WOODLAND, SurfaceMap.REGIONAL_WOODLAND)
            for hidden in (False, True):
                maps = dict(zip(roles, images, strict=True))
                if hidden:
                    maps[roles[0]] = ReservedMipChain(size)
                    maps[roles[1]] = ReservedMipChain(size)
                atlas, layout = upload_surface_atlas(ctx, program, maps, 1)
                target.use()
                layouts.append(atlas.size)
                for role in roles:
                    program["role"].value = role
                    quad.render(vertices=3)
                    value = 0 if hidden and role != roles[2] else 255
                    self.assertEqual(target.read(components=4), bytes([value]) * 4)
                atlas.release()
                layout.release()
            self.assertEqual(*layouts)
            for resource in (target, quad, program, *images):
                resource.release()
