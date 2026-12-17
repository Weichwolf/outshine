import tempfile
import unittest
from pathlib import Path

import numpy as np
from outshine.rendering.display import daylight_rgb, daylight_weight
from PIL import Image


class DisplayTest(unittest.TestCase):
    def test_daylight_response_preserves_black_hue_and_luminance_order(self):
        ramp = np.r_[0., np.geomspace(1e-6, 100, 1024)]
        rgb = ramp[:, None] * np.array([0.5, 1., 0.2])
        self.assertEqual(daylight_weight(-0.5), 0.)
        self.assertEqual(daylight_weight(0.), 0.)
        self.assertAlmostEqual(daylight_weight(0.104), 0.5)
        self.assertEqual(daylight_weight(0.5), 1.)
        np.testing.assert_array_equal(daylight_rgb(rgb, 7., 0.), rgb)
        result = daylight_rgb(rgb, 0., 1.)
        np.testing.assert_array_equal(result[0], 0.)
        self.assertTrue((np.diff(result, axis=0) > 0).all())
        np.testing.assert_allclose(result[:, 0], result[:, 1] * 0.5)
        np.testing.assert_allclose(result[:, 2], result[:, 1] * 0.2)
        self.assertLess(result[-1, 1] / rgb[-1, 1], 1.003)
        # EEVEE can apply positive exposure before shading.
        np.testing.assert_allclose(daylight_rgb(rgb * 4, 0., 1.), 4 * daylight_rgb(rgb, 2., 1.))

    def test_glsl_png_matches_the_pinned_agx_view(self):
        from outshine.rendering import glsl
        from outshine.rendering.image import gl_context

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"OpenGL reference unavailable: {error}")
        colours = np.array(
            [
                [
                    (0, 0, 0),
                    (0.00025, 0.00025, 0.00025),
                    (0.18, 0.18, 0.18),
                    (0.72, 0.52, 0.21),
                ],
                [(0.038, 0.19, 0.03), (0.015, 0.17, 0.22), (2.4, 0.4, 0.1), (14, 8, 2)],
            ],
            dtype="f4",
        )
        expected = np.array(
            [
                [(0, 0, 0), (0, 0, 0), (161, 161, 161), (222, 206, 179)],
                [(80, 160, 58), (57, 158, 174), (255, 201, 182), (255, 255, 252)],
            ],
        )
        # A supersample pair straddles each expected HDR colour. Averaging after
        # the display transform would give a different result on bright samples.
        supersampled = colours[::-1].repeat(2, axis=0).repeat(2, axis=1)
        supersampled[:, ::2] *= 0.25
        supersampled[:, 1::2] *= 1.75
        with context as ctx, tempfile.TemporaryDirectory() as folder:
            texture = ctx.texture((8, 4), 3, supersampled.tobytes(), dtype="f4")
            target = ctx.framebuffer(color_attachments=[texture])
            png = Path(folder) / "agx.png"
            glsl.save_view(ctx, target, png, linear=False, exposure_ev=0.0)
            with Image.open(png) as picture:
                self.assertEqual(picture.info.get("srgb"), 0)
                np.testing.assert_allclose(
                    np.asarray(picture, dtype=int), expected, atol=2, rtol=0
                )
            # Compare the GPU curve after reconstruction with the same response
            # applied to unsupersampled scene-linear RGB before the pinned view.
            glsl.save_view(ctx, target, png, linear=False, exposure_ev=1., daylight=0.75)
            with Image.open(png) as picture:
                actual = np.array(picture, dtype=int)
            reference = daylight_rgb(colours, 1., 0.75)
            texture.write(reference[::-1].repeat(2, axis=0).repeat(2, axis=1).tobytes())
            glsl.save_view(ctx, target, png, linear=False, exposure_ev=1.)
            with Image.open(png) as picture:
                np.testing.assert_allclose(actual, np.asarray(picture, dtype=int), atol=1, rtol=0)
            target.release()
            texture.release()
