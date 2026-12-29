import re
import unittest
from contextlib import ExitStack
from math import pi, tan
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.rendering.image import gl_context
from outshine.terrain.sandstone import PARACAS_YUMAQUE_UNIT, SANDSTONE_RECIPES


class GlslShadowTest(unittest.TestCase):
    def test_grazing_view_preserves_the_hemisphere_of_supplied_support_normals(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx:
            vertex = glsl.SCREEN.replace(
                "out vec2 ndc;",
                "out vec2 ndc; out vec3 point,smoothNormal,eyeOffset; uniform vec3 eye; out float blendWeight; "
                "uniform vec3 suppliedNormal;",
            ).replace(
                "gl_Position=vec4(ndc,0.,1.);",
                "gl_Position=vec4(ndc,0.,1.); point=vec3(ndc,0.); eyeOffset=point-eye; "
                "smoothNormal=suppliedNormal; blendWeight=0.;",
            )
            fragment = glsl.shader(glsl.HERE / "reference.frag").replace(
                "  float unresolvedWater = 0.;",
                "  colour=vec4(n,1.); return;\n  float unresolvedWater = 0.;",
            )
            program = ctx.program(vertex_shader=vertex, fragment_shader=fragment)
            quad = ctx.vertex_array(program, [])
            target = ctx.simple_framebuffer((2, 2), components=4, dtype="f4")
            fallback = ctx.texture((1, 1), 4, bytes(4))
            try:
                fallback.use(0)
                target.use()
                program["eye"].value = (-3.0, 0.0, 0.05)
                program["suppliedNormal"].value = (0.6, 0.0, 0.8)
                for support, expected in ((True, [0.6, 0.0, 0.8]), (False, [-0.6, 0.0, -0.8])):
                    program["hasSupportNormals"].value = support
                    quad.render(vertices=3)
                    pixels = np.frombuffer(target.read(components=3, dtype="f4"), dtype="f4")
                    np.testing.assert_allclose(pixels.reshape(4, 3), np.tile(expected, (4, 1)))
                program["hasSupportNormals"].value = True
                for supplied, expected in (
                    ((0.8, 0.0, -0.6), (0.8, 0.0, 0.6)),
                    ((1.0, 0.0, -1e-4), (1.0, 0.0, 1e-4)),
                    ((1.0, 0.0, 1e-4), (1.0, 0.0, 1e-4)),
                ):
                    program["suppliedNormal"].value = supplied
                    quad.render(vertices=3)
                    pixels = np.frombuffer(target.read(components=3, dtype="f4"), dtype="f4")
                    np.testing.assert_allclose(pixels.reshape(4, 3), np.tile(expected, (4, 1)), atol=1e-6)
            finally:
                fallback.release()
                target.release()
                quad.release()
                program.release()

    def test_ground_cover_weights_upload_with_the_vertex_stride(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        with context as ctx:
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader=(
                    "#version 410 core\nin float blendWeight, secondaryBlendWeight;\n"
                    "out vec4 color;\n"
                    "void main() { color = vec4(blendWeight, secondaryBlendWeight, 0., 1.); }"
                ),
            )
            weights = np.array([[0.1, 0.2], [0.5, 0.7], [1.0, 0.0]], dtype="f8")
            batch = glsl.upload(
                ctx,
                program,
                "ground",
                [(0, 0, 0), (1, 0, 0), (0, 1, 0)],
                [(0, 1, 2)],
                [(0, 0, 0, 0, 1)],
                ground_blend=weights,
            )
            try:
                data = batch.vertex_buffers[0].read()
                np.testing.assert_array_equal(
                    np.frombuffer(data, dtype="f4"), weights.astype("f4").ravel()
                )
            finally:
                batch.release()
                program.release()

    def test_smooth_bedrock_quads_use_the_shared_triangle_diagonal(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001 - glcontext can raise a plain Exception.
            self.skipTest(f"GLSL context unavailable: {error}")
        with context as ctx:
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader=(
                    "#version 410 core\nin vec3 smoothNormal;\nout vec4 color;\n"
                    "void main() { color = vec4(smoothNormal, 1.); }"
                ),
            )
            name = SANDSTONE_RECIPES[PARACAS_YUMAQUE_UNIT][1]["sand"]
            batch = glsl.upload(
                ctx, program, name,
                [(0, 0, 0), (1, 0, 0), (1, 1, 1), (0, 1, 0)],
                [(0, 1, 2, 3)], [(0, 0, 0, 0, 1)],
            )
            try:
                np.testing.assert_array_equal(
                    np.frombuffer(batch.indices.read(), dtype="i4"), [0, 1, 2, 0, 2, 3]
                )
            finally:
                batch.release()

    def test_reference_variants_fit_the_opengl_41_fragment_sampler_limit(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx:
            vertex = glsl.shader(glsl.HERE / "reference.vert")
            fragment = glsl.shader(glsl.HERE / "reference.frag")
            samplers = re.findall(
                r"\buniform\s+[iu]?sampler\w*\s+(\w+)(?:\s*\[[^\]]+\])?\s*;",
                fragment,
            )
            for defines in (
                (),
                ("OUTSHINE_SPOTLIGHTS",),
                ("OUTSHINE_LOCAL_SKYLIGHT",),
                ("OUTSHINE_SPOTLIGHTS", "OUTSHINE_LOCAL_SKYLIGHT"),
                ("OUTSHINE_SPOTLIGHTS", "OUTSHINE_LOCAL_SKYLIGHT", "OUTSHINE_OPAQUE_DEPTH"),
            ):
                with self.subTest(defines=defines):
                    program = ctx.program(
                        vertex_shader=vertex,
                        fragment_shader=glsl.surface_fragment(ctx, defines),
                    )
                    active = {
                        name: program[name].array_length
                        for name in samplers
                        if name in program
                    }
                    self.assertLessEqual(sum(active.values()), 16, active)
                    defaults = glsl.bind_surface_defaults(ctx, program)
                    supplied_by_scene = {
                        "veil", "cloudSunMap", "skySpecularMap", "surfaceAtlas", "waterSky"
                    }
                    optional = active.keys() - supplied_by_scene
                    units = {program[name].value for name in optional}
                    self.assertNotIn(0, units, optional)
                    self.assertEqual(len(units), len(optional), optional)
                    for texture in defaults:
                        texture.release()
                    program.release()

    def test_atlas_comparison_matches_a_separate_depth_texture_at_tile_edges(self):
        try:
            import moderngl
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx:
            fragment = (
                "#version 410 core\nout vec4 colour;\n"
                + glsl.shader(glsl.HERE / "shadow_atlas.glsl")
                + """
uniform sampler2DShadow separateDepth;
void main() {
    vec2 uv = (gl_FragCoord.xy - 2.5) / 8.;
    vec3 ray = vec3(uv, .5);
    colour = vec4(compareShadowDepth(ivec3(2, 1, 2), ray),
                  texture(separateDepth, ray), 0., 1.);
}
"""
            )
            program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
            quad = ctx.vertex_array(program, [])
            atlas = ctx.depth_texture((6, 5))
            atlas.compare_func = ""
            separate = ctx.depth_texture((2, 2))
            separate.filter = (moderngl.LINEAR, moderngl.LINEAR)
            separate.repeat_x = separate.repeat_y = False
            for unit, (texture, name, (x, y)) in enumerate(
                ((atlas, "shadowDepth", (2, 1)), (separate, "separateDepth", (0, 0)))
            ):
                depth = ctx.framebuffer(depth_attachment=texture)
                depth.use()
                depth.clear(depth=0)
                depth.clear(depth=0.75, viewport=(x, y, 2, 2))
                depth.clear(depth=0.25, viewport=(x + 1, y, 1, 1))
                texture.use(unit)
                program[name].value = unit
                depth.release()
            target = ctx.simple_framebuffer((12, 12), components=4, dtype="f4")
            target.use()
            quad.render(vertices=3)
            result = np.frombuffer(target.read(components=2, dtype="f4"), dtype="f4")
            atlas_values, separate_values = result.reshape(-1, 2).T
            self.assertTrue(np.any((separate_values > 0) & (separate_values < 1)))
            np.testing.assert_array_equal(atlas_values, separate_values)

    def test_skylight_gathers_match_independent_taps_on_slopes_and_tile_edges(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx:
            fragment = (
                "#version 410 core\nvec3 point;\nout vec4 colour;\n"
                + glsl.shader(glsl.HERE / "shadow_atlas.glsl")
                + glsl.shader(glsl.HERE / "local_skylight.glsl")
                + """
uniform vec2 slope;
void main() {
    ivec3 tile = ivec3(3, 2, 16);
    float row = gl_FragCoord.y - .5;
    vec2 scale = row < 129. ? vec2(128.) : vec2(128.3, 128.7);
    vec3 uv = vec3(vec2(gl_FragCoord.x - .5, mod(row, 129.)) / scale, .65);
    float near = compareShadowDepth(tile, vec3(uv.xy, uv.z - .01), slope);
    float far = compareShadowDepth(tile, vec3(uv.xy, .5), slope);
    float wide = 0.;
    for (int j = 0; j < 4; ++j) {
        vec2 offset = vec2((j & 1) * 2 - 1, (j >> 1) * 2 - 1);
        vec3 at = vec3(uv.xy + offset / 16., .5 + dot(slope, offset));
        wide += compareShadowDepth(tile, at, slope);
    }
    colour = vec4(skylightDepthVisibility(tile, uv, slope, .01, .5),
                  (1. - (far - near)) * (.25 * wide), 0., 1.);
}
"""
            )
            program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
            quad = ctx.vertex_array(program, [])
            atlas = ctx.depth_texture((23, 21))
            atlas.compare_func = ""
            atlas.write(np.random.default_rng(172).random((21, 23), dtype="f4"))
            atlas.use(0)
            program["shadowDepth"].value = 0
            target = ctx.simple_framebuffer((129, 258), components=4, dtype="f4")
            target.use()
            for slope in ((-.07, .13), (.17, -.21), (0., 0.), (.5, .25)):
                with self.subTest(slope=slope):
                    program["slope"].value = slope
                    quad.render(vertices=3)
                    result = np.frombuffer(target.read(components=2, dtype="f4"), dtype="f4")
                    actual, reference = result.reshape(2, -1, 2).transpose(2, 0, 1)
                    self.assertTrue(np.any((reference > 0) & (reference < 1)))
                    # Binary fractions preserve the interpolation weights.
                    # Independent UV additions at other offsets can
                    # round the fractional weights again.
                    np.testing.assert_array_equal(actual[0], reference[0])
                    np.testing.assert_allclose(actual[1], reference[1], rtol=0, atol=1.e-6)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_nearby_glazed_rooms_receive_sky_occlusion_without_woodland(self):
        from outshine.rendering import glsl

        world = SimpleNamespace(
            local={},
            eye=np.array([125.0, -54.0, 8.0]),
            submerged=None,
            woodland_floor=None,
        )
        vertices = world.eye + [[6, -1, 0], [6, 1, 0], [6, 1, 2], [6, -1, 2]]
        pane = (vertices, [(0, 1, 2, 3)])
        world.local["glass"] = pane
        self.assertIsNone(glsl.skylight_volume(world, False))
        world.local[glsl.WINDOW_GLAZING] = pane
        volume = glsl.skylight_volume(world, False)
        np.testing.assert_allclose(volume.centre, world.eye)
        self.assertEqual(volume.span, glsl.SKYLIGHT_SHADOW_SPAN)
        world.submerged = object()
        self.assertIsNone(glsl.skylight_volume(world, False))
        world.submerged = None
        world.eye = world.eye + [0, 0, 2 * volume.fade[1]]
        self.assertIsNone(glsl.skylight_volume(world, False))
        self.assertIsNotNone(glsl.skylight_volume(world, True))

    def test_local_skylight_reduces_only_occluded_irradiance_inside_its_reach(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001 - glcontext can raise a plain Exception.
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, patch.object(glsl, "SKYLIGHT_ATLAS_TILES", (4, 2)):
            fragment = (
                "#version 410 core\nvec3 point;\nout vec4 colour;\n"
                + glsl.shader(glsl.HERE / "shadow_atlas.glsl")
                + glsl.shader(glsl.HERE / "local_skylight.glsl")
                + """
uniform int stride = 1;
void main() {
  point = gl_FragCoord.x < 2. ? vec3(0.) : vec3(50., 0., 0.);
  vec3 normal = vec3(0., 0., gl_FragCoord.x < 1. ? 1. : -1.);
  float sampled = skylightVisibility(normal, normal, 1., normal, false, stride).diffuse.x;
  colour = vec4(occludedSkylight(vec3(1., .9, .75), normal), sampled);
}
"""
            )
            program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
            quad = ctx.vertex_array(program, [])
            atlas = ctx.depth_texture((20, 10))
            atlas.compare_func = ""
            depth = ctx.framebuffer(depth_attachment=atlas)
            target = ctx.simple_framebuffer((3, 1), components=4, dtype="f4")
            atlas.use(0)
            program["shadowDepth"].value = 0
            program["skylightShadowTile"].value = [(3 + 4 * (i % 4), 1 + 4 * (i // 4), 4) for i in range(8)]
            program["skylightCentre"].value = (0, 0, 0)
            program["skylightFade"].value = (36, 48)
            program["skylightInverseDepth"].value = 1. / 256
            frame = np.eye(4, dtype="f4")
            frame[2, 3] = 1.
            program["skylightFrame"].write(frame.tobytes() * 8)
            program["skylightRadiance"].write(
                np.array([0.25, 0.125, 0.0625], dtype="f4").tobytes() * 8
            )
            for blocked_rows, visible in ((0, 1.), (4, .5), (8, .03)):
                with self.subTest(blocked_rows=blocked_rows):
                    depth.use()
                    depth.clear(depth=1)
                    if blocked_rows:
                        depth.clear(depth=0.25, viewport=(3, 1, 16, blocked_rows))
                    target.use()
                    quad.render(vertices=3)
                    colour = np.frombuffer(
                        target.read(components=3, dtype="f4"), dtype="f4"
                    ).reshape(3, 3)
                    unoccluded = np.array((1, .9, .75))
                    shaded = visible * unoccluded
                    np.testing.assert_allclose(colour, (shaded, shaded, unoccluded), atol=1e-7)

            # Block one direction at a time. Its energy must survive the
            # four-sample resolve for every possible partition.
            target = ctx.simple_framebuffer((2, 2), components=4, dtype="f4")
            for i in range(8):
                depth.use()
                depth.clear(depth=1)
                depth.clear(depth=.25, viewport=(3 + 4 * (i % 4), 1 + 4 * (i // 4), 4, 4))
                target.use()
                for stride in (1, 2, 4, 1):
                    program["stride"].value = stride
                    quad.render(vertices=3)
                    data = np.frombuffer(target.read(components=4, dtype="f4"), "f4").reshape(4, 4)
                    expected = np.where(np.array([0, 1, 3, 2]) % stride == i % stride, 1 - stride / 8, 1.)
                    np.testing.assert_allclose(data[:, 3], expected, atol=1e-7)
                    self.assertAlmostEqual(float(data[:, 3].mean()), 7 / 8)

    def test_skylight_depth_preserves_transmission_through_stacked_leaves(self):
        try:
            import moderngl
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx:
            fragment = glsl.shader(glsl.HERE / "shadow.frag")
            fragment = fragment[:fragment.rindex("void main()")] + """
uniform float leafDepth;
void main() {
  if (!castsSkylightShadow(vec3(0., 0., leafDepth))) discard;
  gl_FragDepth = leafDepth;
}
"""
            program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
            quad = ctx.vertex_array(program, [])
            depth = ctx.depth_texture((512, 256))
            target = ctx.framebuffer(depth_attachment=depth)
            ctx.enable(moderngl.DEPTH_TEST)
            target.use()
            program["skylightSampleDirection"].value = (0., 0., 1.)

            def render(x, layers):
                target.clear(depth=1)
                ctx.viewport = (x, 0, 256, 256)
                program["skylightSampleOffset"].value = (x, 0)
                for z, transmission in layers:
                    program["leafDepth"].value = z
                    program["skylightShadowTransmission"].value = transmission
                    quad.render(vertices=3)
                return np.frombuffer(depth.read(), dtype="f4").reshape(256, 512)[:, x:x + 256].copy()

            single = render(0, ((0.25, .4),))
            layered = render(0, ((0.25, .4), (0.5, .3)))
            translated = render(256, ((0.25, .4), (0.5, .3)))
            solid = render(0, ((0.25, .4), (0.5, 0.)))
            self.assertAlmostEqual(float((single > .75).mean()), .4, delta=.007)
            self.assertAlmostEqual(float((layered > .75).mean()), .4 * .3, delta=.007)
            np.testing.assert_array_equal(layered, translated)
            self.assertTrue((solid < .75).all())
            for resource in (target, depth, quad, program):
                resource.release()

    def test_skylight_reflection_and_transmission_keep_directional_visibility(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, patch.object(glsl, "SKYLIGHT_ATLAS_TILES", (4, 2)):
            fragment = (
                "#version 410 core\nvec3 point = vec3(0.);\nout vec4 colour;\n"
                + glsl.shader(glsl.HERE / "shadow_atlas.glsl")
                + glsl.shader(glsl.HERE / "local_skylight.glsl")
                + """
void main() {
  float x = gl_FragCoord.x < 1. ? .8 : -.8;
  vec3 plane = vec3(0., 0., 1.);
  vec3 tilted = vec3(x, 0., .6);
  SkylightVisibility visibility = skylightVisibility(plane, tilted, .3);
  SkylightVisibility leaf = skylightVisibility(tilted, tilted, .3, plane, true, 1);
  colour = vec4(visibility.diffuse.x, visibility.specular.x, leaf.diffuse.x, leaf.transmission.x);
}
"""
            )
            program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
            quad = ctx.vertex_array(program, [])
            atlas = ctx.depth_texture((20, 10))
            atlas.compare_func = ""
            depth = ctx.framebuffer(depth_attachment=atlas)
            target = ctx.simple_framebuffer((2, 1), components=4, dtype="f4")
            program["shadowDepth"].value = 0
            program["skylightShadowTile"].value = [(3 + 4 * (i % 4), 1 + 4 * (i // 4), 4) for i in range(8)]
            program["skylightCentre"].value = (0, 0, 0)
            program["skylightFade"].value = (36, 48)
            program["skylightInverseDepth"].value = 1. / 256
            frames = np.tile(np.eye(4, dtype="f4"), (8, 1, 1))
            frames[:4, :3, 3] = (.8, 0, .6)
            frames[4:, :3, 3] = (-.8, 0, .6)
            program["skylightFrame"].write(frames.tobytes())
            program["skylightRadiance"].write(np.ones((8, 3), dtype="f4").tobytes())
            depth.use()
            depth.clear(depth=1)
            depth.clear(depth=.25, viewport=(3, 1, 16, 4))
            target.use()
            atlas.use(0)
            quad.render(vertices=3)
            pixels = np.frombuffer(target.read(components=4, dtype="f4"), dtype="f4").reshape(2, 4)
            np.testing.assert_allclose(pixels[:, 0], .5, atol=1e-6)
            self.assertLess(pixels[0, 1], .05)
            self.assertGreater(pixels[1, 1], .95)
            # For the tilted sheet only one sky direction reaches each
            # side. Reversing the tilt swaps the lit and shaded faces.
            np.testing.assert_allclose(pixels[:, 2:], [[.03, 1.], [1., .03]], atol=1e-6)
            # A blocker just behind the flat receiver cannot shade either
            # side, even when the interpolated shading normal is tilted.
            depth.use()
            depth.clear(depth=.5001)
            target.use()
            quad.render(vertices=3)
            pixels = np.frombuffer(target.read(components=4, dtype="f4"), dtype="f4").reshape(2, 4)
            np.testing.assert_allclose(pixels[:, 2:], 1., atol=1e-6)
            # Outside a capture the direction still contributes its full
            # weight, even if every texel in the atlas holds a blocker.
            # Exclude half of each lobe at the four projection limits.
            frames[[0, 1, 4, 5], 3, :3] = [
                (-1., 0., 0.), (0., 1., 0.), (0., 0., -1.), (0., 0., 1.),
            ]
            program["skylightFrame"].write(frames.tobytes())
            depth.use()
            depth.clear(depth=.25)
            target.use()
            quad.render(vertices=3)
            pixels = np.frombuffer(target.read(components=4, dtype="f4"), dtype="f4").reshape(2, 4)
            np.testing.assert_allclose(pixels, .5, atol=1e-6)
            for resource in (target, depth, atlas, quad, program):
                resource.release()

    def _skylight_frames(self, mesh, centres, projection, size, side, *, padded=False):
        try:
            import moderngl
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, patch.object(glsl, "SKYLIGHT_TILE", side):
            flags = ["#define OUTSHINE_LOCAL_SKYLIGHT"]
            if padded:
                flags.append("#define OUTSHINE_SHARED_SKY_FILTER")
            fragment = glsl.shader(glsl.HERE / "reference.frag", directives=flags)
            fragment = fragment[:fragment.index("  if (glazingPass == 1")] + """
  SkylightVisibility light = skylightVisibility(vec3(0., 0., 1.), vec3(.6, 0., .8), .6);
  float error = 0.;
  for (int i = 0; i < skySamples; ++i) {
    mat4 rows = transpose(skylightFrame[i]);
    vec3 incoming = -.5 * rows[2].xyz / skylightInverseDepth;
    error = max(error, length(rows[3].xyz - incoming));
  }
  colour = vec4(light.diffuse.x, light.specular.x, error, 1.);
}
"""
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"), fragment_shader=fragment,
            )
            casters, receiver = mesh(ctx, glsl, program)
            columns, rows, tile = glsl.sky_layout(padded)
            atlas = ctx.depth_texture((columns * tile, rows * tile))
            atlas.compare_func = ""
            placeholder = ctx.depth_texture((1, 1))
            placeholder.compare_func = ""
            shadows = ctx.framebuffer(depth_attachment=atlas)
            target = ctx.simple_framebuffer(size, components=4, dtype="f4")
            sky = np.ones((16, 32, 3), dtype="f4")
            world = SimpleNamespace(look=np.array((1., 0., 0.)))
            program["shadowDepth"].value = 0
            ctx.enable(moderngl.DEPTH_TEST)
            frames = []
            with ExitStack() as resources:
                depth = glsl.shadow_program(ctx, resources)
                bindings = [glsl.depth_batch(ctx, depth, batch, resources) for batch in casters]
                maps = None
                for centre in centres:
                    volume = glsl.SkylightVolume(centre, (24., 64.), (8., 10.))
                    placeholder.use(0)
                    shadows.use()
                    capture = glsl.sky_depth_volume(volume, np.zeros(3)) if padded else volume
                    if maps is None or not maps.matches(capture):
                        shadows.clear(depth=1)
                        maps = glsl.SkylightMaps(world, capture, 0, padded)
                        if padded:
                            maps.move_window(centre)
                        glsl.render_skylight(ctx, program, bindings, world, sky, maps, depth=depth)
                    elif padded and (changed := maps.move_window(centre)):
                        for i in changed:
                            x, y, size_px = maps.tile(i)
                            shadows.clear(depth=1, viewport=(x, y, size_px, size_px))
                        glsl.render_skylight(ctx, program, bindings, world, sky, maps, depth=depth, tiles=changed)
                    maps.bind(program, centre, volume)
                    target.use()
                    target.clear(depth=1)
                    atlas.use(0)
                    program["viewProjection"].write(projection.T.astype("f4").tobytes())
                    receiver.vao.render()
                    data = target.read(components=3, dtype="f4")
                    # Check all directions as used by the GPU. Matrix array
                    # readback via consecutive uniform locations is not portable.
                    pixels = np.frombuffer(data, dtype="f4").reshape(-1, 3)
                    self.assertLessEqual(pixels[:, 2].max(), 1.e-7)
                    frames.append(pixels[:, :2])
            for batch in (*casters, receiver):
                batch.release()
            for resource in (target, shadows, placeholder, atlas, program):
                resource.release()

            return frames

    def test_local_skylight_stays_on_world_receivers_during_a_walk(self):
        def mesh(ctx, glsl, program):
            placement = [(0, 0, 0, 0, 1)]
            faces = [(0, 1, 2), (0, 2, 3)]
            leaves = [
                glsl.upload(ctx, program, "foliage", [
                    (-2.61, -1.73, height), (2.19, -1.73, height + .41),
                    (2.19, 2.46, height + .54), (-2.61, 2.46, height + .13),
                ], faces, placement)
                for height in (1.69, 2.83)
            ]
            receiver = glsl.upload(
                ctx, program, "ground", [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)],
                faces, placement,
            )
            return leaves, receiver

        centres = [np.array((east, 0., .13 * east)) for east in np.linspace(-1.8, 1.8, 25)]
        frames = self._skylight_frames(mesh, centres, np.eye(4), (24, 24), 192)
        self.assertGreater(np.ptp(frames[0][:, 0]), .05)
        self.assertGreater(np.ptp(frames[0][:, 1]), .05)
        np.testing.assert_allclose(frames, np.broadcast_to(frames[0], np.shape(frames)), atol=2e-5)

        # Cross a capture boundary and retrace the same windows under leaves.
        path = [np.array([x, 0., 0.]) for x in (0., 2., 4., 6., 4., 2., 0.)]
        moving = self._skylight_frames(mesh, path, np.eye(4), (24, 24), 192, padded=True)
        np.testing.assert_allclose(moving, np.broadcast_to(frames[0], np.shape(moving)), atol=2e-5)

    def test_skylight_resolves_close_overhang_without_self_shadow(self):
        def mesh(ctx, glsl, program):
            def panel(width, height):
                vertices = [
                    (x * width, y * width, height)
                    for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))
                ]
                return glsl.upload(
                    ctx, program, "wall", vertices, [(0, 1, 2, 3)], [(0, 0, 0, 0, 1)]
                )

            return [panel(3, 0), panel(.5, .08)], panel(1, 0)

        frame, = self._skylight_frames(mesh, [np.zeros(3)], np.eye(4), (128, 128), 192)
        visibility = frame[:, 0].reshape(128, 128)
        self.assertLess(visibility[56:72, 56:72].mean(), .1)
        self.assertGreater(visibility[:8, :8].mean(), .98)

    def test_passage_floor_receives_sky_through_both_openings(self):
        def mesh(ctx, glsl, program):
            vertices = [(x, y, z) for x in (-2, 2) for y in (-6, 6) for z in (0, 3)]
            placement = [(0, 0, 0, 0, 1)]
            shell = [(0, 1, 3, 2), (4, 5, 7, 6), (1, 3, 7, 5)]
            walls = glsl.upload(ctx, program, "wall", vertices, shell, placement)
            floor = glsl.upload(ctx, program, "ground", vertices, [(0, 2, 6, 4)], placement)
            return [walls], floor

        projection = np.diag([0.5, 1 / 6, 1, 1])
        frame, = self._skylight_frames(mesh, [np.zeros(3)], projection, (1, 360), 192)

        # View factor from the centreline to a perpendicular 4 by 3 m opening.
        def opening(distance):
            diagonal = np.hypot(distance, 3)
            return (np.arctan(2 / distance) - distance / diagonal * np.arctan(2 / diagonal)) / np.pi

        depth = (np.arange(360) + 0.5) / 30
        expected = opening(depth) + opening(12 - depth)
        observed = frame[:, 0]
        np.testing.assert_allclose(
            observed.reshape(12, 30).mean(axis=1), expected.reshape(12, 30).mean(axis=1), atol=0.025
        )

    def test_sky_groups_keep_the_standard_path_for_unsupported_contexts_and_large_meshes(self):
        from outshine.rendering.sky_groups import SkyGroups, sky_bounds

        with ExitStack() as stack:
            for version, side in ((410, 512), (430, 511), (430, 512)):
                ctx = SimpleNamespace(version_code=version, extensions=set())
                groups = SkyGroups(ctx, stack, [object()], side)
                self.assertFalse(groups.skip)
                self.assertFalse(groups.jobs)
        vertices = np.eye(3, dtype="f4")
        placements = np.zeros((1024, 5), "f4")
        faces = np.tile([[0, 1, 2]], (1025, 1))
        axes = np.eye(3)[None]
        self.assertIsNone(sky_bounds(vertices, faces, placements, (None, axes)))
        self.assertIsNone(sky_bounds(vertices, faces[:10], placements, (None, axes * .1)))
        bounds = sky_bounds(vertices, faces, placements, (None, axes * .1))
        self.assertEqual(len(bounds), 129)
        self.assertTrue((np.linalg.norm(vertices - bounds[-1, :3], axis=1) <= bounds[-1, 3]).all())

    def test_compact_sky_casters_match_raster_depth_for_partial_groups_and_leaf_transmission(self):
        import moderngl
        from outshine.rendering import glsl

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        with context as ctx, ExitStack() as stack:
            depth = glsl.shadow_program(ctx, stack)
            rng = np.random.default_rng(91)
            centres = rng.uniform(-.1, .1, (126, 1, 3))
            # Include a final incomplete group, plus small triangles that
            # graze sample centres when the orthographic grid moves.
            vertices = (centres + rng.uniform(-.012, .012, (126, 3, 3))).reshape(-1, 3)
            faces = np.repeat(np.arange(len(vertices)).reshape(-1, 3), 8, axis=0)[:-3]
            placements = rng.uniform([-2., -2., -.6, -3., .4], [2., 2., .6, 3., 1.2], (1024, 5))
            batch = glsl.upload(ctx, depth, "leaves", vertices, faces, placements)
            stack.callback(batch.release)
            side = 64
            groups = glsl.SkyGroups(ctx, stack, [batch], side)
            if not groups.jobs:
                self.skipTest("Indirect shader storage unavailable")
            atlas = ctx.depth_texture((side, side))
            stack.callback(atlas.release)
            target = ctx.framebuffer(depth_attachment=atlas)
            stack.callback(target.release)
            target.use()
            ctx.enable(moderngl.DEPTH_TEST)
            for value, shift in ((0., 0.), (.35, .25), (.8, -.31)):
                matrix = np.eye(4)
                matrix[0, 3] = shift
                matrix[:3, :3] = [[.7, .1, .4], [.2, -.8, .07], [-.06, .04, .66]]
                offset, direction = (5, 3), (0., 0., 1.)
                depth["skylightSampleOffset"].value = offset
                depth["skylightSampleDirection"].value = direction
                depth["skylightShadowTransmission"].value = value
                target.clear(depth=1)
                glsl.draw_shadow_depth(ctx, depth, [(len(placements), batch.vao)], matrix, (0, 0, side))
                expected = np.frombuffer(atlas.read(), "f4")
                self.assertTrue((expected < 1).any())
                target.clear(depth=1)
                groups.draw(matrix, offset, direction, lambda _, value=value: value)
                np.testing.assert_array_equal(np.frombuffer(atlas.read(), "f4"), expected)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_skylight_candidates_include_every_snapped_direction(self):
        try:
            from outshine.rendering import glsl
        except ImportError as error:
            self.skipTest(f"GLSL unavailable: {error}")

        rng = np.random.default_rng(234)
        centre = np.array([13.156, -81.28, 93.1])
        world = SimpleNamespace(eye=centre, look=np.array([1., 0., 0.]))
        sites = rng.uniform(-350, 350, (4096, 5))
        sites[:, :3] += centre
        sites[:, 4] = rng.uniform(.1, 4, len(sites))
        vertices = np.float32([[-2, -3, -1], [5, 2, 14]])
        bounds = glsl.world_caster_bounds(vertices, sites.astype("f4"))
        for span in (glsl.SKYLIGHT_SHADOW_SPAN, (160., 400.)):
            keep = glsl.skylight_candidates(centre, span, *bounds)
            self.assertFalse(keep.all())
            for direction in rng.normal(size=(64, 3)):
                matrix = glsl.shadow_projection(
                    world, span, 0, resolution=glsl.SKYLIGHT_TILE,
                    direction=direction / np.linalg.norm(direction),
                )
                visible = glsl.shadow_caster_mask(matrix, *bounds)
                centres, axes = bounds
                transform = matrix[:3, :3].T
                distance = np.abs(centres @ transform + matrix[:3, 3])
                radius = np.abs(axes @ transform).sum(axis=1)
                np.testing.assert_array_equal(visible, (distance <= 1.0001 + radius).all(axis=1))
                self.assertFalse(np.any(visible & ~keep))

    def test_shadow_caster_mask_keeps_exact_contacts_on_both_sides(self):
        try:
            from outshine.rendering import glsl
        except ImportError as error:
            self.skipTest(f"GLSL unavailable: {error}")

        for count in (0, 127, 128, 4096):
            centres = np.zeros((count, 3))
            axes = np.zeros((count, 3, 3))
            # All three half axes contribute to the same clip plane.
            axes[:] = [[1, 1, 0], [1, -1, 1], [1, -1, -2]]
            contact = 1.0001 + 3
            outside = np.nextafter(contact, np.inf)
            centres[:, 0] = np.resize([0, contact, -contact, outside, -outside, 100], count)
            visible = glsl.shadow_caster_mask(np.eye(4), centres, axes)
            np.testing.assert_array_equal(visible, np.abs(centres[:, 0]) <= contact)

    def test_packed_skylight_preserves_group_order_and_instance_masks(self):
        from outshine.rendering import glsl

        rng = np.random.default_rng(136)
        ctx = SimpleNamespace(buffer=lambda rows: tuple(rows))

        def instance(count, scale):
            centres = rng.uniform(-2., 2., (count, 3))
            axes = rng.uniform(-scale, scale, (count, 3, 3))
            return SimpleNamespace(
                name="trees", bounds=(centres, axes), placements=np.arange(count), vao=object(),
            )

        def fixed(x):
            return SimpleNamespace(
                name="wall", fixed_box=np.array([[x, x + .3], [-.1, .2], [0, .5]]),
                bounds=None, placements=(0,), vao=object(),
            )

        groups = {
            0.: [fixed(-1.), instance(6, 2.), fixed(4.), instance(420, .01)],
            .2: [],
            .5: [instance(20, .3), fixed(0.), instance(110, .08)],
        }
        packed = glsl.SkylightCasters(groups)
        with patch.object(glsl, "shadow_vao", side_effect=lambda ctx, prog, batch, rows: (batch.vao, rows)):
            for angle in np.linspace(0, 2 * pi, 32, endpoint=False):
                c, s = np.cos(angle), np.sin(angle)
                matrix = np.array([[c, s, 0, .25], [-s, c, 0, 0], [0, 0, 1, -.1], [0, 0, 0, 1]])
                expected = []
                for transmission, batches in groups.items():
                    casters, _ = glsl.shadow_casters(ctx, None, batches, matrix)
                    if casters:
                        expected.append((transmission, casters))
                result = [(t, casters) for t, casters, _ in packed.project(ctx, None, matrix)]
                self.assertEqual(result, expected)

    def test_fixed_mesh_clipping_preserves_camera_mirror_and_shadow_samples(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, ExitStack() as stack:
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader="#version 410 core\nout vec4 colour; void main() { colour = vec4(1.); }",
            )
            stack.callback(program.release)
            target = ctx.simple_framebuffer((96, 64))
            stack.callback(target.release)
            target.use()
            draws = []
            for x, z in ((0, 0), (4, 0), (1, 0), (0, 4), (1e6, 0)):
                points = np.array([[x, -.5, z], [x + .5, -.5, z], [x, .5, z]])
                mesh = glsl.upload(ctx, program, "road", points, [(0, 1, 2)], [(0, 0, 0, 0, 1)])
                stack.callback(mesh.release)
                draws.append(mesh)
            bounds = stack.enter_context(patch.object(glsl, "_fixed_bounds", wraps=glsl._fixed_bounds))
            scene = glsl._SceneBatches(iter(draws))
            for scale, offset, rows in ((1, 0, [0, 2, 3]), (-1, 4, [1]), (1, -1e6, [4])):
                matrix = np.eye(4, dtype="f4")
                matrix[0, 0], matrix[0, 3] = scale, offset
                program["viewProjection"].write(matrix.T.copy())
                visible = list(glsl.view_batches(ctx, program, scene, matrix))
                self.assertEqual([id(b) for b in visible], [id(draws[i]) for i in rows])
                casters, resources = glsl.shadow_casters(ctx, program, scene, matrix)
                bounds.assert_called_once()
                self.assertFalse(resources)
                self.assertEqual(casters, [(1, draws[i].vao) for i in rows if i != 3])
                images = []
                for group in (draws, visible):
                    target.clear()
                    for batch in group:
                        batch.vao.render()
                    images.append(target.read())
                self.assertTrue(any(images[0]))
                self.assertEqual(*images)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_probe_clipping_keeps_sample_contacts_and_boxes_crossing_the_eye(self):
        from outshine.rendering import glsl

        # Thin strips between grid lines can still cover an entire row of
        # pixel centres. Move the same strips by half a pixel in each axis.
        size = (96, 64)
        draws = []
        for axis in (0, 1):
            for pixel in (0., .25, .45, .5, 1.):
                box = np.array([[-.8, .8], [-.8, .8], [-.1, .1]])
                box[axis] = (pixel + np.array([-.02, .02])) * 2 / size[axis]
                draws.append(SimpleNamespace(fixed_box=box))
        scene = glsl._SceneBatches(draws)
        matrix = np.eye(4)
        self.assertEqual(len(list(glsl._clip_fixed_meshes(scene, matrix))), len(draws))
        for offset, keep in ((0., [2, 3, 7, 8]), (.5, [0, 4, 5, 9])):
            matrix[:2, 3] = 2 * offset / np.array(size)
            visible = glsl._clip_fixed_meshes(scene, matrix, probe_size=size)
            self.assertEqual([id(b) for b in visible], [id(draws[i]) for i in keep])

        # Perspective can widen a box across the nearest sample. Retain
        # uncertain boxes even if their centres project between samples.
        matrix = np.eye(4)
        matrix[3] = (0., 0., 1., 0.)
        visible = glsl._clip_fixed_meshes(scene, matrix, probe_size=size)
        self.assertEqual(len(list(visible)), len(draws))
        # Both centres lie a quarter pixel from the nearest grid line.
        # Only the box with a large depth span reaches a sample centre.
        boxes = [
            SimpleNamespace(fixed_box=np.array([[.24 / 48, .26 / 48], [-.8, .8], [1 - dz, 1 + dz]]))
            for dz in (.1, .6)
        ]
        kept = glsl._clip_fixed_meshes(boxes, matrix, probe_size=size)
        self.assertEqual([id(b) for b in kept], [id(boxes[1])])

        odd = glsl._clip_fixed_meshes(scene, np.eye(4), probe_size=(97, 65))
        self.assertEqual([id(b) for b in odd], [id(draws[i]) for i in (0, 4, 5, 9)])

    def test_view_culling_preserves_instance_order_blend_and_normals_across_views(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, ExitStack() as stack:
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader="""#version 410 core
                    in float blendWeight;
                    in vec3 smoothNormal;
                    out vec4 colour;
                    void main() { colour = vec4(blendWeight, smoothNormal.xy * .5 + .5, 1.); }
                """,
            )
            stack.callback(program.release)
            target = ctx.simple_framebuffer((96, 64))
            stack.callback(target.release)
            target.use()
            sites = [(0, 0, 0, 0, 1), (9, 0, 0, 0, 1), (1.3, 0, 0, pi, 1.5), (0, 8, 0, 0, 1)]
            batch = glsl.upload(
                ctx, program, "foliage", [(0, 0, 0), (.7, 0, 0), (.3, .6, 0)], [(0, 1, 2)],
                sites, ground_blend=[.1, .4, .8], shading_normals=[(1, 0, 0)] * 3,
            )
            stack.callback(batch.release)
            for offset, rows in ((0, [0, 2]), (9, [1]), (20, [])):
                matrix = np.eye(4, dtype="f4")
                matrix[0, 3] = -offset
                program["viewProjection"].write(matrix.T.copy())
                target.clear()
                batch.vao.render(instances=len(sites))
                expected = target.read()
                self.assertEqual(bool(rows), any(expected))
                target.clear()
                visible = list(glsl.view_batches(ctx, program, [batch], matrix))
                self.assertEqual(len(visible), int(bool(rows)))
                for part in visible:
                    np.testing.assert_array_equal(part.placements, batch.placements[rows])
                    again, = glsl.view_batches(ctx, program, [batch], matrix.copy())
                    self.assertIs(again.vao, part.vao)
                    part.vao.render(instances=len(part.placements))
                self.assertEqual(target.read(), expected)
            batch.release_views()
            self.assertFalse(batch.views)
            self.assertEqual(batch.instances.read(), batch.placements.tobytes())
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_colour_commands_compact_in_order_across_templates_and_empty_groups(self):
        from outshine.rendering import glsl

        with ExitStack() as stack:
            fallback = glsl.ViewInstances(SimpleNamespace(version_code=410), stack, [object()], None)
            self.assertFalse(fallback.jobs)
        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        with context as ctx, ExitStack() as stack:
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader="""#version 410 core
                    in float blendWeight;
                    in vec3 smoothNormal;
                    out vec4 colour;
                    void main() { colour = vec4(blendWeight, smoothNormal.xy * .5 + .5, 1.); }
                """,
            )
            stack.callback(program.release)
            target = ctx.simple_framebuffer((96, 64))
            stack.callback(target.release)
            target.use()
            draws = []
            for n in (259, 137):
                sites = np.zeros((n, 5), dtype="f4")
                sites[:, 0] = np.where(np.arange(n) % 3 == 0, 8., 0.)
                sites[128:256, 0] = 8.
                sites[:, 3] = np.arange(n) / n
                sites[:, 4] = 1.
                batch = glsl.upload(
                    ctx, program, "foliage", [(0, 0, 0), (.7, 0, 0), (.3, .6, 0)], [(0, 1, 2)],
                    sites, ground_blend=[.1, .4, .8], shading_normals=[(1, 0, 0)] * 3,
                )
                stack.callback(batch.release)
                draws.append(batch)

            def vao(batch, stream):
                return glsl.surface_vao(ctx, program, batch.points, batch.indices, stream, batch.attributes)

            selector = glsl.ViewInstances(ctx, stack, draws, vao)
            if not selector.jobs:
                self.skipTest("No compute or indirect draw support")
            for x in (0, 8, 30, 0):
                matrix = np.eye(4, dtype="f4")
                matrix[0, 3] = -x
                program["viewProjection"].write(matrix.T.copy())
                target.clear()
                for batch in draws:
                    batch.vao.render(instances=len(batch.placements))
                expected = target.read()
                target.clear()
                for batch in glsl.view_batches(ctx, program, draws, matrix, indirect=selector):
                    array, first, count = selector.jobs[id(batch)]
                    array.render_indirect(selector.commands, count=count, first=first)
                    self.assertFalse(batch.views)
                selector.finish()
                self.assertEqual(target.read(), expected)
                ctx.memory_barrier(glsl.moderngl.BUFFER_UPDATE_BARRIER_BIT)
                commands = np.frombuffer(selector.commands.read(), "u4").reshape(-1, 5)
                stream = np.frombuffer(selector.stream.read(), "f4").reshape(-1, 5)
                for batch in draws:
                    _, first, count = selector.jobs[id(batch)]
                    rows = np.concatenate([stream[start:start+n] for _, n, _, _, start in commands[first:first+count]])
                    np.testing.assert_array_equal(rows, batch.placements[batch.placements[:, 0] == x])
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_probe_and_camera_only_write_commands_for_their_own_meshes(self):
        from outshine.rendering import glsl

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        with context as ctx, ExitStack() as stack:
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader="#version 410 core\nvoid main() {}",
            )
            stack.callback(program.release)

            def batch(n):
                sites = np.tile([0., 0., 0., 0., 1.], (n, 1))
                mesh = glsl.upload(
                    ctx, program, "foliage", [(0, 0, 0), (.7, 0, 0), (.3, .6, 0)], [(0, 1, 2)], sites,
                )
                stack.callback(mesh.release)
                return mesh

            def vao(mesh, stream):
                return glsl.surface_vao(ctx, program, mesh.points, mesh.indices, stream, mesh.attributes)

            common, camera, probe = batch(7), batch(257), batch(129)
            selector = glsl.ViewInstances(
                ctx, stack, [common, camera, probe], vao, substitutes={id(camera): probe},
            )
            if not selector.jobs:
                self.skipTest("No compute or indirect draw support")
            for light in (False, True, False):
                active, idle = (probe, camera) if light else (camera, probe)
                selector.commands.clear()
                list(glsl.view_batches(
                    ctx, program, [common, active], np.eye(4), indirect=selector,
                    probe_size=(480, 270) if light else None,
                ))
                if not light:
                    selector.refine_depth()
                selector.finish()
                ctx.memory_barrier(glsl.moderngl.BUFFER_UPDATE_BARRIER_BIT)
                commands = np.frombuffer(selector.commands.read(), "u4").reshape(-1, 5)
                for mesh in (common, active, idle):
                    _, first, count = selector.jobs[id(mesh)]
                    rows = commands[first:first + count]
                    if mesh is idle:
                        np.testing.assert_array_equal(rows, 0)
                    else:
                        self.assertEqual(rows[:, 1].sum(), len(mesh.placements))
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_view_parts_preserve_instance_order_across_group_and_template_boundaries(self):
        from outshine.rendering import glsl
        from outshine.rendering.view_instances import PART_CORNERS

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        with context as ctx, ExitStack() as stack:
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader="#version 410 core\nout vec4 colour; void main() { colour=vec4(1.); }",
            )
            stack.callback(program.release)
            # Sixteen full ranges alternate between two distant squares.
            # A final quad makes 17 ranges per instance, crossing lane 127.
            squares = np.array([[0., 0., 0.], [.5, 0., 0.], [.5, .5, 0.], [0., .5, 0.]])
            points = np.vstack((squares, squares + [8, 0, 0]))
            side = np.arange(17) % 2
            corners = 4 * side[:, None] + np.arange(4)
            faces = np.repeat(corners, PART_CORNERS // 6, axis=0)[:16 * (PART_CORNERS // 6) + 1]
            places = np.zeros((9, 5), dtype="f4")
            places[:, 0] = -8 * (np.arange(9) % 2)
            places[:, 4] = 1
            tree = glsl.upload(ctx, program, "foliage", points, faces, places)
            stem = glsl.upload(ctx, program, "bark", squares, faces[:1], places)
            stack.callback(tree.release)
            stack.callback(stem.release)

            def vao(batch, stream):
                return glsl.surface_vao(ctx, program, batch.points, batch.indices, stream, batch.attributes)

            draws = [tree, stem]
            selector = glsl.ViewInstances(ctx, stack, draws, vao, {tree.indices: (points, faces)})
            if not selector.jobs:
                self.skipTest("No compute or indirect draw support")
            self.assertEqual(selector.jobs[id(stem)][1:], (153, 1))
            for shift in (0., 30., 0.):
                matrix = np.eye(4, dtype="f4")
                matrix[0, 3] = shift
                list(glsl.view_batches(ctx, program, draws, matrix, indirect=selector))
                selector.finish()
                ctx.memory_barrier(glsl.moderngl.BUFFER_UPDATE_BARRIER_BIT)
                rows = np.frombuffer(selector.commands.read(), "u4").reshape(-1, 5)
                expected = places[:, :1] + 8 * side + shift == 0
                np.testing.assert_array_equal(rows[:-1, 1], expected.ravel())
                np.testing.assert_array_equal(rows[:-1, 4], np.arange(153))
                np.testing.assert_array_equal(rows[:-1, 2], np.tile(np.arange(17) * PART_CORNERS, 9))
                np.testing.assert_array_equal(rows[:-1, 0], np.tile([PART_CORNERS] * 16 + [6], 9))
                self.assertEqual(rows[-1, 1], 5 if shift == 0 else 0)

            # A single placed tree has no instance spheres. Only its large
            # crown needs commands, and the original placement must survive.
            single = glsl.upload(ctx, program, "foliage", points, faces, places[1:2])
            trunk = glsl.upload(ctx, program, "bark", squares, faces[:1], places[1:2])
            stack.callback(single.release)
            stack.callback(trunk.release)
            draws = [trunk, single]
            selector = glsl.ViewInstances(ctx, stack, draws, vao, {single.indices: (points, faces)})
            self.assertEqual(set(selector.jobs), {id(single)})
            matrix = np.eye(4, dtype="f4")
            list(glsl.view_batches(ctx, program, draws, matrix, indirect=selector))
            selector.finish()
            ctx.memory_barrier(glsl.moderngl.BUFFER_UPDATE_BARRIER_BIT)
            rows = np.frombuffer(selector.commands.read(), "u4").reshape(-1, 5)
            np.testing.assert_array_equal(rows[:, 1], side)
            stream = np.frombuffer(selector.stream.read(), "f4").reshape(-1, 5)
            np.testing.assert_array_equal(stream[rows[side == 1, 4]], np.tile(places[1], (8, 1)))

            # A scattered patch has one identity placement. Its fixed box
            # can leave the view entirely between two partial draws.
            ferns = glsl.upload(ctx, program, "woodland ferns", points, faces, places[:1], world_detail=True)
            stack.callback(ferns.release)
            self.assertIsNotNone(ferns.fixed_box)
            selector = glsl.ViewInstances(ctx, stack, [ferns], vao, {ferns.indices: (points, faces)})
            for shift in (0., 30., -8., 0.):
                matrix[0, 3] = shift
                visible = list(glsl.view_batches(ctx, program, [ferns], matrix, indirect=selector))
                if shift == 30.:
                    self.assertFalse(visible)
                    continue
                self.assertEqual(visible, [ferns])
                selector.finish()
                ctx.memory_barrier(glsl.moderngl.BUFFER_UPDATE_BARRIER_BIT)
                rows = np.frombuffer(selector.commands.read(), "u4").reshape(-1, 5)
                np.testing.assert_array_equal(rows[:, 1], 8 * side + shift == 0)
                np.testing.assert_array_equal(rows[:, 2], np.arange(17) * PART_CORNERS)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_instance_occlusion_keeps_depth_ties_holes_and_near_plane_intersections(self):
        from outshine.rendering import glsl

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        with context as ctx, ExitStack() as stack:
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader="#version 410 core\nout vec4 colour; void main() { colour=vec4(1.); }",
            )
            stack.callback(program.release)
            sites = np.array([
                (-.5, 0, 1, 0, 1), (.5, 0, 1, 0, 1), (0, 0, .77, 0, 1), (0, 0, .01, 0, 1),
                (1.09, 0, 1, 0, 1.5), (1.09, 0, 1, np.pi / 4, 1.5),
            ], dtype="f4")
            batch = glsl.upload(
                ctx, program, "foliage", [(-.05, -.05, 0), (.05, -.05, 0), (-.05, .05, -.02)], [(0, 1, 2)], sites,
            )
            stack.callback(batch.release)

            def vao(batch, stream):
                return glsl.surface_vao(ctx, program, batch.points, batch.indices, stream, batch.attributes)

            selector = glsl.ViewInstances(ctx, stack, [batch], vao)
            if not selector.jobs:
                self.skipTest("No compute or indirect draw support")
            depth = ctx.depth_texture((97, 130))
            stack.callback(depth.release)
            depth.compare_func = ""
            target = ctx.framebuffer(depth_attachment=depth)
            stack.callback(target.release)
            target.use()
            matrix = np.eye(4, dtype="f4")
            matrix[3] = (0, 0, 1, 0)

            def check_stream(kept):
                selector.finish()
                ctx.memory_barrier(glsl.moderngl.BUFFER_UPDATE_BARRIER_BIT)
                count = np.frombuffer(selector.commands.read(), "u4")[1]
                stream = np.frombuffer(selector.stream.read(), "f4").reshape(-1, 5)
                np.testing.assert_array_equal(stream[:count], sites[kept])

            def check_selection(kept, *, mask=None):
                list(glsl.view_batches(ctx, program, [batch], matrix, indirect=selector, depth=depth, mask=mask))
                check_stream(kept)

            # Additional occluders fill the left opening after the initial
            # selection. The right opening and depth tie must survive replay.
            target.clear(depth=np.log2(1.75) / np.log2(240001.))
            target.clear(depth=1., viewport=(23, 31, 1, 1))
            target.clear(depth=1., viewport=(73, 31, 1, 1))
            ctx.viewport = (0, 0, 97, 65)
            check_selection([0, 1, 2, 3])
            target.clear(depth=np.log2(1.75) / np.log2(240001.), viewport=(23, 31, 1, 1))
            selector.refine_depth()
            check_stream([1, 2, 3])

            # Two mirror slots share a depth texture. Only the second has
            # a one-pixel hole through which the left instance is visible.
            target.clear(depth=np.log2(1.75) / np.log2(240001.))
            target.clear(depth=1., viewport=(23, 65 + 31, 1, 1))
            for y, kept in ((0, [2, 3]), (65, [0, 2, 3]), (0, [2, 3])):
                ctx.viewport = (0, y, 97, 65)
                check_selection(kept)

            # The left box reaches column 7 of the 32-column water mask.
            # With three cells of wave padding, column 4 still contributes.
            # Keep the centre occluded to exercise the full footprint test.
            ctx.viewport = (0, 0, 97, 65)
            target.clear(depth=1.)
            target.clear(depth=0., viewport=(0, 32, 97, 1))
            coverage = ctx.buffer(reserve=18 * 4)
            stack.callback(coverage.release)
            mask = SimpleNamespace(rows=coverage, pad=(3, 2))
            for column, kept in ((4, [0, 3]), (3, [3]), (27, [1, 3]), (4, [0, 3])):
                rows = np.zeros(18, "u4")
                rows[9] = 1 << column
                coverage.write(rows)
                check_selection(kept, mask=mask)
            check_selection([0, 1, 2, 3, 5])

            # X and W share the depth term. The central box at z=.77
            # projects entirely between columns 72 and 73 despite its
            # depth range. Keep its neighbours and the eye-plane crossing.
            target.clear(depth=1.)
            matrix[0] = (.02, 0, 49 / 97, 0)
            check_selection([0, 1, 3])

            # Only the rotated copy reaches the last sample column. The
            # two placements have identical enclosing sphere radii.
            target.clear(depth=1.)
            matrix = np.eye(4, dtype="f4")
            check_selection([0, 1, 2, 3, 5])

            # The centre sample and its rounding guard are 1/8 pixel apart.
            # At .006 the nearest corner is .131 pixels away, at .005 it is .109.
            for scale, kept in ((.02, [2, 3, 4, 5]), (.006, [2, 3]), (.005, [0, 1, 2, 3])):
                matrix[0, 0] = matrix[1, 1] = scale
                ctx.viewport = (0, 65, 97, 65)
                check_selection(kept)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_shadow_instances_leave_cpu_batches_intact_without_base_instance(self):
        from outshine.rendering.shadow_instances import ShadowInstances

        ctx = SimpleNamespace(version_code=430, extensions={"GL_ARB_multi_draw_indirect"})
        with ExitStack() as stack:
            instances = ShadowInstances(ctx, stack, [object()], [object()], None, None)
            self.assertFalse(instances.skip)
            instances.draw(None, None, 128)
            instances.draw(None, None, 128, skylight=True)

    def test_indirect_shadow_instances_preserve_tiles_and_reset_counts(self):
        try:
            import moderngl
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        with context as ctx, ExitStack() as stack:
            depth = glsl.shadow_program(ctx, stack)
            rng = np.random.default_rng(94)
            batches = []
            for n, shift in ((141, -1.), (213, 2.), (67, 0.)):
                placements = rng.uniform([-1., -1., -.9, -3., .05], [1., 1., .9, 3., .25], (n, 5))
                placements[:, 0] += shift
                batch = glsl.upload(
                    ctx, depth, "foliage" if shift else "ground",
                    [(0, 0, 0), (2, 0, .2), (0, .8, 0)], [(0, 1, 2)], placements,
                )
                stack.callback(batch.release)
                batches.append(batch)
            instances = glsl.ShadowInstances(
                ctx, stack, batches[:2], batches, lambda batch, rows: glsl.shadow_vao(ctx, depth, batch, rows),
                glsl.sky_transmission,
            )
            if not instances.sky:
                self.skipTest("Indirect drawing unavailable")
            texture = ctx.depth_texture((128, 128))
            stack.callback(texture.release)
            target = ctx.framebuffer(depth_attachment=texture)
            stack.callback(target.release)
            target.use()
            ctx.enable(moderngl.DEPTH_TEST)
            depth["skylightSampleDirection"].value = (0., 0., 1.)
            for x in (0., -2., 10., 1., 0.):
                matrix = np.eye(4)
                matrix[0, 3] = x
                target.clear(depth=1)
                for batch in batches:
                    depth["skylightShadowTransmission"].value = glsl.sky_transmission(batch)
                    glsl.draw_shadow_depth(
                        ctx, depth, [(len(batch.placements), batch.vao)], matrix, (0, 0, 128),
                    )
                expected = np.frombuffer(texture.read(), "f4")
                self.assertEqual(bool((expected < 1.).any()), x != 10.)
                target.clear(depth=1)
                instances.draw(depth, matrix, 128, skylight=True)
                np.testing.assert_array_equal(np.frombuffer(texture.read(), "f4"), expected)
                commands = np.frombuffer(instances.commands.read(), "u4").reshape(-1, 5)
                counts = [np.count_nonzero(glsl.shadow_caster_mask(matrix, *b.bounds)) for b in batches]
                np.testing.assert_array_equal(commands[:, 1], counts)
            # Sunlight uses the same stream but only the first two templates.
            # Reset counts after a diffuse pass and disable leaf transmission.
            target.clear(depth=1)
            depth["skylightShadowTransmission"].value = 0.
            glsl.draw_shadow_depth(
                ctx, depth, [(len(b.placements), b.vao) for b in batches[:2]], matrix, (0, 0, 128),
            )
            expected = np.frombuffer(texture.read(), "f4")
            target.clear(depth=1)
            instances.draw(depth, matrix, 128)
            np.testing.assert_array_equal(np.frombuffer(texture.read(), "f4"), expected)
            commands = np.frombuffer(instances.commands.read(), "u4").reshape(-1, 5)
            np.testing.assert_array_equal(commands[:, 1], [*counts[:2], 0])
            # A tiny projection around the corner between four pixels has
            # no samples. Moving it to a centre must restore all candidates.
            tiny = np.diag([1e-6, 1e-6, 1e-6, 1.])
            for shift, expected_count in ((0., 0), (1 / 128, sum(len(b.placements) for b in batches))):
                tiny[:2, 3] = shift
                instances.draw(depth, tiny, 128, skylight=True)
                commands = np.frombuffer(instances.commands.read(), "u4").reshape(-1, 5)
                self.assertEqual(commands[:, 1].sum(), expected_count)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_shadow_caster_culling_preserves_clipped_depth(self):
        try:
            import moderngl
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001 - glcontext can raise a plain Exception.
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx:
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader="#version 410 core\nvoid main() {}\n",
            )
            ctx.enable(moderngl.DEPTH_TEST)
            placements = [
                (0, 0, 0, 0, 0.3),
                (1.5, 0.5, -0.3, pi, 0.6),
                (0, -1.4, 0.2, pi / 2, 0.5),
                (4, 0, 0, 0, 1),
                (0, 0, 3, 0, 1),
                (100, 0, 0, 0, 1),
            ]
            batch = glsl.upload(
                ctx,
                program,
                "foliage",
                [(0, 0, 0), (2, 0, 0), (0, 0.8, 0)],
                [(0, 1, 2)],
                placements,
            )
            projection = np.eye(4, dtype="f4")
            casters, resources = glsl.shadow_casters(ctx, program, [batch], projection)
            self.assertEqual([count for count, _ in casters], [3])
            texture = ctx.depth_texture((64, 64))
            target = ctx.framebuffer(depth_attachment=texture)
            target.use()
            target.clear(depth=1)
            glsl.draw_shadow_depth(
                ctx, program, [(len(placements), batch.vao)], projection, (0, 0, 64)
            )
            before = texture.read()
            self.assertLess(np.frombuffer(before, dtype="f4").min(), 1)
            target.clear(depth=1)
            glsl.draw_shadow_depth(ctx, program, casters, projection, (0, 0, 64))
            self.assertEqual(texture.read(), before)
            for resource in (target, texture, *resources):
                resource.release()
            with ExitStack() as shared:
                compact, = glsl.skylight_batches(ctx, program, [batch], np.zeros(3), (16, 32), shared)
                near, = glsl.skylight_batches(ctx, program, [compact], np.zeros(3), (16, 32), shared)
                self.assertIsNone(near.bounds)
                self.assertIs(near.vao, compact.vao)
                np.testing.assert_array_equal(compact.placements, batch.placements[:-1])
                self.assertEqual(compact.instances.read(), batch.placements[:-1].tobytes())
                for original, subset in zip(batch.bounds, compact.bounds, strict=True):
                    np.testing.assert_array_equal(subset, original[:-1])
                vertices = np.float32([[0, 0, 0, 1], [2, 0, 0, 1], [0, .8, 0, 1]])[:, :3]
                faces = np.broadcast_to(np.int32([0, 1, 2]), (1024, 3))
                distant = glsl.upload(ctx, program, "wall", vertices, faces, placements[-1:])
                shared.callback(distant.release)
                self.assertEqual(distant.points.read(), vertices.tobytes())
                self.assertEqual(distant.indices.read(), faces.tobytes())
                self.assertEqual(glsl.shadow_casters(ctx, program, [distant], projection), ([], []))
            batch.release()

    def test_street_skylight_tracks_eye_cells_and_reproduces_origin(self):
        from outshine.rendering import glsl

        anchor = np.array([3., 7., 1.5])

        def capture(east):
            eye = anchor + [east, 0., 0.]
            volume = glsl.skylight_volume(SimpleNamespace(eye=eye), True)
            result = glsl.skylight_capture(volume, eye, anchor)
            self.assertEqual(result.forward_offset, 0.)
            self.assertEqual(volume.forward_offset, 10.)
            self.assertEqual(result.span, volume.span)
            np.testing.assert_array_equal(volume.centre, anchor + [east, 0., 0.])
            return result.centre

        for step in (0., .5, -.5):
            np.testing.assert_array_equal(capture(step), anchor)
        self.assertGreater(capture(1.)[0], anchor[0])
        np.testing.assert_array_equal(capture(0.), anchor)

    def test_woodland_skylight_holds_near_turns_and_follows_distant_views(self):
        from outshine.rendering import glsl

        eye = np.array([3., 7., 1.5])
        anchor = eye + [0., 0., 3.5]

        def capture(offset):
            volume = glsl.SkylightVolume(anchor + offset, (128., 320.), (42., 62.))
            result = glsl.skylight_capture(volume, eye, anchor)
            np.testing.assert_array_equal(volume.centre, anchor + offset)
            return result.centre

        for offset in ([10., 0., 0.], [-10., 0., 0.], [0., 10., 0.], [0., -10., 0.]):
            np.testing.assert_array_equal(capture(offset), anchor)
        np.testing.assert_array_equal(capture([19.2, 0., 0.]), anchor + [10., 0., 0.])
        np.testing.assert_array_equal(capture([0., -40., 0.]), anchor + [0., -40., 0.])

    def test_sky_windows_preserve_receiver_grid_and_transmission_cells(self):
        from itertools import product

        from outshine.rendering import glsl

        anchor = np.array([17.3, -41.2, 5.5])
        world = SimpleNamespace(look=np.array([1., 0., 0.]))
        for span in (glsl.SKYLIGHT_SHADOW_SPAN, (128., 320.), (416., 1040.)):
            base = glsl.SkylightVolume(anchor, span, (36., 48.))
            side = glsl.SKYLIGHT_TILE
            for corner in product((-16, 16), repeat=3):
                centre = anchor + np.array(corner) * span[0] / side
                window = glsl.SkylightVolume(centre, span, base.fade)
                capture = glsl.sky_depth_volume(window, anchor)
                np.testing.assert_array_equal(capture.centre, anchor)
                maps = glsl.SkylightMaps(world, capture, 6016, True)
                matrices, tiles = maps.windows(centre)
                reference = glsl.SkylightMaps(world, window, 6016, False)
                # The shader derives the filter footprint once from the first
                # sky direction, also for padded captures and oblique axes.
                for views, atlas in ((matrices, tiles), reference.windows(centre)):
                    widths = 2 / np.linalg.norm(views[:, :2, :3].astype("f4"), axis=2)
                    np.testing.assert_allclose(widths, span[0], rtol=2e-7)
                    np.testing.assert_array_equal(atlas[:, 2], side)
                np.testing.assert_allclose(matrices[:, :2], np.array(reference.projections)[:, :2], atol=1e-12)
                for i, (matrix, tile) in enumerate(zip(matrices, tiles, strict=True)):
                    x, y, size = maps.tile(i)
                    self.assertEqual(tile[2], side)
                    shift = tile[:2] - [x, y]
                    self.assertTrue(np.all((0 <= shift) & (shift + side <= size)))
                    offset = maps.sample_offset(i)
                    np.testing.assert_allclose(tile[:2] + matrix[:2, 3] * (side / 2), offset)
                    np.testing.assert_array_equal(matrix[2], maps.projections[i][2])
            initial = maps.projections.copy()
            self.assertEqual(maps.move_window(anchor + [56 * span[0] / side, 0, 0]), ())
            other = anchor + [80 * span[0] / side, 0, 0]
            changed = maps.move_window(other)
            self.assertGreater(len(changed), 0)
            self.assertLess(len(changed), len(initial))
            self.assertEqual(changed, tuple(np.flatnonzero(np.any(initial != maps.projections, axis=(1, 2)))))
            self.assertEqual(maps.move_window(other), ())
            matrices, tiles = maps.windows(other)
            for i, (matrix, tile) in enumerate(zip(matrices, tiles, strict=True)):
                x, y, size = maps.tile(i)
                shift = tile[:2] - [x, y]
                self.assertTrue(np.all((0 <= shift) & (shift + side <= size)))
                np.testing.assert_allclose(tile[:2] + matrix[:2, 3] * (side / 2), maps.sample_offset(i))
            self.assertEqual(maps.move_window(anchor), changed)
            np.testing.assert_array_equal(maps.projections, initial)

    def test_shadow_tiles_update_independently_and_reproduce_the_origin(self):
        from unittest.mock import MagicMock

        from outshine.rendering import glsl

        world = SimpleNamespace(sun=np.array([0., 0., 1.]), eye=np.zeros(3), look=np.array([0., 1., 0.]))
        ctx, target, program = MagicMock(), MagicMock(), MagicMock()
        tiles = glsl.shadow_atlas_layout()[2]
        retained = glsl.ShadowTiles(world, world.sun, target)

        def step(east, height=0.):
            target.clear.reset_mock()
            world.eye = np.array([east, 0., height])
            query = glsl.render_shadows(ctx, program, [], world, tiles, depth=program, retained=retained)
            self.assertEqual(query is None, not retained.updated)
            self.assertEqual(target.clear.call_count, len(retained.updated))
            for name in retained.updated:
                x, y, side = tiles[name]
                target.clear.assert_any_call(depth=1, viewport=(x, y, side, side))
            for name in ("localShadowTile", "nearShadowTile"):
                np.testing.assert_array_equal(retained.valid[name][2], retained.valid["midShadowTile"][2])
            return set(retained.updated)

        self.assertEqual(step(0.), set(tiles))
        initial = retained.valid.copy()
        self.assertFalse(step(.001))
        self.assertEqual(step(.01), {"nearShadowTile"})
        near = glsl.shadow_passes(world, world.sun)[-1][2]
        np.testing.assert_array_equal(retained.valid["nearShadowTile"][:2], near[:2])
        self.assertEqual(step(.5), {"nearShadowTile"})
        self.assertEqual(step(1.), {"nearShadowTile", "localShadowTile"})
        self.assertNotIn("regionalShadowTile", step(5.))
        self.assertIn("regionalShadowTile", step(80.))
        self.assertEqual(step(0.), set(tiles))
        for name in tiles:
            np.testing.assert_array_equal(retained.valid[name], initial[name])
        self.assertEqual(step(0., 12.), {"nearShadowTile", "localShadowTile", "midShadowTile"})
        world.sun = np.array([0., .6, .8])
        self.assertEqual(step(0., 12.), set(tiles))

    def test_turns_move_sample_windows_without_redrawing_any_depth_map(self):
        from unittest.mock import MagicMock

        from outshine.rendering import glsl

        sun = np.array([0., .6, .8])
        world = SimpleNamespace(eye=np.array([12., -9., 3.]), look=np.array([1., 0., 0.]), sun=sun)
        tiles = glsl.shadow_atlas_layout(resident=True)[2]
        compact = glsl.shadow_atlas_layout()[2]
        retained = glsl.ShadowTiles(world, sun, MagicMock())
        baseline = glsl.ShadowTiles(world, sun, MagicMock())
        origin = world.eye
        for east in (0., .5, 7., 80., 0.):
            world.eye = origin + [east, 0., 0.]
            for index, angle in enumerate(np.linspace(0., 2 * pi, 17)):
                world.look = np.array([np.cos(angle), np.sin(angle), 0.])
                samples = glsl.shadow_passes(world, sun)
                original = glsl.shadow_passes(world, sun)
                baseline.select(original, compact, world.eye)
                changed, windows = retained.select(samples, tiles, world.eye)
                if index or east == .5:
                    self.assertFalse(retained.updated)
                else:
                    self.assertIn("nearShadowTile", retained.updated)
                retained.valid.update((tile, matrix) for _, tile, matrix in changed)
                for (_, tile, sample), (_, _, before) in zip(samples, original, strict=True):
                    np.testing.assert_array_equal(sample[:2], before[:2])
                    x, y, side = tiles[tile]
                    u, v, size = windows[tile]
                    self.assertEqual(size, compact[tile][2])
                    self.assertTrue(x <= u <= x + side - size and y <= v <= y + side - size)
                    capture = retained.valid[tile]
                    np.testing.assert_array_equal(capture[2], sample[2])
                    # The same receiver must land on the same atlas texel
                    # under the sampling and rasterization transforms.
                    pixel = sample[:2] * (size / 2)
                    pixel[:, 3] += np.array([u, v]) + size / 2
                    raster = capture[:2] * (side / 2)
                    raster[:, 3] += np.array([x, y]) + side / 2
                    np.testing.assert_allclose(pixel, raster, atol=1e-10, rtol=0.)

    def test_walking_light_uses_the_whole_tile_in_every_direction_and_on_return(self):
        from unittest.mock import MagicMock

        from outshine.rendering import glsl

        sun = np.array([0., 0., 1.])
        origin = np.array([12., -9., 3.])
        world = SimpleNamespace(eye=origin, look=np.array([1., 0., 0.]), sun=sun)
        tiles = glsl.shadow_atlas_layout(resident=True)[2]
        width = 64.
        retained = glsl.ShadowTiles(world, sun, MagicMock(), station_width=width)
        key = "nearShadowTile"
        for metres in (0., 24., -24., 0.):
            world.eye = origin + [metres, 0., 0.]
            for angle in np.linspace(0., 2 * pi, 9):
                world.look = np.array([np.cos(angle), np.sin(angle), 0.])
                samples = glsl.shadow_passes(world, sun)
                first = key not in retained.valid
                changed, windows = retained.select(samples, tiles, world.eye)
                self.assertEqual(key in retained.updated, first)
                retained.valid.update((tile, matrix) for _, tile, matrix in changed)
                self.assertEqual(windows[key], tiles[key])
                sample = samples[-1][2]
                np.testing.assert_array_equal(retained.valid[key], sample)
                point = sample @ np.r_[world.eye, 1.]
                np.testing.assert_allclose(point[:2], [2 * metres / width, 0.], atol=1e-12)
                local = "localShadowTile"
                self.assertEqual(windows[local], tiles[local])
                field = samples[-2][2]
                np.testing.assert_array_equal(retained.valid[local], field)
                # The outer cascade keeps its texel pitch in every direction.
                uv = field @ np.r_[world.eye, 1.]
                self.assertLess(np.linalg.norm(uv[:2]), .02)
                texels = np.linalg.norm(field[0, :3]) * windows[local][2] / 2
                self.assertAlmostEqual(texels, glsl.LOCAL_SHADOW_RESOLUTION / glsl.LOCAL_SHADOW_SPAN[0])

    def test_near_window_reuses_padding_up_to_both_atlas_edges(self):
        from unittest.mock import MagicMock

        from outshine.rendering import glsl

        sun = np.array([0., 0., 1.])
        origin = np.array([.003, -.005, 2.])
        world = SimpleNamespace(eye=origin, look=np.array([1., 0., 0.]))
        tiles = glsl.shadow_atlas_layout(resident=True)[2]
        retained = glsl.ShadowTiles(world, sun, MagicMock())
        name = "nearShadowTile"
        texel = glsl.NEAR_SHADOW_WIDTH / glsl.NEAR_SHADOW_RESOLUTION
        margin = (tiles[name][2] - glsl.NEAR_SHADOW_RESOLUTION) * texel / 2 - glsl.NEAR_SHADOW_OFFSET

        def move(east):
            world.eye = origin + [east, 0., 0.]
            passes = glsl.shadow_passes(world, sun)
            changed, windows = retained.select(passes, tiles, world.eye)
            retained.valid.update((tile, matrix) for _, tile, matrix in changed)
            return windows[name]

        initial = move(0.)
        depth = retained.valid[name]
        self.assertEqual(move(texel)[0], initial[0] + 1)
        self.assertFalse(retained.updated)
        for sign in (-1, 1):
            world.look = np.array([float(sign), 0., 0.])
            u, _, size = move(sign * margin)
            x, _, side = tiles[name]
            self.assertEqual(u, x if sign < 0 else x + side - size)
            self.assertNotIn(name, retained.updated)
            move(sign * (margin + texel))
            self.assertEqual(retained.updated, (name,))
            move(0.)
            np.testing.assert_array_equal(retained.valid[name], depth)

        # Walking backwards leaves enough space until the camera turns.
        world.look = np.array([-1., 0., 0.])
        move(6.)
        self.assertFalse(retained.updated)
        world.look = -world.look
        move(6.)
        self.assertIn(name, retained.updated)
        move(6.)
        self.assertFalse(retained.updated)
        world.eye = origin + [6., 0., 12.]
        retained.select(glsl.shadow_passes(world, sun), tiles, world.eye)
        self.assertEqual(set(retained.updated), {name, "localShadowTile", "midShadowTile"})

    def test_sun_clear_preserves_sky_depth_in_the_shared_atlas(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, patch.multiple(
            glsl, REGIONAL_SHADOW_RESOLUTION=128, LOCAL_SHADOW_RESOLUTION=64,
            NEAR_SHADOW_RESOLUTION=64, SKYLIGHT_TILE=16,
        ):
            size, _, tiles = glsl.shadow_atlas_layout()
            atlas = ctx.depth_texture(size)
            target = ctx.framebuffer(depth_attachment=atlas)
            try:
                target.use()
                target.clear(depth=.25)
                expected = np.frombuffer(atlas.read(), dtype="f4").reshape(size[::-1]).copy()
                glsl.clear_sun_tiles(target, tiles)
                for x, y, side in tiles.values():
                    expected[y:y + side, x:x + side] = 1.
                np.testing.assert_array_equal(np.frombuffer(atlas.read(), dtype="f4"), expected.ravel())
            finally:
                target.release()
                atlas.release()

    def test_unlit_sun_and_moon_leave_only_the_sky_or_a_complete_depth_sampler(self):
        try:
            from outshine.rendering import glsl
        except ImportError as error:
            self.skipTest(f"OpenGL reference unavailable: {error}")

        for resident in (False, True):
            columns, rows, side = glsl.sky_layout(resident)
            self.assertEqual(
                glsl.shadow_atlas_layout(resident=resident, direct=False),
                ((columns * side, rows * side), 0, {}),
            )
            self.assertEqual(
                glsl.shadow_atlas_layout(resident=resident, direct=False, skylight=False),
                ((1, 1), 0, {}),
            )

    def test_sky_and_celestial_depth_tiles_do_not_overlap(self):
        try:
            from outshine.rendering import glsl
        except ImportError as error:
            self.skipTest(f"OpenGL reference unavailable: {error}")

        for resident, sky in ((False, False), (True, False), (False, True), (True, True)):
            (width, height), sky_y, tiles = glsl.shadow_atlas_layout(resident=resident, skylight=sky)
            columns, rows, side = glsl.sky_layout(resident)
            if resident:
                # The sunlight tiles alone determine the resident allocation.
                self.assertEqual(width, tiles["regionalShadowTile"][2] + tiles["midShadowTile"][2])
                self.assertEqual(height, tiles["midShadowTile"][2] + tiles["nearShadowTile"][2])
            self.assertGreaterEqual(columns * rows, np.prod(glsl.SKYLIGHT_ATLAS_TILES))
            sky_w, sky_h = columns * side, rows * side
            bounds = [(0, sky_y, sky_w, sky_y + sky_h)] if sky else []
            for x, y, side in tiles.values():
                bounds.append((x, y, x + side, y + side))
            for i, (left, bottom, right, top) in enumerate(bounds):
                self.assertTrue(0 <= left < right <= width and 0 <= bottom < top <= height)
                for x0, y0, x1, y1 in bounds[:i]:
                    self.assertTrue(right <= x0 or top <= y0 or left >= x1 or bottom >= y1)

    def test_mid_range_shadows_blend_both_edges_and_keep_distant_blockers(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, patch.multiple(
            glsl, REGIONAL_SHADOW_RESOLUTION=128, LOCAL_SHADOW_RESOLUTION=64,
            NEAR_SHADOW_RESOLUTION=64, SKYLIGHT_TILE=16,
        ):
            world = SimpleNamespace(
                sun=np.array([0., 0., 1.]), eye=np.zeros(3), look=np.array([0., 1., 0.])
            )
            source = glsl.shader(glsl.HERE / "reference.frag")
            fragment = source[: source.rindex("void main(){")] + """
void main() {
    // At each transition, .92 lies halfway through the .84 to 1 fade.
    float x[5] = float[5](0., .92 * 48., 100., .92 * 192., 220.);
    vec3 p = vec3(x[int(gl_FragCoord.x)], 12., 0.);
    colour = vec4(celestialVisibility(p, vec3(0., 0., 1.)));
}
"""
            program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
            program["sun"].value = tuple(world.sun)
            size, _, tiles = glsl.shadow_atlas_layout()
            atlas = ctx.depth_texture(size)
            atlas.compare_func = ""
            depth = ctx.framebuffer(depth_attachment=atlas)
            depth.use()
            depth.clear(depth=1)
            # Populate the production matrices and tile addresses, then supply
            # controlled blocker depths instead of drawing a particular tree.
            with patch.object(glsl, "draw_shadow_depth"):
                glsl.render_shadows(ctx, program, [], world, tiles, depth=program)
            quad = ctx.vertex_array(program, [])
            view = ctx.simple_framebuffer((5, 1), components=1, dtype="f4")

            def block(name, height, span):
                x, y, side = program[name].value
                depth.use()
                depth.clear(depth=0.5 - height / span, viewport=(x, y, side, side))
                view.use()
                atlas.use(0)
                quad.render(vertices=3)
                return np.frombuffer(view.read(components=1, dtype="f4"), dtype="f4")

            mid = block("midShadowTile", 12, glsl.LOCAL_SHADOW_SPAN[1])
            np.testing.assert_allclose(mid, [1, 0.5, 0, 0.5, 1], atol=1e-5)
            # A blocker beyond the shared 512 m sunward plane affects every level.
            distant = block("regionalShadowTile", 600, glsl.REGIONAL_SHADOW_SPAN[1])
            np.testing.assert_allclose(distant, 0)
            for resource in (quad, program, view, depth, atlas):
                resource.release()

    def test_local_celestial_shadows_keep_contact_and_soften_with_distance(self):
        try:
            import moderngl
            from outshine.rendering import glsl
        except ImportError as error:
            self.skipTest(f"GLSL reference dependencies unavailable: {error}")
        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001 - glcontext can raise a plain Exception.
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx:
            source = glsl.shader(glsl.HERE / "reference.frag")
            declaration = source[: source.rindex("void main(){")]
            fragment = (
                declaration
                + """
uniform bool shadowStrip;
uniform bool grazingWall;
void main() {
    if (grazingWall) {
        float x = (gl_FragCoord.x / 512. - .5) * 6.;
        vec2 span = vec2(nearShadowWidth, localShadowSpan.y);
        float slope = 78.;
        // Derivatives of world coordinates perturb the measured plane at grazing angles.
        float measuredSlope = slope + 6. * sin(gl_FragCoord.x);
        vec3 n = normalize(vec3(measuredSlope, 0., 1.));
        vec3 uv = vec3(.5 + x / float(nearShadowTile.z), .5,
                       .5 + x * slope * span.x / (float(nearShadowTile.z) * span.y));
        colour = vec4(localDepthVisibility(nearShadowTile, uv, span, nearShadowMatrix,
                                           n, n.z, 10.), 0., 0., 1.);
        return;
    }
    if (shadowStrip) {
        float x = (gl_FragCoord.x / 512. - .5) * .4;
        colour = vec4(celestialVisibility(vec3(x, 0., 0.), vec3(0., 0., 1.)), 0., 0., 1.);
        return;
    }
    vec3 normal = vec3(0., 0., gl_FragCoord.x < 1. ? 1. : -1.);
    colour = vec4(celestialVisibility(vec3(0.), normal), 0., 0., 1.);
}
"""
            )
            program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
            scale = 2 / glsl.NEAR_SHADOW_WIDTH
            projection = np.diag([scale, scale, 1, 1]).astype("f4").tobytes()
            for name in ("shadowMatrix", "midShadowMatrix", "localShadowMatrix", "nearShadowMatrix"):
                program[name].write(projection)
            program["sun"].value = (0, 0, 1)
            program["regionalShadowSpan"].value = glsl.REGIONAL_SHADOW_SPAN
            program["localShadowSpan"].value = glsl.LOCAL_SHADOW_SPAN
            program["midShadowWidth"].value = glsl.MID_SHADOW_WIDTH
            program["nearShadowWidth"].value = glsl.NEAR_SHADOW_WIDTH

            size = glsl.NEAR_SHADOW_RESOLUTION
            atlas = ctx.depth_texture((size + 2, size))
            atlas.compare_func = ""
            atlas.repeat_x = atlas.repeat_y = False
            atlas.use(0)
            near_fb = ctx.framebuffer(depth_attachment=atlas)
            near_fb.use()
            near_fb.clear(depth=1)
            program["shadowDepth"].value = 0
            program["regionalShadowTile"].value = (size, 0, 1)
            program["localShadowTile"].value = (size + 1, 0, 1)
            program["midShadowTile"].value = (size + 1, 0, 1)
            program["nearShadowTile"].value = (0, 0, size)

            view = ctx.simple_framebuffer((2, 1), components=4, dtype="f4")
            quad = ctx.vertex_array(program, [])
            ctx.disable(moderngl.DEPTH_TEST)
            for gap, expected in ((0.0, 1.0), (0.04, 0.0)):
                with self.subTest(gap=gap):
                    near_fb.use()
                    near_fb.clear(
                        depth=0.5 - gap / glsl.LOCAL_SHADOW_SPAN[1],
                        viewport=(0, 0, size, size),
                    )
                    view.use()
                    quad.render(vertices=3)
                    visibility = np.frombuffer(
                        view.read(components=1, dtype="f4"), dtype="f4"
                    )
                    np.testing.assert_array_equal(visibility, [expected, expected])

            program["shadowStrip"].value = True
            strip = ctx.simple_framebuffer((512, 1), components=4, dtype="f4")
            x = ((np.arange(512) + 0.5) / 512 - 0.5) * 0.4

            def edge(gap):
                near_fb.use()
                near_fb.clear(depth=1)
                near_fb.clear(
                    depth=0.5 - gap / glsl.LOCAL_SHADOW_SPAN[1],
                    viewport=(0, 0, size // 2, size),
                )
                strip.use()
                quad.render(vertices=3)
                return np.frombuffer(strip.read(components=1, dtype="f4"), dtype="f4")

            # The half-plane covers three quarters and one quarter at the
            # two nearest texel centres, with a linear transition between taps.
            texel = glsl.NEAR_SHADOW_WIDTH / size
            contact = np.interp(x / texel, [-1.5, -0.5, 0.5, 1.5], [0, 0.25, 0.75, 1])
            np.testing.assert_allclose(edge(0.16), contact, atol=1e-4)

            for gap, tolerance in ((2.0, 0.003), (8.0, 0.006), (32.0, 0.025)):
                with self.subTest(blocker_distance=gap):
                    visibility = edge(gap)
                    # Visible fraction of the uniform solar disc past a straight edge.
                    t = np.clip(x / (gap * tan(0.0046542)), -1, 1)
                    expected = 0.5 + (np.arcsin(t) + t * np.sqrt(1 - t * t)) / np.pi
                    self.assertLess(np.mean(np.abs(visibility - expected)), tolerance)

            solar = edge(8.0)
            # A grazing sun must not disable filtering when the moon lights the wall.
            program["shadowMoon"].value = True
            program["sun"].value = (1, 0, 0)
            program["moonDirection"].value = (0, 0, 1)
            program["moonHalfAngleRad"].value = program["sunHalfAngleRad"].value
            np.testing.assert_allclose(edge(8.0), solar, atol=1e-5)

            program["grazingWall"].value = True
            for gap, expected in ((0.0, 1.0), (0.15, 0.0)):
                near_fb.use()
                for column in range(-4, 4):
                    height = (column + 0.5) * texel * 78 - gap
                    near_fb.clear(
                        depth=0.5 + height / glsl.LOCAL_SHADOW_SPAN[1],
                        viewport=(size // 2 + column, 0, 1, size),
                    )
                strip.use()
                quad.render(vertices=3)
                result = np.frombuffer(strip.read(components=1, dtype="f4"), dtype="f4")
                np.testing.assert_allclose(result, expected, atol=1e-4)
