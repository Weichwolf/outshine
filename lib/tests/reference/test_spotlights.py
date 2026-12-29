import unittest
from contextlib import ExitStack
from dataclasses import replace
from math import pi, sqrt
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from outshine import Spotlight
from outshine.architecture.buildings.entrance_canopies import CANOPY_LIGHT_CD
from outshine.architecture.buildings.interiors.entrance_lighting import (
    ENTRANCE_LIGHT_CD,
)
from outshine.architecture.buildings.stoop_lighting import (
    STOOP_LIGHT_INTENSITY_CD,
    StoopLuminaire,
)
from outshine.architecture.site_plan import ArchitecturePlan
from outshine.materials.palette import (
    ENTRANCE_LIGHT_LENS,
    ENTRANCE_LIGHT_RGB,
    EXTERIOR_ENTRANCE_LIGHT_LENS,
    surface_emission,
)
from outshine.rendering.sky_environment import V_LUMA
from outshine.world.architecture_lights import (
    EXTERIOR_LIGHT_FULL_SUN_UP,
    EXTERIOR_LIGHT_OFF_SUN_UP,
    architecture_spotlights,
    exterior_entrance_light_level,
)


class SpotlightsTest(unittest.TestCase):
    def test_canopy_emission_and_spotlight_follow_the_same_twilight_level(self):
        frame = SimpleNamespace(lat=47.0, lon=10.0, metres=(75_000, 111_000), datum=400)
        plan = ArchitecturePlan(
            entrance_canopies={0: SimpleNamespace(light_position=(0, 0, 3))},
            entrance_luminaires=((0, 2, 3),),
            stoop_luminaires=(StoopLuminaire((0, 0, 1), (1, 0, 0)),),
        )
        self.assertEqual(exterior_entrance_light_level(1.0), 0.0)
        self.assertEqual(exterior_entrance_light_level(-1.0), 1.0)
        mid = (EXTERIOR_LIGHT_FULL_SUN_UP + EXTERIOR_LIGHT_OFF_SUN_UP) / 2
        level = exterior_entrance_light_level(mid)
        self.assertAlmostEqual(level, 0.5)
        self.assertEqual(
            [
                light.intensity_cd
                for light in architecture_spotlights(frame, plan, exterior_level=0)
            ],
            [ENTRANCE_LIGHT_CD],
        )
        exterior, interior, stoop = architecture_spotlights(
            frame, plan, exterior_level=level
        )
        self.assertAlmostEqual(exterior.intensity_cd, CANOPY_LIGHT_CD / 2)
        self.assertEqual(interior.intensity_cd, ENTRANCE_LIGHT_CD)
        self.assertAlmostEqual(stoop.intensity_cd, STOOP_LIGHT_INTENSITY_CD / 2)
        np.testing.assert_allclose(
            stoop.direction, (1 / sqrt(2), 0, -1 / sqrt(2)), atol=1e-12
        )
        self.assertEqual(
            surface_emission(EXTERIOR_ENTRANCE_LIGHT_LENS, 0), (0.0, 0.0, 0.0)
        )
        np.testing.assert_allclose(
            surface_emission(EXTERIOR_ENTRANCE_LIGHT_LENS, level),
            np.array(ENTRANCE_LIGHT_RGB) / 2,
        )
        self.assertEqual(surface_emission(ENTRANCE_LIGHT_LENS, 0), ENTRANCE_LIGHT_RGB)

    def test_geodetic_axes_and_photometric_colour(self):
        light = Spotlight(10, 20, 64, 90, 0, 60, 300, 50, (1, 0.7, 0.4))
        np.testing.assert_allclose(light.direction, (1, 0, 0), atol=1e-12)
        neutral = replace(light, linear_rgb=(1, 1, 1))
        self.assertAlmostEqual(
            V_LUMA @ light.reference_intensity, neutral.reference_intensity[0]
        )
        with self.assertRaises(ValueError):
            replace(light, radius_m=light.reach_m)

    def test_atlas_keeps_reach_intersections_and_reflected_views(self):
        from outshine.rendering.glsl import spotlights_in_views

        frame = SimpleNamespace(datum=0, metric=lambda lon, lat: [(lon, lat)])
        edge = Spotlight(0, 2, 0, 0, -90, 90, 300, 1)
        reflected = replace(edge, longitude=8)
        outside = replace(edge, longitude=12)
        world = SimpleNamespace(spotlights=(edge, reflected, outside), frame=frame)
        camera = np.eye(4)
        mirror = np.eye(4)
        mirror[0] = [-1, 0, 0, 8]
        self.assertEqual(spotlights_in_views(world, [camera]), (edge,))
        self.assertEqual(
            spotlights_in_views(world, [camera, mirror]), (edge, reflected)
        )
        self.assertEqual(spotlights_in_views(world, []), world.spotlights)

    def test_resident_atlas_respects_device_and_scene_budgets(self):
        from outshine.rendering import glsl

        ctx = SimpleNamespace(info={"GL_MAX_TEXTURE_SIZE": 1024})
        world = SimpleNamespace(spotlights=())
        textures = Mock(), Mock()
        with patch.object(glsl, "render_spotlight_shadows", return_value=textures) as render:
            with ExitStack() as resources:
                for limit, count in ((1024, 0), (1024, 5), (16384, 257)):
                    ctx.info["GL_MAX_TEXTURE_SIZE"] = limit
                    world.spotlights = (None,) * count
                    self.assertEqual(glsl.resident_spotlights(ctx, None, (), world, resources), ())
                render.assert_not_called()
                ctx.info["GL_MAX_TEXTURE_SIZE"] = 1024
                world.spotlights = (None,) * 4
                self.assertEqual(glsl.resident_spotlights(ctx, None, (), world, resources), textures)
                render.assert_called_once_with(ctx, None, (), world)
                for texture in textures:
                    texture.release.assert_not_called()
            for texture in textures:
                texture.release.assert_called_once_with()

    def test_heading_orients_the_beam_even_at_vertical_pitch(self):
        from outshine.rendering.glsl import spotlight_projection

        origin = np.array([122.0, -87.0, 13.0])
        for heading in (0, 37, 180, 256):
            for pitch in (-90, -55, 0, 35, 90):
                light = Spotlight(0, 0, 0, heading, pitch, 90, 100, 12)
                projection = spotlight_projection(light, origin)
                axis = np.array(light.direction)
                angle = np.deg2rad(heading)
                right = np.array([np.cos(angle), -np.sin(angle), 0])
                up = np.cross(right, axis)
                for offset, xy in ((0, (0, 0)), (right, (1, 0)), (up, (0, 1))):
                    clip = projection @ np.r_[origin + 2 * (axis + offset), 1]
                    np.testing.assert_allclose(clip[:2] / clip[3], xy, atol=1e-12)

    def test_spotlight_spheres_preserve_oriented_casters(self):
        from outshine.rendering import glsl

        rng = np.random.default_rng(37)
        placements = rng.uniform(-20, 20, (2048, 5)).astype("f4")
        placements[:, 4] = rng.uniform(0.01, 3, len(placements))
        placements[:3] = [(0, 0, 0, 0, 1), (0, 0, 4, 0, 1), (0, 0, -8, 0, 1)]
        centres, axes = glsl.world_caster_bounds(
            np.array([[-0.2, -1, -2], [0.2, 1, 2]], dtype="f4"), placements,
        )
        spheres = np.column_stack((centres, np.linalg.norm(axes, axis=(1, 2))))
        for heading, pitch in ((0, -90), (37, -25), (115, 5)):
            light = Spotlight(0, 0, 4, heading, pitch, 100, 300, 12)
            planes = glsl.clip_planes(glsl.spotlight_projection(light, np.array([0., 0., 4.])))
            normals = planes[:, :3].T
            radius = np.abs(axes @ normals).sum(axis=1)
            expected = (centres @ normals + planes[:, 3] + radius >= -1e-4).all(axis=1)
            np.testing.assert_array_equal(
                glsl.spotlight_caster_mask(planes, centres, axes, spheres), expected,
            )

    def test_depth_pass_matches_full_shader_and_preserves_shared_buffers(self):
        import moderngl
        from outshine.rendering import glsl
        from outshine.rendering.image import gl_context

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        with context as ctx:
            # Retain the former full-shader depth branch as a reference.
            fragment = glsl.shader(glsl.HERE / "reference.frag").replace(
                "void main(){",
                "uniform bool shadowPass;\nvoid main(){if (shadowPass) {gl_FragDepth=gl_FragCoord.z; return;}",
                1,
            )
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader=fragment,
            )
            defaults = glsl.bind_surface_defaults(ctx, program)
            defaults[0].use(0)
            water = ctx.texture_array((1, 1, 2), 3)
            program["waterSky"].value = 10
            water.use(10)

            def panel(name, placements):
                return glsl.upload(
                    ctx,
                    program,
                    name,
                    [(-0.5, -0.3, 0), (0.5, -0.3, 0), (0, 0.5, 0.2)],
                    [(0, 1, 2)],
                    placements,
                )

            draws = (
                panel("ground", [(1, 0, 1, 0, 1)]),
                panel(
                    "painted iron",
                    [(-1, 0, 1, 0.7, 1.4), (0, 1, 2, -0.3, 0.8), (80, 0, 1, 0, 1)],
                ),
                panel("water", [(0, 0, 3, 0, 4)]),
                panel(glsl.WINDOW_GLAZING, [(0, 0, 3, 0, 4)]),
            )
            matrices = [
                glsl.spotlight_projection(
                    Spotlight(0, 0, 4, heading, pitch, 100, 300, 12),
                    np.array([0.0, 0.0, 4.0]),
                )
                for heading, pitch in ((0, -90), (23, -65))
            ]
            depth = ctx.depth_texture((256, 128))
            target = ctx.framebuffer(depth_attachment=depth)
            target.use()
            ctx.enable(moderngl.DEPTH_TEST)
            target.clear(depth=1)
            glsl.draw_spotlight_depth(ctx, draws, matrices, 2, 128)
            actual = depth.read()

            with ExitStack() as resources:
                shadow = glsl.shadow_program(ctx, resources)
                bindings = [glsl.depth_batch(ctx, shadow, batch, resources) for batch in draws[:2]]
                target.clear(depth=1)
                for i, matrix in enumerate(matrices):
                    glsl.draw_shadow_depth(
                        ctx, shadow, [(len(d.placements), d.vao) for d in bindings], matrix, (128 * i, 0, 128),
                    )
                opaque = depth.read()

            # Reuse the colour arrays after releasing the temporary bindings.
            target.clear(depth=1)
            program["shadowPass"].value = True
            for i, matrix in enumerate(matrices):
                glsl.draw_shadow_depth(
                    ctx,
                    program,
                    [(len(d.placements), d.vao) for d in draws[:2]],
                    matrix,
                    (128 * i, 0, 128),
                )
            expected = depth.read()
            expected = np.frombuffer(expected, "f4")
            opaque = np.frombuffer(opaque, "f4")
            self.assertTrue((expected < 1).any())
            np.testing.assert_array_equal(np.frombuffer(actual, "f4"), opaque)
            # The full shader writes gl_FragCoord.z explicitly. Hardware
            # depth can round once differently at the same covered sample.
            np.testing.assert_array_equal(opaque < 1, expected < 1)
            np.testing.assert_array_max_ulp(opaque, expected, maxulp=1)
            self.assertEqual(ctx.error, "GL_NO_ERROR")
            for obj in (*draws, target, depth, water, *defaults, program):
                obj.release()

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
            defaults = glsl.bind_surface_defaults(ctx, program)
            defaults[0].use(0)
            water = ctx.texture_array((1, 1, 2), 3)
            program["waterSky"].value = 10
            water.use(10)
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
                spotlights=(light, replace(light, longitude=1)), frame=source
            )
            ctx.enable(moderngl.DEPTH_TEST)
            data, atlas = glsl.render_spotlight_shadows(ctx, program, (blocker,), world)
            ctx.disable(moderngl.DEPTH_TEST)
            sample = ctx.program(
                vertex_shader=glsl.SCREEN,
                fragment_shader="#version 410 core\nconst float kPi = 3.14159265359;\n"
                + glsl.shader(glsl.HERE / "metalRoughBrdf.glsl")
                + glsl.shader(glsl.HERE / "spotlights.glsl")
                + """
out vec4 colour;
void main() {
  const vec3 up = vec3(0., 0., 1.);
  int pixel = int(gl_FragCoord.x);
  int light = pixel >= 2 ? 1 : 0;
  vec3 receiver = vec3(pixel >= 2 ? 8. : float(pixel), 0., 0.);
  float visibility = spotlightVisibility(light, receiver, up);
  vec3 scattered;
  vec3 direct = localSpotlightRadiance(
      receiver, up, up, up, vec3(1.), vec3(pixel == 3 ? 1. : 0.), .6, 1., 0., 1., scattered);
  colour = vec4(visibility, direct.r, scattered.r, scattered.g);
}
""",
            )
            sample["spotlightData"].value = glsl.SPOTLIGHT_TEXTURE_UNIT
            sample["spotlightDepth"].value = glsl.SPOTLIGHT_DEPTH_UNIT
            sample["spotlightCount"].value = 2
            sample["spotlightShadowColumns"].value = 2
            target = ctx.simple_framebuffer((4, 1), components=4, dtype="f4")
            target.use()
            quad = ctx.vertex_array(sample, [])
            quad.render(vertices=3)
            values = np.frombuffer(
                target.read(components=4, dtype="f4"), dtype="f4"
            ).reshape(4, 4)
            np.testing.assert_allclose(values[:, 0], (0, 1, 1, 1), atol=1e-6)
            self.assertEqual(values[0, 1], 0)
            self.assertGreater(values[1, 1], 0)
            softened = 16 + light.radius_m**2
            attenuation = 2 / (softened + 4 * sqrt(softened))
            fade = (1 - (4 / light.reach_m) ** 4) ** 2
            expected = light.reference_intensity[0] * attenuation * fade / pi
            self.assertAlmostEqual(values[2, 1], expected, delta=1e-8)
            np.testing.assert_array_equal(values[0, 2:], 0)
            self.assertAlmostEqual(values[2, 2], expected, delta=1e-8)
            self.assertGreater(values[3, 1], 0)
            np.testing.assert_array_equal(values[3, 2:], 0)
            for name in ("spotlightGrid", "spotlightCells"):
                sample[name].value = program[name].value
            self.assertGreater(sample["spotlightGrid"].value[3], 0)
            quad.render(vertices=3)
            indexed = np.frombuffer(target.read(components=4, dtype="f4"), "f4")
            np.testing.assert_allclose(indexed, values.ravel(), rtol=1e-6)
            self.assertEqual(ctx.error, "GL_NO_ERROR")
            for resource in (quad, target, sample, data, atlas, program, water, *defaults):
                resource.release()
            blocker.release()
