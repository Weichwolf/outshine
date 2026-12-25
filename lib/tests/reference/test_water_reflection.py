from types import SimpleNamespace
from unittest import TestCase

import numpy as np
from outshine.geometry.geodesy import LocalMetricFrame
from outshine.rendering.water_reflection import (
    ReflectionPlane,
    ReflectionReceivers,
    receiver_distances,
    reflection_planes,
    reflection_range,
    reflection_receivers,
)
from outshine.water.optics import SubmergedView, WaterOptics
from outshine.water.water_surface import WaterBody
from shapely import box


def flat_water(footprint, height):
    return SimpleNamespace(
        footprint=footprint, heights=lambda _, points: np.full(len(points), height)
    )


class WaterReflectionTests(TestCase):
    def test_travel_rechecks_shoreline_crossings_and_reach_in_source_order(self):
        from unittest.mock import Mock

        lake = flat_water(box(-1, 650, 1, 660), 0.)
        distant = flat_water(box(-1, 6001, 1, 6010), 0.)
        river = flat_water(box(-10, 1, 10, 5), 0.)
        river.profile = True
        river.heights = lambda _, xy: 2. + .001 * xy[:, 1]
        for body in (lake, distant):
            body.heights = Mock(wraps=body.heights)
        camera = SimpleNamespace(
            eye=np.array([0., 0., 1.]), frame=None, water_plan=(lake, distant, river),
        )
        index = ReflectionReceivers(camera)

        def sample(north, altitude):
            camera.eye[:] = [0., north, altitude]
            return [(body, plane.height, plane.reach_m) for body, plane, _ in index.at(camera)]

        self.assertEqual(sample(0., 1.), [(river, 2., 650.)])
        distant.heights.assert_not_called()
        self.assertEqual(sample(.5, 1.), [(lake, 0., 650.), (river, 2.0005, 650.)])
        self.assertEqual(sample(-.5, 1.), [(river, 1.9995, 650.)])
        self.assertEqual(sample(0., 4.), [(lake, 0., 800.), (river, 2., 650.)])
        self.assertEqual(sample(1., 40.), [(lake, 0., 6000.), (river, 2.001, 650.)])
        self.assertEqual(sample(2., 40.), [(lake, 0., 6000.), (distant, 0., 6000.), (river, 2.002, 650.)])
        self.assertEqual(sample(0., 1.), [(river, 2., 650.)])
        lake.heights.assert_called_once()
        distant.heights.assert_called_once()

    def test_steep_view_skips_distant_shores_and_rechecks_after_travel(self):
        from unittest.mock import patch

        from outshine.rendering import water_reflection

        lake = flat_water(box(-50, 100, 50, 180), 0.)
        river = flat_water(box(-50, 200, 50, 280), 0.)
        river.profile = True
        river.heights = lambda _, xy: xy[:, 1] * .001
        camera = SimpleNamespace(
            eye=np.array([0., 0., 5.]), look=np.array([0., .6, -.8]),
            focal=707., frame=None, water_plan=[lake, river],
        )
        index = ReflectionReceivers(camera)
        with patch.object(water_reflection, "receiver_distances", wraps=receiver_distances) as intersect:
            self.assertEqual(reflection_planes(camera, receivers=index), ())
            intersect.assert_not_called()
        for north in (98., 198., 0.):
            camera.eye[1] = north
            expected = reflection_planes(camera, receivers=tuple(reflection_receivers(camera)))
            actual = reflection_planes(camera, receivers=index)
            self.assertEqual(len(actual), int(north > 0))
            np.testing.assert_array_equal(
                [p.coefficients() for p in actual], [p.coefficients() for p in expected],
            )
        camera.look = np.array([0., 1., 0.])
        self.assertTrue(reflection_planes(camera, receivers=index))

    def test_receiver_drop_accounts_for_curvature_away_from_frame_origin(self):
        frame = LocalMetricFrame(37.18, 9.71, 0., (88775., 110984.))
        lake = flat_water(box(-100., 5040., 100., 5160.), 0.)
        camera = SimpleNamespace(
            eye=np.array([0., 5000., 1.]), frame=frame, water_plan=[lake],
        )
        # A flat plane would intersect after 20 m. At this northing the
        # ellipsoid drops almost two metres, putting the hit inside the lake.
        (_, plane, _), = ReflectionReceivers(camera).at(camera, min_slope=.05)
        ray = np.array([[0., 1., -.05]])
        distance, = receiver_distances(camera.eye, ray, plane)
        self.assertGreater(distance, 40.)
        self.assertLess(distance, 160.)

    def test_reflection_clip_preserves_the_first_visible_normal(self):
        try:
            from outshine.rendering import glsl
            from outshine.rendering.image import gl_context

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx:
            vertex = glsl.shader(glsl.HERE / "reference.vert")
            # Read the normal instead of lighting it. The clip plane splits
            # the first 2x2 derivative group between rows zero and one.
            fragment = glsl.shader(glsl.HERE / "reference.frag")
            fragment = fragment[:fragment.index("float opacity = 1.;")]
            fragment += "colour=vec4(geometricNormal,1.); } }"
            program = ctx.program(vertex_shader=vertex, fragment_shader=fragment)
            surface = glsl.upload(
                ctx, program, "sidewalk", [(-1., -1., 0.), (3., -1., 0.), (-1., 3., 0.)],
                [(0, 1, 2)], [(0., 0., 0., 0., 1.)],
            )
            target = ctx.simple_framebuffer((4, 4), components=4, dtype="f4")
            blank = ctx.texture((1, 1), 4, bytes(4))
            try:
                blank.use(0)
                program["viewProjection"].write(np.eye(4, dtype="f4"))
                program["eye"].value = (0, 0, 1)
                program["reflectionCapture"].value = True
                program["reflectionClip"].value = (0, 1, 0, 0.25)
                target.use()
                target.clear()
                surface.vao.render()
                pixels = np.frombuffer(target.read(components=4, dtype="f4"), dtype="f4")
                expected = np.zeros((4, 4, 4))
                expected[1:, :, 2:] = 1
                np.testing.assert_allclose(pixels.reshape(4, 4, 4), expected)
            finally:
                blank.release()
                target.release()
                surface.release()
                program.release()

    def test_high_viewpoint_retains_the_distant_lake_receiver(self):
        frame = LocalMetricFrame(37.18, 9.71, 0.0, (88775.0, 110984.0))
        lake = WaterBody(box(-2800, 700, 2800, 5900), 0.0, water_class="lake")
        camera = SimpleNamespace(
            eye=np.array([0.0, 0.0, 29.0]),
            look=np.array([0.0, np.cos(0.035), np.sin(0.035)]),
            focal=938.0,
            frame=frame,
            water_plan=(lake,),
        )
        (plane,) = reflection_planes(camera)
        self.assertAlmostEqual(plane.reach_m, 5800.0)
        xy = np.array([[620.0, 1300.0], [-1500.0, 3500.0], [2100.0, 5100.0]])
        z = lake.heights(frame, xy)
        error = np.column_stack((xy, z)) @ plane.normal + plane.offset
        self.assertLess(error[-1], -2.0)
        np.testing.assert_allclose(error + xy**2 @ plane.curvature, 0, atol=0.02)
        camera.eye[2] = 1.0
        self.assertEqual(reflection_planes(camera), ())

    def test_receiver_uses_the_near_intersection_and_rejects_a_ray_over_the_horizon(
        self,
    ):
        plane = ReflectionPlane.through((0, 0), 0.0, (0.0, 0.0), curvature=(1e-7, 1e-7))
        eye = np.array([0.0, 0.0, 12.0])
        point = np.array([0.0, 2000.0, -0.4])
        ray = point - eye
        distance = np.linalg.norm(ray)
        rays = np.array([ray / distance, [0.0, 1.0, -0.001], [0.0, 0.0, -1.0]])
        np.testing.assert_allclose(
            receiver_distances(eye, rays, plane), [distance, np.inf, 12.0]
        )

    def test_submerged_camera_reflects_the_wet_side_only_when_visible(self):
        optics = WaterOptics((0.47, 0.145, 0.095), (0.24, 0.071, 0.051))
        camera = SimpleNamespace(
            eye=np.array([0.0, 0.0, -0.32]),
            look=np.array([0.0, 1.0, 0.0]),
            focal=707.0,
            submerged=SubmergedView(0.32, optics, (0.0003, 0.0002)),
        )
        (plane,) = reflection_planes(camera)
        self.assertLess(plane.normal[2], 0)
        self.assertGreater(plane.normal @ camera.eye + plane.offset, 0)
        reflected = (plane.mirror() @ [*camera.eye, 1])[:3]
        self.assertLess(plane.normal @ reflected + plane.offset, 0)
        self.assertAlmostEqual(reflection_range(camera), 41.17919, places=4)
        self.assertEqual(plane.reach_m, reflection_range(camera))
        camera.look = np.array([0.0, 0.4, -np.sqrt(0.84)])
        self.assertEqual(reflection_planes(camera), ())

    def test_captures_the_two_levels_in_view_and_skips_water_behind(self):
        camera = SimpleNamespace(
            eye=np.array([0.0, 0.0, 4.0]),
            look=np.array([0.0, 12 / 13, -5 / 13]),
            focal=707.0,
            frame=None,
            water_plan=[
                flat_water(box(-30, 2, 0, 30), 1.0),
                flat_water(box(0, 2, 30, 30), -1.0),
                flat_water(box(-30, -30, 30, -2), 2.5),
            ],
        )
        self.assertEqual({p.height for p in reflection_planes(camera)}, {-1.0, 1.0})
        camera.water_plan = camera.water_plan[2:]
        self.assertEqual(reflection_planes(camera), ())

    def test_turn_reuses_receiver_heights_but_refits_visible_river_slope(self):
        river = flat_water(box(-20, -150, 20, 150), 1.0)
        river.profile = True
        river.heights = lambda _, xy: 1.1 - np.abs(xy[:, 1]) * .0005
        lake = flat_water(box(-20, -40, 0, -4), 2.0)
        camera = SimpleNamespace(
            eye=np.array([0., 0., 4.]), look=np.array([0., 12 / 13, -5 / 13]),
            focal=707., frame=None, water_plan=[river, lake],
        )
        receivers = tuple(reflection_receivers(camera))
        lake.heights = lambda *_: self.fail("resampled a stationary lake")
        north, = reflection_planes(camera, receivers=receivers)
        self.assertGreater(north.normal[1], 0)
        camera.look[1] *= -1
        south = reflection_planes(camera, receivers=receivers)
        self.assertTrue(any(p.height == 2.0 for p in south))
        self.assertTrue(any(p.normal[1] < 0 for p in south))
        camera.look[1] *= -1
        again, = reflection_planes(camera, receivers=receivers)
        np.testing.assert_array_equal(again.normal, north.normal)

    def test_mirror_fixes_the_water_plane_and_reverses_elevation(self):
        mirror = ReflectionPlane.through((0, 0), 3.5, (0, 0)).mirror()
        np.testing.assert_allclose(mirror @ [2, 5, 3.5, 1], [2, 5, 3.5, 1])
        np.testing.assert_allclose(mirror @ [2, 5, 8.5, 1], [2, 5, -1.5, 1])
        np.testing.assert_allclose(mirror @ mirror, np.eye(4))

    def test_downhill_water_selects_a_tilted_mirror(self):
        body = flat_water(box(-20, 2, 20, 150), 1.0)
        body.profile = True
        body.heights = lambda _, points: 1.1 - points[:, 1] * 0.0005
        camera = SimpleNamespace(
            eye=np.array([0.0, 0.0, 4.0]),
            look=np.array([0.0, 12 / 13, -5 / 13]),
            focal=707.0,
            frame=None,
            water_plan=[body],
        )
        (plane,) = reflection_planes(camera)
        self.assertEqual(plane.reach_m, 650.0)
        self.assertEqual(plane.curvature, (0.0, 0.0))
        np.testing.assert_allclose(
            plane.normal[:2] / plane.normal[2], [0.0, 0.0005], atol=1e-8
        )
        xyz = [2, 100, 1.05, 1]
        np.testing.assert_allclose(plane.mirror() @ xyz, xyz)
