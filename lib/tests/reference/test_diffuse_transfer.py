import unittest

import numpy as np
from outshine.rendering.image import gl_context


class DiffuseTransferTest(unittest.TestCase):
    def test_wall_bounces_its_colour_onto_the_floor_without_lighting_itself(self):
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
        with context as ctx:
            fields = (
                ctx.texture(size, 4, outgoing.tobytes(), dtype="f4"),
                ctx.texture(size, 3, normals.tobytes()),
                ctx.texture(size, 3, np.full_like(normals, 128).tobytes()),
            )
            target = ctx.framebuffer([ctx.texture(size, 4, dtype="f4")])
            target.clear(alpha=1.0)
            glsl.diffuse_transfer(
                ctx, target, fields, (0, 1, 0), (1, 0, 0), (0, 0, 0.75)
            )
            result = np.frombuffer(target.read(components=4, dtype="f4"), dtype="f4")
            rgba = result.reshape(height, width, 4)
            np.testing.assert_array_equal(rgba[..., 3], 1)
            image = rgba[..., :3]

            # Background pixels have no hit depth. Their RGB cannot contribute.
            outgoing[~floor, :, 3] = 0
            fields[0].write(outgoing.tobytes())
            target.clear(0.25, 0.25, 0.25, 1)
            glsl.diffuse_transfer(
                ctx, target, fields, (0, 1, 0), (1, 0, 0), (0, 0, 0.75)
            )
            unlit = np.frombuffer(target.read(components=3, dtype="f4"), dtype="f4")
            np.testing.assert_array_equal(unlit, 0.25)

        np.testing.assert_array_equal(image[~floor], 0)
        # Differential floor patch facing a perpendicular 6 by 3.75 m Lambertian wall.
        distance = 3.0 - depth[floor]
        diagonal = np.hypot(distance, 3.75)
        factor = (
            np.arctan(3 / distance) - distance / diagonal * np.arctan(3 / diagonal)
        ) / np.pi
        expected = factor[:, None] * (128 / 255) * radiance
        measured = image[floor, 110:130].mean(axis=1)
        np.testing.assert_allclose(
            measured.reshape(6, 5, 3).mean(axis=1),
            expected.reshape(6, 5, 3).mean(axis=1),
            rtol=0.1,
        )
