import unittest
from contextlib import ExitStack, contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from outshine.rendering.image import gl_context, resident_scene
from outshine.rendering.resident_frames import FrameSlot, ResidentFrames


class ResidentFramesTest(unittest.TestCase):
    def test_frame_timers_reuse_queries_but_exclude_skipped_passes(self):
        ctx = Mock()
        ctx.query.side_effect = lambda **kwargs: SimpleNamespace(elapsed=0)
        timers = FrameSlot(ctx, 0)
        measure = timers.begin()
        wide = measure("probe_wide")
        wide.elapsed = 4_000_000
        measure("probe_rear").elapsed = 3_000_000
        measure("camera_depth").elapsed = 1_000_000
        measure("camera_colour").elapsed = 9_000_000
        measure("diffuse_first").elapsed = 2_000_000
        measure("diffuse_second").elapsed = 1_000_000
        first = timers.results()
        self.assertEqual(first["probes_gpu_ms"], 7)
        self.assertEqual(first["opaque_gpu_ms"], 17)
        self.assertEqual(first["diffuse_gpu_ms"], 3)

        measure = timers.begin()
        self.assertIs(measure("probe_wide"), wide)
        wide.elapsed = 5_000_000
        second = timers.results()
        self.assertEqual(second["probes_gpu_ms"], 5)
        self.assertNotIn("probe_rear_gpu_ms", second)
        self.assertNotIn("diffuse_gpu_ms", second)
        self.assertEqual(ctx.query.call_count, 6)

    def test_completion_keeps_the_display_and_timings_of_the_older_pose(self):
        from outshine.rendering.glsl import FrameBuffers, display_pass

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        with context as ctx, FrameBuffers(ctx) as buffers:
            target = buffers.bounce("scene", (9, 6))
            resolve = buffers.enter_context(display_pass(ctx, target, 0, 1, resident=True))

            def paint(look, *, frame, offset_east_north_m):
                measure = frame.begin()
                target.use()
                with measure("turn" if look == 0 else "step"):
                    target.clear(red=look, blue=1 - look)
                with measure("display"):
                    display = resolve(frame.index)
                return display, {"offset": offset_east_north_m}

            draw = ResidentFrames(ctx, paint)
            expected = {look: draw(look)[0].read() for look in (0, 1)}
            self.assertNotEqual(expected[0], expected[1])
            poses = [(0, None), (1, (1., 0.)), (1, (2., 0.)), (0, (0., 0.))]
            actual = []
            for display, metrics in draw.sequence(poses):
                look, offset = poses[len(actual)]
                self.assertEqual(display.read(), expected[look])
                self.assertEqual(metrics["offset"], offset)
                self.assertIn("display_gpu_ms", metrics)
                self.assertEqual("step_gpu_ms" in metrics, look == 1)
                self.assertEqual("turn_gpu_ms" in metrics, look == 0)
                self.assertGreaterEqual(metrics["latency_ms"], metrics["drain_ms"])
                actual.append(display)
            self.assertEqual(len(actual), len(poses))
            self.assertIsNot(actual[0], actual[1])
            self.assertIs(actual[0], actual[2])
            self.assertIs(actual[1], actual[3])
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_abandoning_a_walk_drains_its_last_pose_before_reuse(self):
        ctx = Mock()
        draw = ResidentFrames(ctx, Mock(side_effect=lambda *args, **kwargs: (None, {})))
        walk = draw.sequence([(0, None), (1, None), (2, None)])
        next(walk)
        ctx.finish.assert_not_called()
        with self.assertRaises(RuntimeError):
            draw(0)
        walk.close()
        ctx.finish.assert_called_once_with()
        draw(0)
        self.assertEqual(ctx.finish.call_count, 2)

    def test_diffuse_probes_keep_camera_emission_normal_and_wide_albedo(self):
        from outshine.rendering import glsl

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, glsl.FrameBuffers(ctx) as buffers:
            program = buffers.own(ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader=glsl.shader(glsl.HERE / "reference.frag", directives=["#define OUTSHINE_DIFFUSE_PROBES"]),
            ))
            draw = buffers.own(glsl.upload(
                ctx, program, "wall", [(-1, 0, -1), (3, 0, -1), (-1, 0, 3)], [(0, 1, 2)], [(0, 0, 0, 0, 1)],
            ))
            program["viewProjection"].write(np.eye(4, dtype="f4")[[0, 2, 1, 3]].T.copy())
            program["eye"].value = (0., -10., 0.)
            program["eyeKm"].value = 6360.01
            program["sun"].value = (0., -1., 0.)
            program["shadowMoon"].value = True
            program["directSunRadiance"].value = (2., 3., 1.)
            program["surface"].value = (.3, .5, .2, .8)
            program["surfaceMoisture"].value = (1., 0., 0., 0.)
            program["visibilityLayers"].write(np.array([[.4, 1., 10.], [0.] * 3, [0.] * 3], "f4"))
            program["waterSky"].value = 1
            buffers.own(ctx.texture_array((1, 1, 2), 3, bytes(24), dtype="f4")).use(1)
            buffers.own(ctx.texture((1, 1), 3, bytes([255] * 3))).use(0)
            fields = [buffers.own(ctx.texture((4, 4), 4, dtype="f4")) for _ in range(4)]
            target = buffers.own(ctx.framebuffer(fields))
            target.use()

            def sample(mode):
                target.clear()
                program["diffuseProbe"].value = mode
                draw.vao.render(instances=1)
                light, normal, albedo = (
                    np.frombuffer(field.read(), "f4").reshape(-1, 4) for field in fields[1:]
                )
                return np.column_stack((light, normal[:, :3], albedo[:, :3]))

            camera = sample(0)
            self.assertGreater(camera[:, :3].max(), 0.)
            np.testing.assert_allclose(camera[:, 3], 1.)
            # The haze attenuates the wide view's receiver reflectance.
            x, z = (np.indices((4, 4)).reshape(2, -1) - 1.5) / 2
            distance = np.sqrt(100. + x * x + z * z)
            np.testing.assert_allclose(camera[:, 7], .3 * np.exp(-.01 * distance), rtol=1e-5)
            np.testing.assert_allclose(sample(1), camera)
            np.testing.assert_allclose(sample(2)[:, :7], camera[:, :7])
            np.testing.assert_allclose(sample(0), camera)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_rear_probe_limits_travel_and_requires_matching_view_and_support(self):
        from outshine.rendering.glsl import _RearProbe

        origin = np.array([0., 0., 1.6])
        eye = origin + [.04, 0., 0.]
        projection = np.eye(4)
        probe = _RearProbe(eye, projection, "path", ())
        step = eye + [.06, .02, .01]
        moved = projection.copy()
        moved[:3, 3] = -step
        # The flag is serialized in frame metrics.
        self.assertIs(probe.matches(step, moved, "path", origin), True)
        self.assertTrue(probe.matches(eye, projection, "path", origin))
        self.assertFalse(probe.matches(origin, projection, "path", origin))
        self.assertFalse(probe.matches(step, moved, "bridge", origin))
        self.assertFalse(probe.matches(step + [0., 0., .05], moved, "path", origin))
        moved[0, 0] *= -1
        self.assertFalse(probe.matches(step, moved, "path", origin))

    def test_rear_light_stays_anchored_across_short_steps_and_reversal(self):
        from outshine.rendering.glsl import _RearProbe

        origin = np.array([0., 0., 1.6])
        world = SimpleNamespace(eye=origin.copy(), support="path")
        capture = Mock(side_effect=[("start",), ("out",), ("return",)])
        probe = None
        for position, field in (
            (0., "start"), (.025, "start"), (.05, "start"), (.075, "start"),
            (.10, "out"), (.075, "out"), (.05, "out"), (.025, "out"), (0., "return"),
        ):
            world.eye[0] = position
            projection = np.eye(4)
            projection[0, 3] = -position
            probe = _RearProbe.acquire(probe, world, projection, origin, capture)
            self.assertEqual(probe.fields, (field,))
        self.assertEqual(capture.call_count, 3)

    def test_cover_upload_preserves_strided_views_and_shares_contiguous_storage(self):
        from outshine.rendering.glsl import cover_texture

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        with context as ctx, ExitStack() as resources:
            upload = Mock(wraps=ctx.texture)
            for dtype in (np.uint8, np.float32):
                field = np.arange(5 * 9 * 4, dtype=dtype).reshape(5, 9, 4)
                field.flags.writeable = False
                for pixels in (field, field[::-1, 1::2]):
                    cover = SimpleNamespace(pixels=pixels, transform=(0, 0, 1, 1))
                    texture, _ = cover_texture(SimpleNamespace(texture=upload), cover)
                    resources.callback(texture.release)
                    self.assertEqual(texture.size, pixels.shape[1::-1])
                    self.assertEqual(texture.read(), pixels.tobytes())
                    if pixels.flags.c_contiguous:
                        self.assertTrue(np.shares_memory(upload.call_args.args[2], pixels))

    def test_shared_tree_geometry_keeps_separate_placements_and_attributes(self):
        from outshine.rendering.glsl import upload

        ctx = Mock()
        ctx.buffer.side_effect = lambda data: Mock(size=data.nbytes)
        ctx.vertex_array.side_effect = lambda *args: Mock()
        templates = {}
        vertices = np.array([[0., 0., 0.], [2., 0., 0.], [0., 2., 4.]])
        faces = np.array([[0, 1, 2]])

        def tree(x, indices):
            return upload(
                ctx, None, "foliage", vertices, indices, [(x, 0, 0, 0, 1), (x, 3, 0, 0, 1)],
                ground_blend=np.full(3, x), templates=templates,
            )

        first, second = tree(0, faces), tree(5, faces)
        self.assertIs(first.points, second.points)
        self.assertIs(first.indices, second.indices)
        self.assertIsNot(first.instances, second.instances)
        self.assertIsNot(first.vertex_buffers[0], second.vertex_buffers[0])
        np.testing.assert_allclose(second.spheres[:, 0], first.spheres[:, 0] + 5)
        other = tree(1, faces[:, ::-1])
        self.assertIsNot(first.indices, other.indices)
        second.release()
        second.instances.release.assert_called_once()
        second.vertex_buffers[0].release.assert_called_once()
        first.points.release.assert_not_called()
        first.release()
        other.release()
        first.points.release.assert_called_once()
        first.indices.release.assert_called_once()

    def test_probe_crown_borrows_geometry_but_keeps_placement_and_refits_bounds(self):
        from outshine.rendering import glsl

        ctx = Mock()
        ctx.buffer.side_effect = lambda data: Mock(size=data.nbytes)
        ctx.vertex_array.side_effect = lambda *args: Mock()
        sites = np.array([(5, 1, 0, 0, 2), (-3, 2, 0, np.pi / 2, 1)])
        vertices = np.array([[0., 0., 0.], [2., 0., 0.], [0., 2., 4.]])
        fine = glsl.upload(ctx, None, "foliage", vertices / 2, [(0, 1, 2)] * 2, sites)
        coarse = glsl.upload(ctx, None, "foliage", vertices, [(0, 1, 2)], [(0, 0, 0, 0, 1)])
        bark = glsl.upload(ctx, None, "oak bark", vertices, [(0, 1, 2)], sites)
        stem = glsl.upload(ctx, None, "oak bark", vertices, [(0, 1, 2)] * 2, sites)
        faces = np.array([[0, 1, 2]])
        families = {
            (0, "foliage"): [(128, coarse, vertices, faces), (16, fine, vertices / 2, faces)],
            (0, "oak bark"): [(16, stem, vertices, faces), (128, bark, vertices, faces)],
        }
        with ExitStack() as resources:
            probes = glsl._probe_tree_meshes(ctx, None, resources, families)
            self.assertEqual(set(probes), {id(fine), id(stem)})
            wood = probes[id(stem)]
            self.assertIs(wood.points, bark.points)
            self.assertIs(wood.attributes, bark.attributes)
            self.assertIs(wood.instances, stem.instances)
            self.assertEqual(wood.name, "oak bark")
            probe = probes[id(fine)]
            self.assertIs(probe.points, coarse.points)
            self.assertIs(probe.indices, coarse.indices)
            self.assertIs(probe.instances, fine.instances)
            self.assertIs(probe.placements, fine.placements)
            np.testing.assert_allclose(probe.spheres[:, :3], [[7, 3, 4], [-4, 3, 2]], atol=1e-6)
        probe.vao.release.assert_called_once()
        coarse.points.release.assert_not_called()
        fine.instances.release.assert_not_called()

    def test_probe_stem_shares_one_short_index_buffer_across_placements(self):
        from outshine.rendering import glsl
        from outshine.vegetation.axis_surface import axis_mesh

        ctx = Mock()
        ctx.buffer.side_effect = lambda data: Mock(size=data.nbytes)
        ctx.vertex_array.side_effect = lambda *args: Mock()
        sites = [(0., 0., 0., 0., 1.), (2., 0., 0., 0., 1.)]
        stem = axis_mesh(10., .1, .15, .01, 24, 12)
        v, f = stem["vertices"], stem["faces"]
        batches = [glsl.upload(ctx, None, "oak bark", v, f, sites) for _ in range(2)]
        family = [(step, batch, v, f) for step, batch in zip((16, 128), batches, strict=True)]
        with ExitStack() as resources:
            probes = glsl._probe_tree_meshes(ctx, None, resources, {0: family})
            first, second = (probes[id(batch)] for batch in batches)
            self.assertIs(first.indices, second.indices)
            self.assertLess(first.indices.size, batches[1].indices.size)
            self.assertIs(second.bounds, batches[1].bounds)
            self.assertIs(first.points, batches[1].points)
            self.assertIs(first.instances, batches[0].instances)
        first.indices.release.assert_called_once()
        for batch in batches:
            batch.indices.release.assert_not_called()

    def test_walk_benchmark_reaches_endpoint_then_returns_without_drift(self):
        from experiments.render import measure_turn

        record = {
            "place": {"offset_east_north_m": [1., 2.], "heading_deg": 42., "pitch_deg": -3.},
            "config": {}, "renderer": {},
        }
        draw = Mock(side_effect=lambda *args, **kwargs: (None, {}))
        scene = ResidentFrames(Mock(), draw)
        with (
            patch.object(measure_turn.Image, "open"),
            patch.object(measure_turn, "metadata", return_value=record),
            patch.object(measure_turn, "resident_scene", return_value=nullcontext(scene)) as prepare,
        ):
            result = measure_turn.measure(None, None, 4, travel=(-1., 2.), serial=True)
            rotated = measure_turn.measure(None, None, 4, travel=(-1., 2.), rotate=True, laps=3)
            with self.assertRaises(ValueError):
                measure_turn.measure(None, None, 3, travel=(-1., 2.))
            with self.assertRaises(ValueError):
                measure_turn.measure(None, None, 4, laps=0)
        self.assertEqual([frame["heading_deg"] for frame in result["frames"]], [42.] * 4)
        self.assertEqual(result["frames_in_flight"], 1)
        self.assertEqual(rotated["frames_in_flight"], 2)
        self.assertEqual(len(rotated["latency_median_p95_p99_ms"]), 3)
        self.assertEqual([frame["heading_deg"] for frame in rotated["frames"]], [132., 222., 312., 42.] * 3)
        self.assertEqual(prepare.call_count, 2)
        self.assertEqual(draw.call_count, 18)
        self.assertEqual(len(rotated["lap_peak_rss_bytes"]), 3)
        self.assertEqual(rotated["peak_rss_bytes"], max(rotated["lap_peak_rss_bytes"]))
        for start in (1, 6, 10, 14):
            np.testing.assert_array_equal(
                [call.kwargs["offset_east_north_m"] for call in draw.call_args_list[start:start + 4]],
                [[.5, 3.], [0., 4.], [.5, 3.], [1., 2.]],
            )

    def test_support_window_preserves_crossing_faces_edges_and_return(self):
        from outshine.world.view import SupportWindow, support_height

        # One triangle spans the entire window with all vertices outside.
        # Another just beyond the east edge still passes the weight tolerance.
        vertices = np.array([
            [-20., -20., 1.], [20., -20., 3.], [0., 20., 2.],
            [4.0000001, -1., 4.], [8., -1., 4.], [4.0000001, 1., 4.],
            [50., 0., 5.], [51., 0., 6.], [50., 1., 5.],
        ])
        faces = np.array([(0, 1, 2), (3, 4, 5)] + [(6, 7, 8)] * 128)
        mesh = vertices, faces
        window = SupportWindow()
        for xy in ((0., 0.), (4., 0.), (50.25, .25), (100., 0.), (0., 0.)):
            np.testing.assert_array_equal(window.heights(mesh, xy), support_height(mesh, xy))
        self.assertEqual(len(window.heights(mesh, (4., 0.))), 2)
        self.assertEqual(len(window.meshes), 1)
        self.assertEqual(len(next(iter(window.meshes.values()))[1]), 2)

    def test_walking_queries_only_local_water_candidates(self):
        import shapely
        from outshine.world.scene import SceneView
        from outshine.world.view import resident_eye

        world = object.__new__(SceneView)
        world.source = SimpleNamespace(datum=0.)
        world.local = {}
        world.eye_height_m = 1.5
        world.submerged = None
        world.coastal_stacks = ()
        world.walkable_overlays = Mock(return_value=())
        pond = SimpleNamespace(footprint=shapely.box(-1, -1, 1, 1), heights=lambda source, xy: [2.])
        distant = SimpleNamespace(footprint=shapely.box(40, 40, 42, 42))
        world.water_plan = (distant, pond)
        index = world.water_index
        with patch("shapely.STRtree", side_effect=AssertionError), patch(
            "shapely.geometry.base.BaseGeometry.covers", autospec=True, return_value=True,
        ) as covers:
            place = {"id": "walk", "absolute_eye_m": 1.}
            resident_eye(world, place, (2., 0.))
            covers.assert_not_called()
            with self.assertRaisesRegex(ValueError, "Entering water"):
                resident_eye(world, place, (1., 0.))
            covers.assert_called_once()
            self.assertIs(covers.call_args.args[0], pond.footprint)
            self.assertIs(world.water_index, index)

    def test_steps_follow_fitted_support_and_overlays(self):
        from outshine.world.view import resident_eye

        def mesh(z):
            return np.array([[0., 0., z], [2., 0., z + 1], [0., 2., z]]), np.array([[0, 1, 2]])

        world = SimpleNamespace(
            submerged=None, eye_height_m=1.5, source=SimpleNamespace(datum=10., height=lambda xy: [0.]),
            water_plan=(), coastal_stacks=(), local={"paving": mesh(1.)},
            walkable_overlays=Mock(return_value=[mesh(1.25)]),
        )
        place = {"id": "test", "support": "sidewalk"}
        eye, material = resident_eye(world, place, (1., .5))
        self.assertEqual(material, "paving")
        world.walkable_overlays.assert_called_once_with(material)
        np.testing.assert_array_equal(eye, [1., .5, 3.25])
        for xy in ((1., 2.), (0.,), (np.nan, 1.), (0., 251.)):
            with self.assertRaises(ValueError):
                resident_eye(world, place, xy)
        fixed = place | {"absolute_eye_m": 15.}
        eye, _ = resident_eye(world, fixed, (1., .5))
        self.assertEqual(eye[2], 5.)
        with (
            patch("outshine.world.view.water_contact", return_value=(6., object())),
            self.assertRaisesRegex(ValueError, "Entering water"),
        ):
            resident_eye(world, fixed, (1., .5))
        world.submerged = object()
        with self.assertRaisesRegex(ValueError, "Underwater"):
            resident_eye(world, place, (1., .5))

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

    def test_material_changes_preserve_draw_order_and_reset_between_passes(self):
        from outshine.rendering import glsl

        # The signed zero distinguishes a bitwise change from a numeric one.
        program = {"flag": Mock(fmt="1i", dimension=1), "pair": Mock(fmt="2f", dimension=2)}
        world = SimpleNamespace(weather_state=None, detail_frame=None, exterior_entrance_light_level=1.)
        materials = glsl.SurfaceMaterials(None, program, {}, {}, world, None)
        texture = Mock()
        history = []

        def batch(name, *, normals=False, detail=False, rain=(1., 0.)):
            vao = Mock()
            vao.render.side_effect = lambda instances: history.append((name, materials.writes))
            return SimpleNamespace(
                name=name, has_support_normals=normals, world_detail=detail,
                pavement_response=rain, vao=vao, placements=[1],
            )

        def parameters(*args):
            draw = args[-1]
            if draw.name == "plain":
                return {"flag": False}, {}
            return {
                "flag": draw.has_support_normals,
                "pair": (draw.pavement_response[0], -0. if draw.world_detail else 0.),
            }, {2: texture}

        dry = batch("path")
        wet = batch("path", rain=(.8, .3))
        with patch.object(glsl, "_surface_parameters", side_effect=parameters) as prepare:
            pane = batch(glsl.WINDOW_GLAZING)
            glazing = materials.draw([
                dry, dry, batch("water"), pane,
                batch("path", normals=True), batch("path", detail=True), wet, dry,
            ], capture=True)
            self.assertEqual(glazing, [pane])
            self.assertEqual(history, [("path", n) for n in (2, 2, 3, 5, 6, 7)])
            texture.use.assert_called_once_with(2)
            materials.draw([dry, batch("water")])
            self.assertEqual(history[-2:], [("path", 9), ("water", 9)])
            self.assertEqual(prepare.call_count, 5)
            self.assertEqual(texture.use.call_count, 2)

            # The same plain -> dry transition inherits a different pair
            # from the preceding material on its second use.
            plain = batch("plain")
            materials.draw([dry, plain, dry, wet, plain, dry])
            self.assertEqual([n for _, n in history[-6:]], [11, 11, 11, 12, 12, 13])
            materials.draw([plain, dry])
            self.assertEqual([n for _, n in history[-2:]], [14, 15])

    def test_turn_bakes_missing_detail_without_uploading_or_submitting_draws(self):
        from outshine.rendering import glsl

        def batch(name):
            return SimpleNamespace(
                name=name, pavement_response=(1., 0.), has_support_normals=False, world_detail=False,
                vao=Mock(), placements=[1],
            )

        road, timber = batch("road"), batch("bank timber")
        pane = SimpleNamespace(name=glsl.WINDOW_GLAZING)
        frame = Mock()
        frame.offset.return_value = (0., 0.)
        world = SimpleNamespace(weather_state=None, detail_frame=frame, exterior_entrance_light_level=1.)
        with (
            patch.object(glsl, "detail_texture") as upload,
            patch.object(glsl, "ground_detail") as bake,
        ):
            ctx, textures = Mock(), {}
            materials = glsl.SurfaceMaterials(ctx, {}, textures, {}, world, None, Mock())
            materials.draw([road])
            upload.reset_mock()
            materials.prepare_turn([road, pane, timber, batch(timber.name)])
            bake.assert_called_once_with("bank timber")
            upload.assert_not_called()
            timber.vao.render.assert_not_called()
            self.assertEqual(materials.binds, 1)
            materials.draw([timber])
            timber.vao.render.assert_called_once_with(instances=1)
            upload.assert_called_once_with(ctx, textures, "bank timber")

    def test_depth_replay_refines_instances_before_colour_and_leaves_glass_for_later(self):
        from outshine.rendering import glsl

        ctx, prepass, block = Mock(), Mock(), Mock()
        program = {"glazingPass": Mock(value=0), "rejectHidden": Mock(value=False)}
        materials = glsl.SurfaceMaterials(ctx, program, {}, {}, Mock(), None, block)
        ground, trees, pane = Mock(), Mock(), Mock()
        ground.name, trees.name, pane.name = "ground", "trees", glsl.WINDOW_GLAZING
        ground.placements = [1]
        array = Mock()
        indirect = materials.indirect = Mock(jobs={id(trees): (array, 2, 5)})
        history = []
        intervals = []

        @contextmanager
        def measure(name):
            intervals.append((name, "start", len(history)))
            yield
            intervals.append((name, "end", len(history)))

        def record(*args, **kwargs):
            history.append((program["glazingPass"].value, program["rejectHidden"].value))

        ground.vao.render.side_effect = array.render_indirect.side_effect = record
        indirect.refine_depth.side_effect = lambda: self.assertEqual(history, [(1, False)] * 2)

        def batches(*args, **kwargs):
            yield ground
            self.assertEqual(history, [(1, False)])
            yield pane
            yield trees

        with (
            patch.object(glsl, "view_batches", side_effect=batches) as select,
            patch.object(glsl, "_surface_parameters", return_value=({}, {})),
        ):
            self.assertEqual(materials.draw_view(ctx, (), None, prepass=prepass, measure=measure), [pane])
        self.assertEqual(intervals, [
            ("camera_depth", "start", 0), ("camera_depth", "end", 2),
            ("camera_colour", "start", 2), ("camera_colour", "end", 4),
        ])
        select.assert_called_once_with(
            ctx, program, (), None, indirect=indirect, depth=prepass.depth_attachment, probe_size=None, mask=None,
        )
        self.assertEqual(history, [(1, False)] * 2 + [(0, True)] * 2)
        self.assertFalse(program["rejectHidden"].value)
        pane.vao.render.assert_not_called()
        indirect.refine_depth.assert_called_once_with()
        indirect.finish.assert_called_once_with()

    def test_camera_depth_borrows_the_colour_instance_stream_and_command_offsets(self):
        from outshine.rendering import glsl

        ctx, buffers = Mock(), Mock()
        buffers.own.side_effect = lambda resource: resource
        materials = glsl.SurfaceMaterials(ctx, {}, {}, {}, Mock(), None)
        ground, trees, pane = Mock(), Mock(), Mock()
        ground.name, trees.name, pane.name = "ground", "trees", glsl.WINDOW_GLAZING
        ground.placements = [1]
        colour = Mock()
        indirect = materials.indirect = Mock(jobs={id(trees): (colour, 7, 3)})
        fixed, instanced = Mock(), Mock()
        with patch.object(glsl, "shadow_vao", side_effect=[fixed, instanced]) as bind:
            materials.prepare_depth(ctx, [ground, trees, pane], buffers)
        self.assertEqual([entry.args[-1] for entry in bind.call_args_list], [ground.instances, indirect.stream])
        self.assertNotIn(id(pane), materials.depth_arrays)
        for batch in (ground, trees):
            materials._submit(batch, indirect, materials.depth_arrays[id(batch)])
        fixed.render.assert_called_once_with(instances=1)
        instanced.render_indirect.assert_called_once_with(indirect.commands, count=3, first=7)
        colour.render_indirect.assert_not_called()

    def test_resident_material_blocks_restore_variant_after_glazing(self):
        from outshine.rendering import glsl

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        with context as ctx, ExitStack() as resources:
            block = glsl.MaterialBlock(ctx, resources, glsl.shader(glsl.HERE / "surface_parameters.glsl"))
            fragment = "#version 410 core\n" + block.declaration + """
out vec4 colour;
void main() {
    if (gl_FragCoord.x < 1.) colour = vec4(surface.rgb, glassIor);
    else colour = vec4(detailScale.z, landscapeBlend.y, float(terrainCoverMode),
                       worldDetail && smoothBedRelief.y ? 1. : 0.);
}
"""
            program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
            resources.callback(program.release)
            target = ctx.simple_framebuffer((2, 1), components=4, dtype="f4")
            resources.callback(target.release)
            target.use()
            quad = ctx.vertex_array(program, [])
            resources.callback(quad.release)
            world = SimpleNamespace(weather_state=None, detail_frame=None, exterior_entrance_light_level=1.)
            materials = glsl.SurfaceMaterials(ctx, program, {}, {}, world, None, block)
            batch = SimpleNamespace(
                name="ground", has_support_normals=False, world_detail=True,
                pavement_response=(1., 0.), placements=[1], vao=Mock(),
            )
            batch.vao.render.side_effect = lambda instances: quad.render(vertices=3)
            values = {
                "surface": (.25, .5, .75, 1.), "glassIor": 1., "worldDetail": True,
                "smoothBedRelief": (False, True), "detailScale": (2., 4., 8.),
                "landscapeBlend": (0., .125), "terrainCoverMode": 3,
            }

            def pixels():
                return np.frombuffer(target.read(components=4, dtype="f4"), "f4").reshape(2, 4)

            with patch.object(glsl, "_surface_parameters", return_value=(values, {})) as prepare:
                materials.draw([batch, batch])
                expected = pixels()
                np.testing.assert_array_equal(expected, [[.25, .5, .75, 1.], [8., .125, 3., 1.]])
                materials.pane.bind_to_uniform_block(glsl.MATERIAL_BINDING)
                quad.render(vertices=3)
                np.testing.assert_allclose(pixels()[0], [*glsl.PANE_TRANSMISSION, glsl.GLASS_IOR])
                np.testing.assert_array_equal(pixels()[1], 0)
                materials.draw([batch])
                np.testing.assert_array_equal(pixels(), expected)
                prepare.assert_called_once()
                self.assertEqual((materials.binds, materials.writes), (2, 0))
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_water_query_checks_triangles_and_ignores_stale_depth_on_return(self):
        from outshine.rendering import glsl

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, glsl.FrameBuffers(ctx, readable_depth=True) as buffers:
            materials = glsl.SurfaceMaterials(ctx, {}, {}, {}, Mock(), None)
            program = buffers.own(ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader="#version 410 core\nvoid main() {}",
            ))
            # The box overlaps the top right corner but the triangle misses it.
            water = glsl.upload(
                ctx, program, "regional water", [(0, 3, 0), (3, 0, 0), (3, 3, 0)],
                [(0, 1, 2)], [(0, 0, 0, 0, 1)],
            )
            buffers.callback(water.release)
            receivers = glsl._SceneBatches([water])
            materials.prepare_depth(ctx, receivers, buffers)
            depth = buffers.own(ctx.depth_texture((32, 32)))
            target = buffers.own(ctx.framebuffer(depth_attachment=depth))
            target.use()
            target.clear(depth=0.)
            matrix = np.eye(4)
            for shift, visible in ((0., False), (-.6, True), (-6., False), (-.6, True)):
                matrix[:2, 3] = shift
                ctx.enable(glsl.moderngl.DEPTH_TEST)
                query = materials.water_samples(ctx, target, receivers, matrix)
                self.assertEqual(bool(query.samples), visible)
            np.testing.assert_array_equal(np.frombuffer(depth.read(), "f4"), 0.)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_mirror_depth_tracks_projected_water_and_keeps_wave_and_blur_margin(self):
        from outshine.rendering import glsl
        from outshine.rendering.compute import supports_compute

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, glsl.FrameBuffers(ctx, readable_depth=True) as buffers:
            if not supports_compute(ctx):
                self.skipTest("Water coverage requires shader storage")
            program = buffers.own(ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader="#version 410 core\nvoid main() {}",
            ))
            water = glsl.upload(
                ctx, program, "regional water", [(.48, -.02, 0), (.52, -.02, 0), (.5, .02, 0)],
                [(0, 1, 2)], [(0, 0, 0, 0, 1)],
            )
            buffers.callback(water.release)
            depth = buffers.own(ctx.depth_texture((320, 180)))
            target = buffers.own(ctx.framebuffer(depth_attachment=depth))
            capture = buffers.reflections(glsl.REFLECTION_SIZE)
            mask = glsl._ReflectionMask(ctx, buffers, target, glsl._SceneBatches([water]))
            # Reflection about x=0 puts the receiver at u=.25 instead of .75.
            plane = SimpleNamespace(coefficients=lambda: (1., 0., 0., 0.))
            matrix = np.eye(4)
            for shift in (0., 2., 0.):
                matrix[0, 3] = shift
                capture.use()
                capture.clear(depth=1.)
                mask.draw(ctx, capture, matrix, plane)
                pixels = np.frombuffer(capture.depth_attachment.read(), "f4").reshape(360, 640)
                if shift:
                    np.testing.assert_array_equal(pixels, 0.)
                else:
                    np.testing.assert_array_equal(pixels[147:214, 113:208], 1.)
                    np.testing.assert_array_equal(pixels[:, 320:], 0.)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_probe_water_reuses_depth_geometry_and_erases_diffuse_light(self):
        from outshine.rendering import glsl

        try:
            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, glsl.FrameBuffers(ctx, readable_depth=True) as buffers:
            materials = glsl.SurfaceMaterials(ctx, {}, {}, {}, Mock(), None)
            program = buffers.own(ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader="#version 410 core\nvoid main() {}",
            ))
            water = glsl.upload(
                ctx, program, "water", [(-1, -1, 0), (3, -1, 0), (-1, 3, 0)],
                [(0, 1, 2)], [(0, 0, 0, 0, 1)],
            )
            buffers.callback(water.release)
            materials.prepare_depth(ctx, [water], buffers)
            ctx.enable(glsl.moderngl.DEPTH_TEST)

            def paint(matrix, eye):
                ctx.clear(1, 1, 1, 1, depth=1.)
                materials.draw_view(ctx, [water], matrix, probe=True)

            light = buffers.surroundings("wide", (4, 4), np.eye(4), paint)[0]
            np.testing.assert_array_equal(np.frombuffer(light.read(), "f4"), 0.)
            depth = buffers.targets["wide"].depth_attachment
            np.testing.assert_allclose(np.frombuffer(depth.read(), "f4"), 1 / np.log2(240001.), atol=1e-6)
            self.assertFalse(materials.variants)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_resident_display_averages_fractional_coverage_before_tone_mapping(self):
        try:
            from outshine.rendering.glsl import FrameBuffers, display_pass

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, FrameBuffers(ctx) as buffers:
            rgb = np.random.default_rng(77).uniform(0, 4, (6, 9, 4)).astype("f4")
            target = buffers.bounce("first", (9, 6))
            target.color_attachments[0].write(rgb)
            with display_pass(ctx, target, 0, 1, resident=True) as resolve:
                display = resolve()
                self.assertEqual(display.size, (6, 4))
                actual = np.frombuffer(display.read(), "u1")

            # Split each source texel into 2x2 equal areas, then average
            # complete 3x3 blocks before applying the same display curve.
            fine = rgb.repeat(2, axis=0).repeat(2, axis=1)
            linear = fine.reshape(4, 3, 6, 3, 4).mean(axis=(1, 3))
            reference = buffers.bounce("transfer", (12, 8))
            reference.color_attachments[0].write(linear.repeat(2, axis=0).repeat(2, axis=1))
            with display_pass(ctx, reference, 0, 1) as resolve:
                expected = np.frombuffer(resolve().read(), "u1")
                np.testing.assert_allclose(actual, expected, atol=1, rtol=0)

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
            light, normal, albedo = buffers.surroundings("wide", size, None, paint)
            self.assertTrue(np.frombuffer(light.read(), "f4").any())
            other, rear_normal = buffers.surroundings("rear", size, None, paint)
            wide = buffers.targets["wide"]
            rear = buffers.targets["rear"]
            self.assertIs(wide.depth_attachment, rear.depth_attachment)
            self.assertIs(wide.color_attachments[0], rear.color_attachments[0])
            self.assertIsNot(normal, rear_normal)
            portal, = buffers.surroundings("portal", (8, 8), None, paint)
            self.assertEqual(portal.size, (8, 8))
            self.assertIsNot(wide.depth_attachment, buffers.targets["portal"].depth_attachment)
            self.assertTrue(np.frombuffer(albedo.read(), "u1").all())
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
