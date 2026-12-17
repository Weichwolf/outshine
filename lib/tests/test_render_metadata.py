import json
import struct
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import numpy as np
from outshine.rendering.render_metadata import (
    PNG_KEYWORD,
    read_linear_parameters,
    record_render,
    render_parameters,
    write_png_parameters,
)
from outshine.sources.coverage import SourceCoverage
from PIL import Image
from PIL.PngImagePlugin import PngInfo


def without_render_metadata(payload):
    chunks = [payload[:8]]
    start = 8
    while start < len(payload):
        length, kind = struct.unpack_from(">I4s", payload, start)
        end = start + 12 + length
        name = payload[start + 8 : end - 4].partition(b"\0")[0]
        if kind != b"iTXt" or name != PNG_KEYWORD.encode("ascii"):
            chunks.append(payload[start:end])
        start = end
    return b"".join(chunks)


class RenderMetadataTest(TestCase):
    def test_stamps_unicode_and_replaces_metadata_without_reencoding(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "view.png"
            original_text = PngInfo()
            original_text.add_text("Comment", "retained")
            pixels = np.array([[0, 300, 65535]], dtype="uint16")
            Image.fromarray(pixels).save(path, pnginfo=original_text)
            original = path.read_bytes()
            write_png_parameters(path, {"weather": "klar"})
            write_png_parameters(path, {"place": "Grüne Au"})
            with Image.open(path) as image:
                self.assertEqual(image.text["Comment"], "retained")
                self.assertEqual(
                    json.loads(image.text[PNG_KEYWORD]),
                    {
                        "place": "Grüne Au",
                        "image": {"width": 3, "height": 1, "bit_depth": 16},
                    },
                )
                np.testing.assert_array_equal(image, pixels)
            self.assertEqual(without_render_metadata(path.read_bytes()), original)
            self.assertEqual(path.read_bytes().count(PNG_KEYWORD.encode("ascii")), 1)

    def test_linear_receipts_bind_parameters_to_frame_bytes(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "view.npy"
            np.save(path, np.zeros((1, 1, 3), dtype="f4"))
            with path.open("rb") as frame:
                self.assertIsNone(read_linear_parameters(path, frame))
            record_render(path, {"seed": 2083}, linear=True)
            with path.open("rb") as frame:
                self.assertEqual(read_linear_parameters(path, frame), {"seed": 2083})
                self.assertEqual(frame.tell(), 0)
            np.save(path, np.ones((1, 1, 3), dtype="f4"))
            with (
                path.open("rb") as frame,
                self.assertRaisesRegex(ValueError, "do not match"),
            ):
                read_linear_parameters(path, frame)

    def test_records_placed_camera_and_resolved_sources(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "atlas.json").write_text("{}")
            sky = root / "sky.npz"
            sky.write_bytes(b"sky")
            world = SimpleNamespace(
                canopy_seed=2083,
                utc=datetime(2026, 12, 2, 10, tzinfo=UTC),
                source_coverage=SourceCoverage.collect(
                    "resolved",
                    [{"tile": [14, 1, 2], "sha256": "a" * 64}],
                ),
                eye=np.array([20.0, -10.0, 5.0]),
                source=SimpleNamespace(
                    lat=20.0,
                    lon=30.0,
                    metres=(100_000.0, 100_000.0),
                    source_level_overlaps=(
                        {
                            "tile": (14, 1, 2),
                            "sources_by_level": ((-1, (7,)), (0, (8,)), (1, (9,))),
                        },
                    ),
                ),
                frame=SimpleNamespace(datum=100.0),
                support="forest floor",
                fov=48.0,
                clip_near_m=0.0075,
                exposure_ev=0.25,
                sun=np.array([0., 0.8, 0.6]),
                weather="clear",
                weather_state=None,
                regional_terrain_projection=SimpleNamespace(
                    eye=np.array([0.0, 0.0, 4.0]),
                    basis=np.eye(3),
                    focal=900.0,
                ),
            )
            place = {"id": "test", "heading_deg": 270, "pitch_deg": -10}
            parameters = render_parameters(
                world,
                place,
                {
                    "vegetation_atlas": root,
                    "source_cache": "/tmp/cache",
                    "source_snapshot": "latest",
                },
                renderer={"backend": "glsl"},
                sky_path=sky,
            )
            path = root / "view.png"
            Image.new("RGB", (1, 1)).save(path)
            record_render(path, parameters, linear=False)
            with Image.open(path) as image:
                decoded = json.loads(image.text[PNG_KEYWORD])
            self.assertEqual(decoded["place"], place)
            self.assertEqual(decoded["config"], {"source_snapshot": "latest"})
            self.assertIs(decoded["resolved"]["natural_terrain_relief"], True)
            self.assertIs(decoded["resolved"]["regional_ground_transitions"], True)
            self.assertEqual(decoded["resolved"]["camera"]["absolute_eye_m"], 105)
            self.assertEqual(decoded["resolved"]["camera"]["sun_up"], 0.6)
            self.assertEqual(decoded["resolved"]["camera"]["clip_near_m"], 0.0075)
            self.assertAlmostEqual(decoded["resolved"]["camera"]["latitude"], 19.9999)
            self.assertAlmostEqual(decoded["resolved"]["camera"]["longitude"], 30.0002)
            self.assertEqual(
                decoded["resolved"]["regional_terrain_camera"],
                {
                    "eye_m": [0.0, 0.0, 4.0],
                    "look_enu": [0.0, 0.0, 1.0],
                    "focal_pixels": 900.0,
                },
            )
            self.assertEqual(decoded["sources"]["snapshot"], "resolved")
            self.assertEqual(decoded["sources"]["receipts"][0]["tile"], [14, 1, 2])
            (overlap,) = decoded["sources"]["source_level_overlaps"]
            self.assertEqual(
                overlap["sources_by_level"], [[-1, [7]], [0, [8]], [1, [9]]]
            )
            self.assertEqual(
                decoded["sources"]["vegetation_atlas"]["name"], "atlas.json"
            )
