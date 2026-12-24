import unittest

import numpy as np
from outshine.rendering.image import gl_context


class DiffuseTransferTest(unittest.TestCase):
    def test_diffuse_filter_keeps_material_edges_and_rejects_other_planes(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        side = 48
        size = (side, side)
        y, x = np.indices(size)
        direct = np.zeros((*size, 4), dtype="f4")
        direct[..., 3] = np.where(x < 24, 3, 5)
        normals = np.full((*size, 3), [128, 0, 128], dtype="u1")
        normals[y >= 24] = (128, 128, 255)
        albedo = np.full((*size, 4), [255, 255, 255, 0], dtype="u1")
        albedo[:, 12, 1:] = 0
        signal = np.zeros((*size, 4), dtype="f4")
        signal[..., :3] = (0.25 + 0.5 * ((x + y) % 2))[..., None]
        signal[(x >= 24) | (y >= 24), :3] = 0
        with context as ctx:
            centre = (
                ctx.texture(size, 4, direct.tobytes(), dtype="f4"),
                ctx.texture(size, 3, normals.tobytes()),
                ctx.texture(size, 4, albedo.tobytes()),
            )
            transfer = ctx.texture(size, 4, signal.tobytes(), dtype="f4")
            scratch = ctx.texture(size, 4, dtype="f4")
            target = ctx.simple_framebuffer(size, components=4, dtype="f4")
            target.clear(alpha=1)
            glsl.resolve_diffuse(
                ctx, target, centre, transfer, scratch, (0, 1, 0), (1, 0, 0), (0, 0, 1)
            )
            pixels = np.frombuffer(target.read(components=4, dtype="f4"), "f4")
            image = pixels.reshape(*size, 4)
            np.testing.assert_allclose(image[6:18, 6:18, 0], 0.5, atol=1e-5)
            np.testing.assert_array_equal(image[:, 12, 1:3], 0)
            np.testing.assert_array_equal(image[(x >= 24) | (y >= 24), :3], 0)
            np.testing.assert_array_equal(image[..., 3], 1)

    def test_filter_excludes_sky_and_outside_taps_at_both_scales(self):
        from outshine.rendering import glsl
        from scipy.ndimage import convolve

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        size = (7, 5)
        y, x = np.indices(size[::-1])
        sky = (x + 3 * y) % 5 == 2
        light = np.zeros((*x.shape, 4), dtype="f4")
        light[..., 3] = np.where(sky, 0., 1.)
        normals = np.full((*x.shape, 3), (128, 0, 128), dtype="u1")
        albedo = np.full((*x.shape, 4), 255, dtype="u1")
        signal = np.zeros_like(light)
        signal[..., 0] = np.where(sky, 100., x + y * 2.)

        # Constant depth and normal reduce the filter to a masked B-spline.
        expected = signal[..., 0]
        for stride in (1, 2):
            taps = np.zeros(4 * stride + 1)
            taps[::stride] = [1, 4, 6, 4, 1]
            kernel = np.outer(taps, taps)
            weights = convolve((~sky).astype(float), kernel, mode="constant")
            total = convolve(np.where(sky, 0., expected), kernel, mode="constant")
            expected = np.where(sky, 0., total / weights)

        with context as ctx, glsl.FrameBuffers(ctx) as buffers:
            centre = (
                buffers.own(ctx.texture(size, 4, light, dtype="f4")),
                buffers.own(ctx.texture(size, 3, normals)),
                buffers.own(ctx.texture(size, 4, albedo)),
            )
            transfer = buffers.own(ctx.texture(size, 4, signal, dtype="f4"))
            scratch = buffers.own(ctx.texture(size, 4, dtype="f4"))
            target = buffers.own(ctx.simple_framebuffer(size, components=4, dtype="f4"))
            for hits in (None, buffers.diffuse_hits(*centre[:2])):
                target.clear()
                glsl.resolve_diffuse(
                    ctx, target, centre, transfer, scratch, (0, 1, 0), (1, 0, 0), (0, 0, 1),
                    buffers=buffers, hits=hits,
                )
                image = np.frombuffer(target.read(components=4, dtype="f4"), "f4").reshape(light.shape)
                np.testing.assert_allclose(image[..., 0], expected, atol=3e-6)

    def test_packed_filter_preserves_byte_normal_gradients_and_reuses_first_target(self):
        from unittest.mock import patch

        from outshine.rendering import glsl

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        size = (256, 16)
        y, x = np.indices(size[::-1])
        normals = np.stack((x, 255 - x, (x + 3 * y) % 256), axis=-1).astype("u1")
        signal = np.random.default_rng(42).random((*x.shape, 4), dtype="f4")
        with context as ctx, glsl.FrameBuffers(ctx) as buffers:
            centre = (
                buffers.own(ctx.texture(size, 4, np.ones_like(signal), dtype="f4")),
                buffers.own(ctx.texture(size, 3, normals)),
                buffers.own(ctx.texture(size, 4, np.full(signal.shape, 255, dtype="u1"))),
            )
            transfer = buffers.own(ctx.texture(size, 4, signal, dtype="f4"))
            scratch = buffers.bounce("first", size).color_attachments[0]
            target = buffers.own(ctx.simple_framebuffer(size, components=4, dtype="f4"))
            images = []
            for hits in (None, buffers.diffuse_hits(*centre[:2])):
                target.clear()
                with patch.object(ctx, "framebuffer", side_effect=AssertionError):
                    glsl.resolve_diffuse(
                        ctx, target, centre, transfer, scratch, (0, 1, 0), (1, 0, 0), (0, 0, 1),
                        buffers=buffers, hits=hits,
                    )
                images.append(np.frombuffer(target.read(components=4, dtype="f4"), "f4"))
            np.testing.assert_allclose(*images, atol=1.e-6)

    def test_rear_projection_keeps_the_eye_and_reverses_the_view(self):
        from types import SimpleNamespace

        from outshine.rendering import glsl

        eye = np.array([72.0, -99.0, 1.7])
        view = SimpleNamespace(eye=eye, look=np.array([0.0, 0.8, 0.6]), focal=720)
        matrix, right, up = glsl.projection(view)
        rear = glsl.reverse_projection(matrix, eye)
        for x, y in ((0, 0), (0.4, -0.8), (-0.7, 0.5)):
            point = eye + 8 * (-view.look - x * right + y * up)
            clip = rear @ np.r_[point, 1]
            np.testing.assert_allclose(clip[[0, 1, 3]], [8 * x, 8 * y, 8], atol=1e-10)


class DiffuseGatherTest(unittest.TestCase):
    interleave = False

    def test_rear_wall_returns_its_projected_solid_angle(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        size = (128, 128)
        with context as ctx:

            def wall(depth, normal, radiance):
                light = np.full((*size, 4), [*radiance, depth], dtype="f4")
                normals = np.full((*size, 3), [128, normal, 128], dtype="u1")
                albedo = np.full((*size, 4), [255, 255, 255, 0], dtype="u1")
                return (
                    ctx.texture(size, 4, light.tobytes(), dtype="f4"),
                    ctx.texture(size, 3, normals.tobytes()),
                    ctx.texture(size, 4, albedo.tobytes()),
                )

            receiver = wall(2, 0, (0, 0, 0))
            target = ctx.simple_framebuffer(size, components=4, dtype="f4")
            colour = np.array([1.0, 0.5, 0.25])
            for depth, normal in ((2, 255), (6, 255), (2, 0)):
                rear = wall(depth, normal, colour)
                target.clear()
                glsl.diffuse_transfer(
                    ctx, target, receiver, (0, 1, 0), (1, 0, 0), (0, 0, 1), rear=rear, interleave=self.interleave
                )
                data = target.read(components=3, dtype="f4", viewport=(60, 60, 8, 8))
                result = np.frombuffer(data, dtype="f4").reshape(-1, 3).mean(0)
                # Differential area facing a square of half-width depth.
                ratio = depth / (2 + depth)
                t = ratio / np.sqrt(1 + ratio**2)
                factor = 4 * t * np.arctan(t) / np.pi if normal else 0
                np.testing.assert_allclose(result, factor * colour, atol=0.005)
                # Integrate cos(theta)^2 / (pi r^2) over the rear wall for
                # a receiver near the frame edge, away from the optical axis.
                data = target.read(components=3, dtype="f4", viewport=(108, 60, 8, 8))
                result = np.frombuffer(data, dtype="f4").reshape(-1, 3).mean(0)
                axis = ((np.arange(128) + 0.5) / 64 - 1) * depth
                gap = 2 + depth
                r2 = gap**2 + (axis - 1.5)**2 + axis[:, None]**2
                factor = (2 * depth)**2 * np.mean((gap / r2)**2) / np.pi if normal else 0
                np.testing.assert_allclose(result, factor * colour, atol=0.006)
                for texture in rear:
                    texture.release()

    def test_wall_lights_floor_and_receives_only_the_return_bounce(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        width, height = size = (240, 180)
        slope = (np.arange(height) + 0.5 - height / 2) * 2 / width
        depth = np.where(slope < -0.5, -1.5 / slope, 3.0)
        floor = depth < 3.0
        radiance = np.array([0.4, 0.15, 0.05])
        outgoing = np.zeros((height, width, 4), dtype="f4")
        outgoing[..., 3] = depth[:, None]
        outgoing[~floor, :, :3] = radiance
        normals = np.empty((height, width, 3), dtype="u1")
        normals[floor] = (128, 128, 255)
        normals[~floor] = (128, 0, 128)
        surface = np.full((height, width, 4), [128, 128, 128, 0], dtype="u1")
        with context as ctx:
            fields = (
                ctx.texture(size, 4, outgoing.tobytes(), dtype="f4"),
                ctx.texture(size, 3, normals.tobytes()),
                ctx.texture(size, 4, surface.tobytes()),
            )
            target = ctx.framebuffer([ctx.texture(size, 4, dtype="f4")])
            target.clear(alpha=1.0)
            glsl.diffuse_transfer(
                ctx, target, fields, (0, 1, 0), (1, 0, 0), (0, 0, 0.75), interleave=self.interleave
            )
            result = np.frombuffer(target.read(components=4, dtype="f4"), dtype="f4")
            rgba = result.reshape(height, width, 4)
            np.testing.assert_array_equal(rgba[..., 3], 1)
            image = rgba[..., :3]

            # At fixed radiance, a courtyard ten times larger subtends the
            # same solid angle. Both bounces must survive the scale change.
            scaled = outgoing.copy()
            scaled[..., 3] *= 10
            fields[0].write(scaled.tobytes())
            target.clear()
            glsl.diffuse_transfer(
                ctx, target, fields, (0, 1, 0), (1, 0, 0), (0, 0, 0.75), interleave=self.interleave
            )
            larger = np.frombuffer(target.read(components=3, dtype="f4"), dtype="f4")
            np.testing.assert_allclose(
                larger.reshape(image.shape).mean(axis=1),
                image.mean(axis=1),
                atol=0.0001,
            )
            fields[0].write(outgoing.tobytes())

            # With a black floor, no light can return to the wall.
            albedo = surface.copy()
            albedo[floor] = 0
            fields[2].write(albedo.tobytes())
            target.clear()
            glsl.diffuse_transfer(
                ctx, target, fields, (0, 1, 0), (1, 0, 0), (0, 0, 0.75), interleave=self.interleave
            )
            absorbed = np.frombuffer(target.read(components=3, dtype="f4"), dtype="f4")
            np.testing.assert_array_equal(absorbed, 0)
            fields[2].write(surface.tobytes())

            # Background pixels have no hit depth. Their RGB cannot contribute.
            outgoing[~floor, :, 3] = 0
            fields[0].write(outgoing.tobytes())
            target.clear(0.25, 0.25, 0.25, 1)
            glsl.diffuse_transfer(
                ctx, target, fields, (0, 1, 0), (1, 0, 0), (0, 0, 0.75), interleave=self.interleave
            )
            unlit = np.frombuffer(target.read(components=3, dtype="f4"), dtype="f4")
            np.testing.assert_array_equal(unlit, 0.25)

        returned = image[~floor, :, 0]
        self.assertGreater(returned[:10].mean(), 0.0)
        self.assertLess(returned.max(), image[floor, :, 0].max() * 0.5)
        # Differential floor patch facing a perpendicular 6 by 3.75 m Lambertian wall.
        distance = 3.0 - depth[floor]
        diagonal = np.hypot(distance, 3.75)
        factor = (
            np.arctan(3 / distance) - distance / diagonal * np.arctan(3 / diagonal)
        ) / np.pi
        expected = factor[:, None] * (128 / 255) * radiance
        # Averages across a strip can hide a repeating sampling pattern.
        # Check each reconstructed pixel near the centre of the wall too.
        display = image[floor, 100:140, 0].reshape(-1, 2, 20, 2).mean(axis=(1, 3))
        reference = expected[:, 0].reshape(-1, 2).mean(axis=1)
        np.testing.assert_allclose(display, np.broadcast_to(reference[:, None], display.shape), rtol=.1)
        measured = image[floor, 110:130].mean(axis=1)
        np.testing.assert_allclose(
            measured.reshape(6, 5, 3).mean(axis=1),
            expected.reshape(6, 5, 3).mean(axis=1),
            rtol=0.1,
        )

    def test_shelf_blocks_local_sky_but_preserves_direct_light(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        # A 16 cm shelf projects from a wall 1 m away, 25 cm above the eye.
        side = 400
        size = (side, side)
        slope = (np.arange(side) + 0.5) / side - 0.5
        depth = 0.25 / np.maximum(slope, 0.001)
        shelf = (depth < 1) & (depth > 0.84)
        front = (depth <= 0.84) & (slope < 0.33 / 0.84)
        light = np.zeros((*size, 4), dtype="f4")
        light[..., 3] = np.where(shelf, depth, 1)[:, None]
        light[front, :, 3] = 0.84
        light[~shelf, :, :3] = 1
        normals = np.full((*size, 3), [128, 0, 128], dtype="u1")
        normals[shelf] = [128, 128, 0]
        # Hold radiance constant and change the sky fraction across the wall.
        surface = np.zeros((*size, 4), dtype="u1")
        surface[:, side // 2 :, 3] = 255
        with context as ctx:
            fields = (
                ctx.texture(size, 4, light.tobytes(), dtype="f4"),
                ctx.texture(size, 3, normals.tobytes()),
                ctx.texture(size, 4, surface.tobytes()),
            )
            target = ctx.framebuffer([ctx.texture(size, 4, dtype="f4")])
            target.clear(1, 1, 1, 1)
            glsl.diffuse_transfer(
                ctx, target, fields, (0, 1, 0), (0.5, 0, 0), (0, 0, 0.5), interleave=self.interleave
            )
            result = np.frombuffer(target.read(components=1, dtype="f4"), dtype="f4")
        wall = result.reshape(size)[:300]
        np.testing.assert_array_equal(wall[:, :200], 1)
        np.testing.assert_allclose(wall[:40, 200:], 1, atol=0.01)
        # Projected solid angle for a long slab under a uniform upper sky.
        drop = 0.25 - slope[240:300]
        expected = drop / np.hypot(drop, 0.16)
        measured = wall[240:, 200:240].reshape(3, -1).mean(axis=1)
        np.testing.assert_allclose(
            measured, expected.reshape(3, -1).mean(axis=1), atol=0.08
        )

    def test_cropping_out_the_lit_floor_preserves_its_contribution_to_a_wall(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        def surfaces(side, tangent):
            y, x = (np.indices((side, side)) + 0.5 - side / 2) * (2 * tangent / side)
            depth = -1 / y
            floor = (depth > 0) & (depth < 3)
            light = np.zeros((side, side, 4), dtype="f4")
            light[..., 3] = np.where(floor, depth, 3)
            # Red originates on the floor. Green must travel wall -> floor -> wall.
            light[floor & (depth >= 1) & (np.abs(x * depth) < 1.5), 0] = 1
            light[~floor, 1:3] = 1
            # The floor absorbs blue, so that channel must never return.
            albedo = np.full((side, side, 4), [255, 255, 255, 0], dtype="u1")
            albedo[floor, 2] = 0
            normals = np.where(floor[..., None], [128, 128, 255], [128, 0, 128]).astype(
                "u1"
            )
            return (
                ctx.texture((side, side), 4, light.tobytes(), dtype="f4"),
                ctx.texture((side, side), 3, normals.tobytes()),
                ctx.texture((side, side), 4, albedo.tobytes()),
            )

        with context as ctx:
            size = (240, 240)
            target = ctx.framebuffer([ctx.texture(size, 4, dtype="f4")])
            surround = surfaces(60, 1.5)
            # View factor to a 3 x 2 m floor patch one metre below the wall centre.
            expected = (
                np.arctan(1.5) - np.arctan(1.5 / np.sqrt(5)) / np.sqrt(5)
            ) / np.pi
            returned = []
            for tangent in (0.2, 0.5, 1.5):
                fields = surfaces(240, tangent)
                if tangent < 1.5:
                    fields += surround
                target.clear()
                glsl.diffuse_transfer(
                    ctx,
                    target,
                    fields,
                    (0, 1, 0),
                    (tangent, 0, 0),
                    (0, 0, tangent),
                    1.5 / tangent,
                    interleave=self.interleave,
                )
                data = target.read(
                    components=3, dtype="f4", viewport=(115, 115, 10, 10)
                )
                direct, indirect, absorbed = (
                    np.frombuffer(data, dtype="f4").reshape(-1, 3).mean(0)
                )
                self.assertEqual(absorbed, 0)
                self.assertAlmostEqual(direct, expected, delta=0.02)
                returned.append(indirect)
            self.assertGreater(returned[-1], 0)
            np.testing.assert_allclose(returned[:-1], returned[-1], rtol=0.1)


class InterleavedDiffuseGatherTest(DiffuseGatherTest):
    interleave = True

    def test_packed_hits_match_direct_gathers_across_views(self):
        from unittest.mock import patch

        from outshine.rendering import glsl

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        with context as ctx, glsl.FrameBuffers(ctx) as buffers:
            size = (131, 97)
            rng = np.random.default_rng(3999)
            target = buffers.own(ctx.simple_framebuffer(size, components=4, dtype="f4"))
            light = buffers.own(ctx.texture(size, 4, dtype="f4"))
            normals = buffers.own(ctx.texture(size, 3))
            albedo = buffers.own(ctx.texture(size, 4))
            fields = light, normals, albedo

            def render(supplement=None):
                target.clear()
                glsl.diffuse_transfer(
                    ctx, target, fields, (0, 1, 0), (.8, 0, 0), (0, 0, .6),
                    buffers=buffers, interleave=True, room_light=supplement,
                )
                return np.frombuffer(target.read(components=4, dtype="f4"), "f4")

            def masks():
                texture = buffers.targets["record"].color_attachments[1]
                return np.frombuffer(texture.read(), "u4").reshape(size[1], size[0], 2)

            for view in range(2):
                outgoing = rng.uniform(.2, 10., (size[1], size[0], 4)).astype("f4")
                outgoing[view::3, :, 3] = 0.
                directions = rng.integers(0, 256, (size[1], size[0], 3), dtype="u1")
                light.write(outgoing)
                normals.write(directions)
                albedo.write(rng.integers(80, 256, outgoing.shape, dtype="u1"))
                with patch.object(buffers, "diffuse_hits", return_value=None):
                    expected = render()
                # Room drawing requires camera coordinates. Switching to an
                # empty supplement gives the same samples in raster order.
                raster = render(lambda: None)
                ordered = masks()
                # Simulate stale light and ray masks at every pixel before a turn.
                buffers.targets["record"].color_attachments[1].write(np.full_like(ordered, 0xffffffff))
                transfer = buffers.targets["transfer"].color_attachments[0]
                transfer.write(np.ones_like(outgoing))
                grouped = render()
                np.testing.assert_allclose(grouped, expected, atol=1.e-6, rtol=1.e-5)
                np.testing.assert_array_equal(grouped, raster)
                y, x = np.indices(outgoing.shape[:2])
                slots = masks()[
                    y // 2 + (y % 2) * ((size[1] + 1) // 2),
                    x // 2 + (x % 2) * ((size[0] + 1) // 2),
                ]
                active = outgoing[..., 3] > 0
                np.testing.assert_array_equal(slots[active], ordered[active])
                np.testing.assert_array_equal(slots[~active], 0)
                np.testing.assert_array_equal(ordered[~active], 0)
                light_after = np.frombuffer(transfer.read(), "f4").reshape(outgoing.shape)
                np.testing.assert_array_equal(light_after[~active], 0)
                packed = buffers.targets["hits"].color_attachments[0]
                hits = np.frombuffer(packed.read(), "u4").reshape(size[1], size[0], 2)
                np.testing.assert_array_equal(hits[..., 0].view("f4"), outgoing[..., 3])
                for i in range(3):
                    np.testing.assert_array_equal((hits[..., 1] >> (8 * i)) & 255, directions[..., i])
            # Only the first bounce binds the rear textures. Some GL drivers
            # retain the samplers even behind a constant-false branch.
            second = [
                program for (name, flags), (program, _) in buffers.programs.items()
                if name == "diffuse_transfer.frag" and dict(flags)["SECOND_BOUNCE"] == "1"
            ]
            self.assertTrue(second)
            for program in second:
                self.assertNotIn("rearLight", program)
                self.assertNotIn("rearNormals", program)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_replay_matches_all_radial_steps_and_replaces_previous_view(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, glsl.FrameBuffers(ctx) as buffers:
            rng = np.random.default_rng(3999)
            size = (128, 96)
            target = ctx.simple_framebuffer(size, components=4, dtype="f4")

            def surfaces(width, height):
                light = rng.uniform(.2, 1., (height, width, 4)).astype("f4")
                normals = rng.integers(0, 256, (height, width, 3), dtype="u1")
                albedo = rng.integers(80, 256, (height, width, 4), dtype="u1")
                return (
                    ctx.texture((width, height), 4, light, dtype="f4"),
                    ctx.texture((width, height), 3, normals),
                    ctx.texture((width, height), 4, albedo),
                )

            wide, rear = surfaces(48, 36), surfaces(48, 36)
            for scale in (4., 1., 4.):
                fields = surfaces(*size) + (wide if scale > 1 else ())

                def full_search(scale=scale):
                    # Room lighting can add radiance here, but must leave
                    # the recorded intervals and receiver depths intact.
                    self.assertEqual(len(ctx.fbo.color_attachments), 1)
                    steps = buffers.targets["record"].color_attachments[1]
                    masks = np.frombuffer(steps.read(), "u4").reshape(-1, 2)
                    self.assertEqual(len(masks), size[0] * size[1])
                    all_steps = np.empty_like(masks)
                    # Each channel carries three nine-bit groups. The
                    # upper six steps of each slice require a wide view.
                    for channel in range(2):
                        width = 9 if channel == 0 or scale > 1 else 3
                        all_steps[:, channel] = sum(((1 << width) - 1) << shift for shift in (0, 9, 18))
                    self.assertFalse((masks & ~all_steps).any())
                    for shift in (0, 9, 18):
                        self.assertTrue(((masks[:, 0] >> shift) & 511).any())
                        self.assertEqual(bool(((masks[:, 1] >> shift) & 504).any()), scale > 1)
                    steps.write(all_steps)

                def render(supplement, fields=fields, scale=scale, *, interleave=True, resources=buffers):
                    target.clear()
                    glsl.diffuse_transfer(
                        ctx, target, fields, (0, 1, 0), (.8, 0, 0), (0, 0, .6), scale,
                        rear=rear, buffers=resources, interleave=interleave, room_light=supplement,
                    )
                    return np.frombuffer(target.read(components=4, dtype="f4"), "f4")

                reference = render(full_search)
                # Switching to full angular sampling on the same targets
                # must select both matching programs and ignore prior masks.
                full = render(None, interleave=False)
                np.testing.assert_array_equal(full, render(None, interleave=False, resources=None))
                replay = render(None)
                self.assertTrue(reference.any())
                np.testing.assert_allclose(replay, reference, rtol=1.e-5, atol=1.e-6)
            self.assertEqual(ctx.error, "GL_NO_ERROR")
