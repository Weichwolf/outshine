"""Station turns sample continuous incident radiance before display mapping."""

import unittest
from contextlib import ExitStack
from types import SimpleNamespace

import numpy as np
from outshine.rendering.image import gl_context
from outshine.rendering.panorama import (
    PANEL_LOOKS,
    StationPanorama,
    panorama_available,
    ray_basis,
)
from outshine.world.view import direction


class PanoramaTest(unittest.TestCase):
    def test_fine_zoom_particles_and_submerged_views_keep_geometry(self):
        target = SimpleNamespace(size=(1920, 1080), height=1080)
        ctx = SimpleNamespace(info={"GL_MAX_TEXTURE_SIZE": 8192})
        world = SimpleNamespace(focal=710, weather_state=None, submerged=None)
        self.assertTrue(panorama_available(ctx, target, world))
        world.focal = 1200
        self.assertFalse(panorama_available(ctx, target, world))
        world.focal = 710
        world.weather_state = SimpleNamespace(snowfall_cm_h=2)
        self.assertFalse(panorama_available(ctx, target, world))
        world.weather_state = None
        world.submerged = object()
        self.assertFalse(panorama_available(ctx, target, world))
        world.submerged = None
        ctx.info["GL_MAX_TEXTURE_SIZE"] = 4096
        self.assertFalse(panorama_available(ctx, target, world))

    def test_radiance_crosses_seams_and_poles_with_the_original_camera_restored(self):
        try:
            ctx = gl_context()
        except Exception as error:  # noqa: BLE001 - drivers report different context errors
            self.skipTest(f"GLSL unavailable: {error}")
        self.addCleanup(ctx.release)
        width, height = size = (192, 108)
        colour = ctx.texture(size, 4, dtype="f4")
        self.addCleanup(colour.release)
        depth = ctx.depth_texture(size)
        depth.compare_func = ""
        self.addCleanup(depth.release)
        target = ctx.framebuffer([colour], depth)
        self.addCleanup(target.release)
        initial = direction(35, -8)
        world = SimpleNamespace(focal=700, look=initial)
        xy = (np.moveaxis(np.indices((height, width)), 0, -1)[:, :, ::-1] + .5) * 2 / size - 1
        pixels = np.dstack((xy, np.ones((height, width))))

        def gradient(look):
            rays = pixels @ ray_basis(look, world.focal)
            return 2 + rays / np.linalg.norm(rays, axis=-1, keepdims=True)

        def draw(look):
            world.look = look
            target.use()
            target.clear(depth=np.log2(5.) / np.log2(240001.))
            colour.write(np.dstack((gradient(look), np.ones((height, width)))).astype("f4"))

        with ExitStack() as resources:
            panorama = StationPanorama(ctx, target, resources)
            panorama.capture(world, draw)
            self.assertIs(world.look, initial)
            self.assertEqual(world.focal, 700)
            for look in (initial, direction(45, 0), direction(135, -24), direction(9, 90), direction(60, -90)):
                panorama.project(look, world.focal)
                actual = np.frombuffer(colour.read(), dtype="f4").reshape(height, width, 4)
                np.testing.assert_allclose(actual[:, :, :3], gradient(look), atol=.004, rtol=0.)
            samples = np.frombuffer(panorama.atlas.read(), dtype="f2").reshape(
                panorama.atlas.height, panorama.atlas.width, 4,
            )
            centre = samples[height // 2::height, width // 2::width, 3].ravel()
            np.testing.assert_allclose(centre[:len(PANEL_LOOKS)], .25, rtol=.001)
            self.assertEqual(ctx.error, "GL_NO_ERROR")
