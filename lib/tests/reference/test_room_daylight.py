import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import numpy as np
from outshine.rendering.image import gl_context
from outshine.rendering.room_daylight import room_floors


class RoomDaylightTest(unittest.TestCase):
    def test_daylight_draw_is_deferred_only_for_a_visible_room(self):
        from outshine.rendering import glsl

        ctx = MagicMock()
        world = SimpleNamespace(
            solar_disk=SimpleNamespace(beam_direction=(0, 0, 1)), local={}, eye=np.zeros(3), look=(0, 1, 0),
        )
        shadow = {
            "nearShadowMatrix": Mock(value=np.eye(4)),
            "nearShadowTile": Mock(value=(0, 0, 32)),
            "nearShadowWidth": Mock(value=8.),
        }
        bias = Mock()
        ctx.program.return_value.__getitem__.side_effect = lambda name: bias if name == "bias" else Mock()

        def prepare():
            return glsl.prepare_room_daylight(
                ctx, [Mock(size=(32, 32))], world, np.eye(4), (1, 0, 0), (0, 0, 1), np.ones(3), shadow,
            )

        self.assertIsNone(prepare())
        floor = np.array([[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]], float)
        faces = [[0, 1, 2], [0, 2, 3]]
        world.local["interior floor"] = floor, faces
        world.local["interior plaster"] = np.vstack((floor, floor + [0, 0, 2])), faces
        draw = prepare()
        ctx.program.assert_not_called()
        draw()
        self.assertAlmostEqual(bias.value, .25 / glsl.LOCAL_SHADOW_SPAN[1])
        ctx.vertex_array.return_value.render.assert_called_once_with(vertices=3)
        self.assertIsNone(ctx.scissor)

    def test_room_requires_an_intact_floor_and_matching_lid(self):
        floor = np.array([[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]], float)
        faces = [[0, 1, 2], [0, 2, 3]]
        plaster = np.vstack((floor, floor + [0, 0, 2], floor + [0, 0, 3]))
        meshes = {
            "interior floor": (floor, faces),
            "interior plaster": (plaster, faces),
        }

        def rooms():
            return list(room_floors(meshes, np.zeros(3), np.eye(4), np.eye(4)))

        (room,) = rooms()
        self.assertEqual(room[3], 2)
        meshes["interior floor"] = floor, [[3, 2, 0], [2, 1, 0]]
        self.assertEqual(len(rooms()), 1)
        meshes["interior floor"] = floor, faces[:1]
        self.assertEqual(rooms(), [])
        meshes["interior floor"] = floor, faces
        meshes["interior plaster"] = plaster[:7], faces
        self.assertEqual(rooms(), [])

    def test_only_hidden_sunlit_patches_return_light_to_the_room(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx:
            program = ctx.program(
                vertex_shader=glsl.SCREEN,
                fragment_shader=glsl.shader(glsl.HERE / "room_daylight.frag"),
            )
            quad = ctx.vertex_array(program, [])
            size = (32, 32)
            target = ctx.simple_framebuffer(size, components=4, dtype="f4")
            target.use()
            for key, values in (
                ("corner", (-1, -1, -1)),
                ("axisU", (2, 0, 0)),
                ("axisV", (0, 2, 0)),
                ("floorRadiance", (1, 0.5, 0.25)),
                ("forward", (0, 0, 0)),
                ("tile", (0, 0, 32)),
            ):
                program[key].value = values
            program["height"].value = 2
            light = np.diag([1, 1, 0.5, 1]).astype("f4")
            program["lightProjection"].write(light.tobytes())
            camera = np.eye(4, dtype="f4")
            camera[3, 3] = 2
            program["camera"].write(camera.tobytes())

            def draw(depth, lit):
                target.clear()
                textures = []
                for unit, (key, values) in enumerate(
                    (
                        ("sceneDepth", [0, 0, 0, depth]),
                        ("normals", [0.5, 0.5, 0]),
                        ("albedo", [1, 1, 1]),
                        ("shadowDepth", [lit]),
                    )
                ):
                    data = np.tile(np.array(values, "f4"), (*size, 1))
                    texture = ctx.texture(size, len(values), data.tobytes(), dtype="f4")
                    texture.use(unit)
                    program[key].value = unit
                    textures.append(texture)
                quad.render(vertices=3)
                rgb = np.frombuffer(
                    target.read(components=3, dtype="f4"), "f4"
                ).reshape(-1, 3)
                for texture in textures:
                    texture.release()
                return rgb.mean(0)

            ratio = 1 / np.sqrt(2)
            factor = 4 * ratio * np.arctan(ratio) / np.pi
            np.testing.assert_allclose(
                draw(1, 1), factor * np.array([1, 0.5, 0.25]), atol=0.01
            )
            np.testing.assert_array_equal(draw(1, 0), 0)
            np.testing.assert_array_equal(draw(2, 1), 0)
