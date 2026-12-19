"""Exercise horizon demand with the production vertex and logarithmic depth paths."""

import unittest
from contextlib import ExitStack
from types import SimpleNamespace

import numpy as np
from outshine.rendering.image import gl_context
from outshine.rendering.water_reflection import ReflectionPlane


class HorizonVisibilityTest(unittest.TestCase):
    def test_occluders_ties_and_indirect_views(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, ExitStack() as stack:
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader=glsl.shader(glsl.HERE / "reference.frag"),
            )
            stack.callback(program.release)
            for texture in glsl.bind_surface_defaults(ctx, program):
                stack.callback(texture.release)
            sky = ctx.texture_array((1, 1, 1), 4)
            stack.callback(sky.release)
            sky.use(10)
            program["waterSky"].value = 10
            target = ctx.simple_framebuffer((96, 64))
            stack.callback(target.release)
            target.use()
            view = SimpleNamespace(eye=np.zeros(3), look=np.array([0., 1., 0.]), focal=720.)
            camera, _, _ = glsl.projection(view)
            rear = glsl.reverse_projection(camera, view.eye)
            mirror = ReflectionPlane(0., np.array([0., -1., 0.]), 0.)

            def panel(name, y, *, x=0., width=2.):
                points = [(x + u * width, y, v) for u, v in ((-1, -2), (1, -2), (1, 2), (-1, 2))]
                batch = glsl.upload(ctx, program, name, points, [(0, 1, 2, 3)], [(0, 0, 0, 0, 1)])
                stack.callback(batch.release)
                return batch

            def visible(*batches, wide=None, reverse=None, mirrors=()):
                result = glsl.horizon_visible(ctx, program, target, batches, camera, wide, reverse, mirrors, None)
                self.assertEqual(ctx.error, "GL_NO_ERROR")
                self.assertIs(ctx.fbo, target)
                self.assertFalse(program["reflectionCapture"].value)
                self.assertEqual(program["glazingPass"].value, 0)
                return result

            distant = panel("distant terrain", 5.)
            self.assertTrue(visible(distant))
            self.assertFalse(visible(distant, panel("ground", 2.)))
            self.assertTrue(visible(panel("ground", 5.), distant))
            self.assertTrue(visible(distant, panel(glsl.WINDOW_GLAZING, 2.)))
            side = panel("distant terrain", 5., x=6., width=0.5)
            wide = camera.copy()
            wide[:2] /= 2
            self.assertFalse(visible(side))
            self.assertTrue(visible(side, wide=wide))
            behind = panel("distant terrain", -5.)
            self.assertFalse(visible(behind))
            self.assertTrue(visible(behind, reverse=rear))
            self.assertTrue(visible(behind, panel("regional water", -2.), mirrors=(mirror,)))
            self.assertFalse(visible(behind, panel("ground", -2.), mirrors=(mirror,)))
