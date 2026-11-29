import unittest
from dataclasses import replace
from math import pi, sqrt
from types import SimpleNamespace

import numpy as np
from outshine import Spotlight
from outshine.rendering.sky_environment import V_LUMA


class SpotlightsTest(unittest.TestCase):
    def test_geodetic_axes_and_photometric_colour(self):
        light = Spotlight(10, 20, 64, 90, 0, 60, 300, 50, (1, 0.7, 0.4))
        np.testing.assert_allclose(light.direction, (1, 0, 0), atol=1e-12)
        neutral = replace(light, linear_rgb=(1, 1, 1))
        self.assertAlmostEqual(
            V_LUMA @ light.reference_intensity, neutral.reference_intensity[0]
        )
        with self.assertRaises(ValueError):
            replace(light, radius_m=light.reach_m)

    def test_projected_spotlight_shadows_stay_in_their_atlas_tiles(self):
        try:
            from outshine.rendering import glsl
            from outshine.rendering.image import gl_context

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"OpenGL reference unavailable: {error}")

        import moderngl

        with context as ctx:
            fragment = glsl.shader(glsl.HERE / "reference.frag").replace(
                "#version 410 core", "#version 410 core\n#define OUTSHINE_SPOTLIGHTS", 1
            )
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader=fragment,
            )
            for name, unit in (
                ("shadowMap", 3),
                ("localShadowMap", 6),
                ("nearShadowMap", 9),
                ("spotlightData", glsl.SPOTLIGHT_TEXTURE_UNIT),
                ("spotlightDepth", glsl.SPOTLIGHT_DEPTH_UNIT),
            ):
                program[name].value = unit
            blocker = glsl.upload(
                ctx,
                program,
                "blocker",
                [(-0.3, -0.3, 2), (0.3, -0.3, 2), (0.3, 0.3, 2), (-0.3, 0.3, 2)],
                [(0, 1, 2, 3)],
                [(0, 0, 0, 0, 1), (128, 0, 0, 0, 1)],
            )
            light = Spotlight(0, 0, 4, 0, -90, 90, 300, 25)
            source = SimpleNamespace(datum=0, metric=lambda lon, lat: [(8 * lon, lat)])
            world = SimpleNamespace(
                spotlights=(light, replace(light, longitude=1)), source=source
            )
            ctx.enable(moderngl.DEPTH_TEST)
            data, atlas = glsl.render_spotlight_shadows(ctx, program, (blocker,), world)
            ctx.disable(moderngl.DEPTH_TEST)
            sample = ctx.program(
                vertex_shader=glsl.SCREEN,
                fragment_shader="#version 410 core\nconst float kPi = 3.14159265359;\n"
                + glsl.shader(glsl.ROOT / "src/render/shaders/metalRoughBrdf.glsl")
                + glsl.shader(glsl.HERE / "spotlights.glsl")
                + """
out vec4 colour;
void main() {
  const vec3 up = vec3(0., 0., 1.);
  int pixel = int(gl_FragCoord.x);
  int light = pixel == 2 ? 1 : 0;
  vec3 receiver = vec3(pixel == 2 ? 8. : float(pixel), 0., 0.);
  float visibility = spotlightVisibility(light, receiver, up);
  vec3 direct = localSpotlightRadiance(
      receiver, up, up, up, vec3(1.), vec3(0.), .6, 1., 0.);
  colour = vec4(visibility, direct);
}
""",
            )
            sample["spotlightData"].value = glsl.SPOTLIGHT_TEXTURE_UNIT
            sample["spotlightDepth"].value = glsl.SPOTLIGHT_DEPTH_UNIT
            sample["spotlightCount"].value = 2
            sample["spotlightShadowColumns"].value = 2
            target = ctx.simple_framebuffer((3, 1), components=4, dtype="f4")
            target.use()
            quad = ctx.vertex_array(sample, [])
            quad.render(vertices=3)
            values = np.frombuffer(
                target.read(components=4, dtype="f4"), dtype="f4"
            ).reshape(3, 4)
            np.testing.assert_allclose(values[:, 0], (0, 1, 1), atol=1e-6)
            self.assertEqual(values[0, 1], 0)
            self.assertGreater(values[1, 1], 0)
            softened = 16 + light.radius_m**2
            attenuation = 2 / (softened + 4 * sqrt(softened))
            fade = (1 - (4 / light.reach_m) ** 4) ** 2
            expected = light.reference_intensity[0] * attenuation * fade / pi
            self.assertAlmostEqual(values[2, 1], expected, delta=1e-8)
            self.assertEqual(ctx.error, "GL_NO_ERROR")
            for resource in (quad, target, sample, data, atlas, program):
                resource.release()
            blocker.release()
