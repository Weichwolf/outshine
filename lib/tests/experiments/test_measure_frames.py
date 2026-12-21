import json
import unittest
from io import BytesIO

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from lib.experiments.render.measure_frames import compare


def frame(*, revision="a", local=True, change=False, size=(1280, 720)):
    png = BytesIO()
    image = Image.new("RGB", size)
    if change:
        image.putpixel((0, 0), (1, 1, 1))
        image.putpixel((1, 0), (0, 0, 1))
    info = PngInfo()
    info.add_text("Outshine.Render", json.dumps({
        "renderer": {"backend": "glsl", "device": "test"},
        "sources": {"receipts": [{
            "kind": "vector", "url": "tile", "sha256": revision,
            "origin": "existing-source-cache" if local else "download",
        }]},
    }))
    image.save(png, format="PNG", pnginfo=info)
    return png


class FrameMeasurement(unittest.TestCase):
    def test_each_frame_must_finish_strictly_before_limit(self):
        self.assertTrue(compare(frame(), frame(), 59.999)["under_limit"])
        self.assertFalse(compare(frame(), frame(), 60.)["under_limit"])

    def test_changed_sources_are_incomparable_even_with_identical_pixels(self):
        result = compare(frame(), frame(revision="b"), 30.)
        self.assertFalse(result["matched_inputs"])
        self.assertIsNone(result["changed_pixels"])
        self.assertFalse(compare(frame(), frame(local=False), 30.)["local"])

    def test_count_changed_pixels_once_across_channels(self):
        self.assertEqual(compare(frame(), frame(), 30.)["changed_pixels"], 0)
        self.assertEqual(compare(frame(), frame(change=True), 30.)["changed_pixels"], 2)

    def test_reject_reduced_resolution(self):
        with self.assertRaises(ValueError):
            compare(frame(), frame(size=(640, 360)), 30.)
