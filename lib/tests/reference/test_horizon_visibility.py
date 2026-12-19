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
                height = max(2., abs(y) * .4)
                points = [(x + u * width, y, v * height) for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
                batch = glsl.upload(ctx, program, name, points, [(0, 1, 2, 3)], [(0, 0, 0, 0, 1)])
                stack.callback(batch.release)
                return batch

            def demand(*batches, wide=None, reverse=None, mirrors=()):
                result = glsl.cover_demand(
                    ctx, program, target, batches, camera, wide, reverse, mirrors, None, view.eye,
                )
                self.assertEqual(program["regionalLimits"].value, (0., 0.))
                self.assertEqual(ctx.error, "GL_NO_ERROR")
                self.assertIs(ctx.fbo, target)
                self.assertFalse(program["reflectionCapture"].value)
                self.assertEqual(program["glazingPass"].value, 0)
                return result

            def visible(*args, **kwargs):
                return demand(*args, **kwargs)[0]

            near = panel("ground", 2.)
            far = panel("ground", 2000., width=1500.)
            self.assertIsNotNone(demand(near, far)[1])
            self.assertIsNone(demand(far)[1])
            self.assertIsNone(demand(near, panel("grass", -2000., width=1500.), reverse=rear)[1])
            # Every point is inside the receiver square. A coarse projection
            # still needs distant texels for the mip filter.
            local = panel("ground", 900., width=1000.)
            self.assertIsNotNone(demand(local)[1])
            coarse = camera.copy()
            coarse[0] /= 25
            self.assertIsNone(demand(local, wide=coarse)[1])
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
