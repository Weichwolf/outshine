import unittest
from types import SimpleNamespace

import numpy as np
from outshine.materials.glazing import GLASS_IOR, PANE_TRANSMISSION, WINDOW_GLAZING
from outshine.rendering.image import gl_context


class GlslGlazingTest(unittest.TestCase):
    def setUp(self):
        try:
            from outshine.rendering import glsl

            self.context = gl_context()
            self.glsl = glsl
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

    def test_oblique_pane_keeps_one_normal_far_from_the_local_origin(self):
        glsl = self.glsl
        with self.context as ctx:
            fragment = glsl.shader(glsl.HERE / "reference.frag").replace(
                "  vec3 geometricNormal=n;",
                "  colour=vec4(n,1.); return; vec3 geometricNormal=n;",
            )
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader=fragment,
            )
            eye = np.array([-100.0, 170.0, 0.0])
            normal = np.array([np.cos(0.4), np.sin(0.4), 0.0])
            tangent = np.array([-normal[1], normal[0], 0.0])
            points = [
                eye - normal + u * tangent + [0, 0, v]
                for u, v in ((-3, -1), (3, -1), (3, 1), (-3, 1))
            ]
            view = SimpleNamespace(
                eye=eye, look=np.array([-1.0, 0.0, 0.0]), focal=720.0
            )
            batch = glsl.upload(
                ctx,
                program,
                WINDOW_GLAZING,
                points,
                [(0, 1, 2), (0, 2, 3)],
                [(0, 0, 0, 0, 1)],
            )
            target = ctx.simple_framebuffer((1280, 32), components=4, dtype="f4")
            fallback = ctx.texture((1, 1), 4, bytes(4))
            try:
                fallback.use(0)
                target.use()
                target.clear()
                program["eye"].value = tuple(eye)
                program["viewProjection"].write(
                    glsl.projection(view)[0].T.astype("f4").tobytes()
                )
                batch.vao.render()
                normals = np.frombuffer(
                    target.read(components=3, dtype="f4"), "f4"
                ).reshape(-1, 3)
                self.assertGreaterEqual((normals @ normal).min(), 0.99999)
            finally:
                fallback.release()
                target.release()
                batch.release()
                program.release()

    def test_room_transmission_respects_nearest_pane_and_opaque_depth(self):
        glsl = self.glsl
        with self.context as ctx:
            fragment = glsl.shader(glsl.HERE / "reference.frag")
            fragment = (
                fragment.replace(
                    "vec3 filteredSky(vec3 direction, float roughness) {",
                    "uniform vec3 reflectedTest;\n"
                    "vec3 filteredSky(vec3 direction, float roughness) {\n"
                    "  return reflectedTest * (1. + abs(roughness - .055));",
                )
                .replace(
                    "vec3 viewAerial(vec3 light, vec3 ray, float distanceKm) {",
                    "vec3 viewAerial(vec3 light, vec3 ray, float distanceKm) { return light;",
                )
                .replace(
                    "  float unresolvedWater = 0.;",
                    "  gl_FragDepth = log2(1. + 1. / gl_FragCoord.w) / log2(240001.);\n"
                    "  colour = vec4(.18, .30, .55, 1.); return;\n"
                    "  float unresolvedWater = 0.;",
                )
            )
            program = ctx.program(
                vertex_shader="""#version 410 core
in vec3 position;
out vec3 point, smoothNormal, eyeOffset;
uniform vec3 eye;
out float blendWeight, secondaryBlendWeight, canopySize, plantScale;
out vec2 rotation;
void main() {
    gl_Position = vec4(position.xy * position.z, 0., position.z);
    point = vec3(position.xy * .001, position.z);
    eyeOffset = point - eye;
    smoothNormal = vec3(0.);
    blendWeight = secondaryBlendWeight = canopySize = plantScale = 0.;
    rotation = vec2(1., 0.);
}""",
                fragment_shader=fragment,
            )
            target = ctx.simple_framebuffer((8, 8), components=4, dtype="f4")
            fallback = ctx.texture((1, 1), 4, bytes(4))
            fallback.use(0)
            resources = [target, program, fallback]

            def panel(depth, east, material):
                left = (-1.0, -1.0, depth), (-1.0, 1.0, depth)
                right = (east, -1.0, depth), (east, 1.0, depth)
                vertices = np.asarray(
                    [left[0], right[0], left[1], left[1], right[0], right[1]],
                    dtype="f4",
                )
                points = ctx.buffer(vertices.tobytes())
                vao = ctx.vertex_array(program, [(points, "3f", "position")])
                resources.extend((vao, points))
                return SimpleNamespace(
                    name=material, vao=vao, placements=(0,), bounds=None
                )

            opaque = panel(1.0, 0.0, "wall")
            near = panel(2.0, 1.0, WINDOW_GLAZING)
            far = panel(3.0, 1.0, WINDOW_GLAZING)
            background = np.array([0.08, 0.25, 0.10])
            reflected = np.array([0.7, 0.5, 0.18])
            program["reflectedTest"].value = tuple(reflected)
            ctx.enable(glsl.moderngl.DEPTH_TEST)

            def scene(order, eye):
                target.use()
                target.clear(*background, 1.0, depth=1.0)
                program["eye"].value = eye
                opaque.vao.render()
                glsl.draw_glazing(ctx, target, program, order)
                self.assertTrue(target.depth_mask)
                self.assertEqual(target.color_mask, (True,) * 4)
                return np.frombuffer(
                    target.read(components=3, dtype="f4"), dtype="f4"
                ).reshape(8, 8, 3)

            try:
                normal = scene((far, near), (0.0, 0.0, 0.0))
                np.testing.assert_array_equal(
                    normal, scene((near, far), (0.0, 0.0, 0.0))
                )
                f0 = ((GLASS_IOR - 1) / (GLASS_IOR + 1)) ** 2
                weight = 2 * f0 / (1 + f0)
                transmitted = background * PANE_TRANSMISSION * (1 - weight)
                np.testing.assert_allclose(
                    normal[4, 6],
                    transmitted + weight * reflected,
                    atol=1e-5,
                )
                np.testing.assert_allclose(normal[4, 1], [0.18, 0.30, 0.55], atol=1e-6)
                # The last atlas slice mirrors the pane. The lower slices
                # belong to water and must never leak into the window.
                atlas = np.zeros((24, 8, 4), dtype="f4")
                atlas[:16] = (1, 0, 0, 1)
                # A fine opaque/transparent pattern should resolve to half coverage.
                atlas[16::2] = (0, 1, 0, 1)
                texture = ctx.texture((8, 24), 4, atlas.tobytes(), dtype="f4")
                resources.append(texture)
                lod = glsl.filter_pane_reflection(texture, 8, 900)
                self.assertEqual(lod, 3)
                program["paneReflectionLod"].value = lod
                texture.use(3)
                program["reflectionMap"].value = 3
                program["reflectionCount"].value = 2
                program["panePlane"].value = (0, 0, -1, 2)
                program["viewProjection"].write(np.eye(4, dtype="f4").tobytes())
                mirrored = scene((near, far), (0.0, 0.0, 0.0))
                combined = 0.5 * reflected + (0.0, 0.5, 0.0)
                np.testing.assert_allclose(
                    mirrored[4, 6],
                    transmitted + weight * combined,
                    atol=1e-5,
                )
                program["panePlane"].value = (0, 0, -1, 3)
                np.testing.assert_array_equal(
                    scene((near, far), (0.0, 0.0, 0.0)), normal
                )
                program["panePlane"].value = (0, 0, -1, 2)
                grazing = scene((near, far), (30.0, 0.0, 0.0))
                self.assertGreater(grazing[4, 6, 0], normal[4, 6, 0])
                program["reflectionCapture"].value = True
                program["eye"].value = (0.0, 0.0, 0.0)
                target.clear(0.0, 0.0, 0.0, 0.0, depth=1.0)
                glsl.draw_glazing(ctx, target, program, (far, near))
                capture = np.frombuffer(
                    target.read(components=4, dtype="f4"), dtype="f4"
                ).reshape(8, 8, 4)
                np.testing.assert_allclose(
                    capture[4, 6], weight * np.r_[reflected, 1.0], atol=1e-5
                )
                self.assertEqual(
                    glsl.shadow_casters(ctx, program, (near, opaque, far), np.eye(4)),
                    ([(1, opaque.vao)], []),
                )
            finally:
                for resource in reversed(resources):
                    resource.release()
