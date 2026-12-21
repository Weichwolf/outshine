import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from outshine.rendering.image import gl_context, resident_scene


class ResidentFramesTest(unittest.TestCase):
    def test_turn_prepares_one_world_and_releases_compute_context(self):
        from outshine.geometry.segment_crossings import segment_grid

        ctx = SimpleNamespace(version_code=430, finish=Mock())
        view = object()
        draw = Mock()
        with (
            patch("outshine.rendering.image.gl_context", return_value=nullcontext(ctx)) as create,
            patch("outshine.world.scene.prepare_view", return_value=view) as prepare,
            patch("outshine.rendering.glsl.export_sky") as sky,
            patch("outshine.rendering.glsl.prepared_frames", return_value=nullcontext(draw)) as frames,
        ):
            with resident_scene({}, {"weather": "overcast"}) as render:
                self.assertIsNotNone(segment_grid.get())
                for look in ((0, 1, 0), (0, -1, 0), (0, 1, 0)):
                    render(look)
            create.assert_called_once_with()
            prepare.assert_called_once()
            sky.assert_called_once()
            frames.assert_called_once()
            self.assertIs(frames.call_args.args[1], view)
            self.assertEqual(draw.call_count, 3)
            ctx.finish.assert_called_once_with()
        self.assertIsNone(segment_grid.get())

    def test_reused_targets_clear_old_light_and_restore_display_bindings(self):
        try:
            from outshine.rendering.glsl import FrameBuffers, display_pass

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, FrameBuffers(ctx) as buffers:
            def paint(matrix, eye):
                ctx.clear(1, 1, 1, 1)

            size = (32, 16)
            light = buffers.surroundings("wide", size, None, paint)[0]
            self.assertTrue(np.frombuffer(light.read(), "f4").any())
            other = buffers.surroundings("rear", size, None, paint)[0]
            self.assertIsNot(light, other)
            cleared = buffers.surroundings("wide", size, None, lambda *_: None)[0]
            self.assertIs(cleared, light)
            self.assertFalse(np.frombuffer(cleared.read(), "f4").any())
            self.assertTrue(np.frombuffer(other.read(), "f4").any())

            target = buffers.bounce("first", size)
            with display_pass(ctx, target, 0, 1) as resolve:
                target.clear(1, 1, 1, 1)
                display = resolve()
                self.assertEqual(display.size, (16, 8))
                original = display.read()
                target.clear()
                other.use(0)
                self.assertNotEqual(resolve().read(), original)
                target.clear(1, 1, 1, 1)
                light.use(1)
                self.assertIs(resolve(), display)
                self.assertEqual(display.read(), original)
