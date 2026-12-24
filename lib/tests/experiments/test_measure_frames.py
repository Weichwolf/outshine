import json
import unittest
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from lib.experiments.render import measure_frames
from lib.experiments.render.measure_frames import compare, derived_bytes


def frame(*, revision="a", local=True, change=False, size=(1280, 720), heading=0, seed=1, street_sky=False):
    png = BytesIO()
    image = Image.new("RGB", size)
    if change:
        image.putpixel((0, 0), (1, 1, 1))
        image.putpixel((1, 0), (0, 0, 1))
    info = PngInfo()
    info.add_text("Outshine.Render", json.dumps({
        "place": {"heading_deg": heading},
        "config": {"seed": seed},
        "renderer": {"backend": "glsl", "device": "test", "street_sky": street_sky},
        "sources": {"receipts": [{
            "kind": "vector", "url": "tile", "sha256": revision,
            "origin": "existing-source-cache" if local else "download",
        }]},
    }))
    image.save(png, format="PNG", pnginfo=info)
    return png


class FrameMeasurement(unittest.TestCase):
    def test_vienna_benchmark_steps_move_on_the_same_support_and_preserve_catalog_pins(self):
        from lib.tests import render_places

        with TemporaryDirectory() as directory:
            for name, shift in (("AspernerSee-Bank", (0., -.55)), ("Hauptallee-Junction", (-.55, 0.))):
                args = ["render_places", "--backend", "glsl", "--place", name, "--place", name + "-Step"]
                with (
                    patch("sys.argv", [*args, "--baseline-cache", directory]),
                    patch.object(render_places, "render_scene") as render,
                ):
                    render_places.main()
                first, step = render.call_args_list
                origin, config = first.args[:2]
                moved = step.args[0]
                self.assertEqual(step.args[1], config)
                self.assertNotIn("source_pins", config)
                self.assertEqual(config["source_cache"], str(Path(directory).resolve()))
                for key in ("latitude", "longitude", "support", "heading_deg", "pitch_deg"):
                    self.assertEqual(moved[key], origin[key])
                for start, end, delta in zip(
                    origin["offset_east_north_m"], moved["offset_east_north_m"], shift, strict=True
                ):
                    self.assertAlmostEqual(end - start, delta)
            with patch("sys.argv", args), patch.object(render_places, "render_scene") as render:
                render_places.main()
            self.assertTrue(render.call_args.args[1]["source_pins"])

    def test_cache_size_counts_retained_products_by_layer_without_sources(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "source").write_bytes(b"input")
            self.assertEqual(derived_bytes(root), {})
            layer = root / "derived" / "meshes"
            (layer / "nested").mkdir(parents=True)
            (layer / "a").write_bytes(b"123")
            (layer / "nested" / "b").write_bytes(b"45")
            self.assertEqual(derived_bytes(root), {"meshes": 5})
            (layer / "a").unlink()
            self.assertEqual(derived_bytes(root), {"meshes": 2})

    def test_repeated_walks_keep_one_slow_frame_even_when_the_median_passes(self):
        from outshine.sources.tiles import tile_cache_path

        caches = []

        def export(command, check):
            reference, cache, output = command[-3:]
            caches.append(cache)
            output.write_bytes(reference.read_bytes())

        times = [58., 25., 24., 60., 24., 26., 56., 23., 25.]
        ticks = [t for elapsed in times for t in (0., elapsed)]
        with TemporaryDirectory() as directory, redirect_stdout(StringIO()) as log:
            root = Path(directory)
            tile = tile_cache_path("vector", "tile", root)
            tile.parent.mkdir()
            tile.touch()
            first, step = root / "first.png", root / "step.png"
            first.write_bytes(frame().getvalue())
            step.write_bytes(frame(heading=1).getvalue())
            with (
                patch.object(measure_frames, "BUILD", root),
                patch.object(measure_frames, "OUTPUT", root),
                patch.object(measure_frames.subprocess, "run", export),
                patch.object(measure_frames, "perf_counter", side_effect=ticks),
            ):
                self.assertFalse(measure_frames.measure(first, step, root, runs=3))
        self.assertEqual(len(set(caches)), 3)
        self.assertEqual(caches, [root for root in caches[::3] for _ in range(3)])
        report = json.loads(log.getvalue().splitlines()[-1])
        self.assertFalse(report["passed"])
        self.assertEqual(report["min_median_max_s"], {
            "fresh": [56., 58., 60.], "step": [23., 24., 25.], "return": [24., 25., 26.],
        })

    def test_each_frame_must_finish_strictly_before_limit(self):
        self.assertTrue(compare(frame(), frame(), 59.999)["under_limit"])
        self.assertFalse(compare(frame(), frame(), 60.)["under_limit"])

    def test_changed_sources_are_incomparable_even_with_identical_pixels(self):
        result = compare(frame(), frame(revision="b"), 30.)
        self.assertFalse(result["matched_inputs"])
        self.assertIsNone(result["changed_pixels"])
        self.assertFalse(compare(frame(), frame(local=False), 30.)["local"])

    def test_same_tiles_and_pixels_require_the_same_camera_and_settings(self):
        for change in ({"heading": 90}, {"seed": 2}, {"street_sky": True}):
            with self.subTest(change=change):
                result = compare(frame(), frame(**change), 30.)
                self.assertFalse(result["matched_inputs"])
                self.assertIsNone(result["changed_pixels"])

    def test_count_changed_pixels_once_across_channels(self):
        self.assertEqual(compare(frame(), frame(), 30.)["changed_pixels"], 0)
        self.assertEqual(compare(frame(), frame(change=True), 30.)["changed_pixels"], 2)

    def test_reject_reduced_resolution(self):
        with self.assertRaises(ValueError):
            compare(frame(), frame(size=(640, 360)), 30.)
