import gc
import os
import tempfile
import time
import unittest
import weakref
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from outshine import Camera, render_png
from outshine.rendering.image import (
    _needs_sky_archive,
    _RenderStages,
    _scene_allocations,
    blender_run,
    render_scene,
)
from outshine.world import LOCAL_RADIUS_M


class RenderCameraTest(unittest.TestCase):
    def test_only_a_pending_old_scan_moves_into_resident_preparation(self):
        original = gc.get_threshold()
        self.addCleanup(gc.set_threshold, *original)
        gc.set_threshold(2000, 10, 10)
        if gc.get_threshold() != (2000, 10, 10):
            self.skipTest("Three-generation collector unavailable")
        for motion, count, expected in ((True, 41, 1), (True, 1, 0), (False, 41, 0)):
            with (
                self.subTest(motion=motion, count=count),
                patch("outshine.rendering.image.threading.active_count", return_value=1),
                patch("outshine.rendering.image.gc.isenabled", return_value=True),
                patch("outshine.rendering.image.gc.get_count", return_value=(2, 7, count)),
                patch("outshine.rendering.image.gc.collect") as collect,
            ):
                with _scene_allocations(resident=motion):
                    collect.assert_not_called()
                self.assertEqual(collect.call_count, expected)
                self.assertEqual(gc.get_threshold(), (2000, 10, 10))

    def test_scene_collections_keep_young_generation_and_restore_after_failure(self):
        previous = gc.get_threshold()
        self.addCleanup(gc.set_threshold, *previous)
        gc.set_threshold(2000, 10, 10)
        if gc.get_threshold() != (2000, 10, 10):
            self.skipTest("Three-generation collector unavailable")
        with (
            patch("outshine.rendering.image.threading.active_count", return_value=1),
            patch("outshine.rendering.image.gc.isenabled", return_value=True),
            self.assertRaisesRegex(RuntimeError, "interrupted"),
            _scene_allocations(),
        ):
            young, middle, old = gc.get_threshold()
            self.assertEqual(young, 2000)
            self.assertEqual(middle, 10)
            self.assertGreater(old, 10)
            with _scene_allocations():
                self.assertEqual(gc.get_threshold(), (young, middle, old))
            self.assertEqual(gc.get_threshold(), (young, middle, old))
            raise RuntimeError("interrupted")
        self.assertEqual(gc.get_threshold(), (2000, 10, 10))
        with _scene_allocations():
            gc.set_threshold(700, 20, 30)
        self.assertEqual(gc.get_threshold(), (700, 20, 30))

    def test_scene_collections_respect_host_settings(self):
        for active, enabled, thresholds in (
            (1, False, (700, 10, 10)), (2, True, (2000, 10, 10)), (1, True, (700, 20, 30)),
        ):
            with (
                patch("outshine.rendering.image.threading.active_count", return_value=active),
                patch("outshine.rendering.image.gc.isenabled", return_value=enabled),
                patch("outshine.rendering.image.gc.get_threshold", return_value=thresholds),
                patch("outshine.rendering.image.gc.set_threshold") as change,
                _scene_allocations(),
            ):
                pass
            change.assert_not_called()

    def test_render_stages_use_disjoint_elapsed_and_cpu_intervals(self):
        with (
            patch("outshine.rendering.image.perf_counter", side_effect=[12., 15., 20.]),
            patch("outshine.rendering.image.cpu_time", side_effect=[1., 3., 3.5]),
        ):
            stages = _RenderStages()
            stages.finish("prepare_view")
            stages.finish("draw")
        cpu = "thread_cpu_s" if hasattr(time, "thread_time") else "process_cpu_s"
        self.assertEqual(stages.values, {
            "prepare_view": {"elapsed_s": 3., cpu: 2.},
            "draw": {"elapsed_s": 5., cpu: .5},
        })

    def test_walk_uses_one_source_origin_across_both_backends(self):
        for backend in ("glsl", "blender"):
            with (
                self.subTest(backend=backend),
                patch("outshine.rendering.image.render_scene") as render,
            ):
                for offset in ((0.0, 0.0), (1.5, -2.0)):
                    camera = Camera(48.2, 16.4, 45, offset_east_north_m=offset)
                    render_png(camera, "walk.png", backend=backend)
                start, stop = (call.args[0] for call in render.call_args_list)
                self.assertNotIn("offset_east_north_m", start)
                self.assertEqual(stop.pop("offset_east_north_m"), [1.5, -2.0])
                self.assertEqual(start, stop)

    def test_camera_offset_requires_two_finite_coordinates_inside_the_window(self):
        for offset in (
            (0,),
            (float("nan"), 0),
            (0, -LOCAL_RADIUS_M),
            (LOCAL_RADIUS_M, 0),
        ):
            with (
                self.subTest(offset=offset),
                self.assertRaisesRegex(ValueError, "offset"),
            ):
                Camera(48.2, 16.4, 45, offset_east_north_m=offset)

    def test_blender_launch_releases_the_scene_used_for_sky_export(self):
        class SkyView:
            pass

        def prepare(_place, _config):
            nonlocal retained
            view = SkyView()
            view.owner = view
            retained = weakref.ref(view)
            return view

        def export(_context, view, _place, sky_dir):
            self.assertIs(view, retained())
            (sky_dir / "sky").touch()

        def launch(_expression, request, _binary):
            self.assertIsNone(retained())
            options = request[2]
            self.assertTrue((Path(options["sky_dir"]) / "sky").is_file())
            Path(options["output"]).touch()

        retained = None
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("outshine.world.scene.prepare_view", new=prepare),
            patch("outshine.rendering.image.gl_context", new=nullcontext),
            patch("outshine.rendering.glsl.export_sky", new=export),
            patch("outshine.rendering.image.blender_run", new=launch),
        ):
            output = Path(directory) / "view.png"
            for weather in ("clear", "overcast"):
                with self.subTest(weather=weather):
                    render_png(
                        Camera(48.2, 16.4, 45), output, weather=weather, engine="cycles"
                    )
                    self.assertTrue(output.is_file())
                    output.unlink()

    def test_blender_reuses_an_explicit_sky_without_preparing_the_world_twice(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sky = root / "sky"
            sky.mkdir()

            def launch(_expression, request, _binary):
                options = request[2]
                self.assertEqual(Path(options["sky_dir"]), sky.resolve())
                Path(options["output"]).touch()

            with (
                patch("outshine.world.scene.prepare_view") as prepare,
                patch("outshine.rendering.image.blender_run", new=launch),
            ):
                render_scene({}, {}, root / "view.png", sky_dir=sky, engine="cycles")
                prepare.assert_not_called()

    def test_glsl_preparation_sky_and_draw_share_one_context(self):
        from types import SimpleNamespace

        from outshine.geometry.segment_crossings import segment_grid
        from outshine.sources.elevation import terrarium_kernel

        ctx = SimpleNamespace(version_code=430)
        view = object()

        def prepare(place, config):
            self.assertIsNotNone(segment_grid.get())
            self.assertIsNotNone(terrarium_kernel.get())
            return view

        def draw(context, world, place, config, staging, **options):
            self.assertIs(context, ctx)
            self.assertIs(world, view)
            self.assertEqual(list(options["stages"].values), ["context_and_imports", "prepare_view"])
            self.assertIsNotNone(segment_grid.get())
            self.assertIsNotNone(terrarium_kernel.get())
            staging.touch()

        with (
            tempfile.TemporaryDirectory() as directory,
            patch("outshine.rendering.image.gl_context", return_value=nullcontext(ctx)) as create,
            patch("outshine.world.scene.prepare_view", side_effect=prepare),
            patch("outshine.rendering.glsl.export_sky") as sky,
            patch("outshine.rendering.glsl.render", side_effect=draw),
        ):
            render_scene({}, {"weather": "overcast"}, Path(directory) / "view.png", backend="glsl")
            create.assert_called_once_with()
            sky.assert_called_once()
            self.assertIs(sky.call_args.args[0], ctx)
        self.assertIsNone(segment_grid.get())
        self.assertIsNone(terrarium_kernel.get())

    def test_clear_glsl_night_gets_the_shared_sky_archive(self):
        place = {"latitude": 0, "longitude": 0, "weather": "clear"}
        config = {"utc": "2025-03-20T00:00:00Z"}
        self.assertTrue(_needs_sky_archive(place, config, "glsl"))
        self.assertFalse(
            _needs_sky_archive(place, config | {"airglow_scale": 0.0}, "glsl")
        )
        self.assertFalse(
            _needs_sky_archive(place, {"utc": "2025-03-20T12:00:00Z"}, "glsl")
        )

    def test_geographic_camera_does_not_require_catalog_pins(self):
        camera = Camera(
            -34.6037, -58.3816, 72, height_m=75, above_ground=False, exposure_ev=2.63
        )
        clock = datetime(2026, 1, 9, 18, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "view.png"
            with patch(
                "outshine.rendering.image.render_scene", return_value=output
            ) as render:
                self.assertEqual(
                    render_png(camera, output, backend="glsl", time=clock), output
                )
        place, config, destination = render.call_args.args
        self.assertEqual(place["latitude"], -34.6037)
        self.assertEqual(place["longitude"], -58.3816)
        self.assertEqual(place["absolute_eye_m"], 75)
        self.assertEqual(place["exposure_ev"], 2.63)
        self.assertEqual(config["utc"], clock.isoformat())
        self.assertEqual(config["source_snapshot"], "latest")
        self.assertNotIn("source_pins", config)
        self.assertEqual(render.call_args.kwargs["backend"], "glsl")
        self.assertEqual(destination, output)

    def test_geographic_camera_passes_atlas_to_both_reference_backends(self):
        camera = Camera(-2.44263704, 34.82496059, 65)
        for backend in ("glsl", "blender"):
            with (
                self.subTest(backend=backend),
                patch("outshine.rendering.image.render_scene") as render,
            ):
                render_png(
                    camera, "view.png", backend=backend, vegetation_atlas=Path("atlas")
                )
                self.assertEqual(
                    render.call_args.args[1]["vegetation_atlas"],
                    str(Path("atlas").resolve()),
                )

    def test_render_png_sends_explicit_cycles_device_to_blender(self):
        def receive(_expression, request, _binary):
            options = request[2]
            self.assertEqual(options["engine"], "cycles")
            self.assertEqual(options["cycles_device"], "cpu")
            Path(options["output"]).touch()

        camera = Camera(48.2, 16.4, 45)
        clock = datetime(2026, 6, 10, 12, tzinfo=UTC)
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("outshine.world.scene.prepare_view"),
            patch("outshine.rendering.image.gl_context", new=nullcontext),
            patch("outshine.rendering.glsl.export_sky"),
            patch("outshine.rendering.image.blender_run", side_effect=receive),
        ):
            output = Path(directory) / "view.png"
            self.assertEqual(
                render_png(camera, output, time=clock, engine="cycles", cycles_device="cpu"),
                output.resolve(),
            )
            self.assertTrue(output.is_file())

    def test_blender_launch_selects_the_platform_gpu_backend(self):
        for platform, backend, prefix in (
            ("darwin", "metal", ["nice", "-n", "5"]),
            ("linux", "vulkan", ["nice", "-n", "5"]),
            ("win32", "vulkan", []),
        ):
            if prefix and os.name != "posix":
                continue
            with (
                self.subTest(platform=platform),
                tempfile.TemporaryDirectory() as home,
                patch("outshine.rendering.image.Path.home", return_value=Path(home)),
                patch("outshine.rendering.image.sys.platform", platform),
                patch("os.getpriority", return_value=5, create=True),
                patch("outshine.rendering.image.subprocess.run") as run,
            ):
                if prefix:
                    import fcntl

                    def verify_lock(_command, **options):
                        (lock_path,) = (Path(home) / ".cache" / "outshine").glob(
                            "*.lock"
                        )
                        with lock_path.open("a") as contender:
                            self.assertEqual(
                                os.fstat(options["pass_fds"][0]).st_ino,
                                os.fstat(contender.fileno()).st_ino,
                            )
                            with self.assertRaises(BlockingIOError):
                                fcntl.flock(
                                    contender.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB
                                )

                    run.side_effect = verify_lock
                blender_run("pass", [], binary="blender")
                command = run.call_args.args[0]
                start = prefix + ["blender", "--gpu-backend", backend]
                self.assertEqual(command[: len(start)], start)
