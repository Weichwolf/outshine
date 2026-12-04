import gzip
from hashlib import sha256
from io import BytesIO
from json import dumps
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
from affine import Affine
from outshine.sources.contour_elevation import interpolate_contours
from outshine.sources.raster import pinned_raster_window
from outshine.sources.raster_elevation import RasterElevationDetail
from outshine.sources.terrain_tile_package import display_terrain_window
from PIL import Image
from rasterio.io import MemoryFile


class TerrainRasterTest(TestCase):
    def test_gda94_native_cells_keep_metric_feather_distances(self):
        transform = Affine(5.5063478186e-05, 0, 146.30, 0, -5.1601232528e-05, -39.02)
        samples = np.full((8, 8), 12, dtype="<f4").tobytes()
        with TemporaryDirectory() as cache:
            snapshot = Path(cache) / "elevation.gz"
            snapshot.write_bytes(gzip.compress(samples))
            elevation = {
                "url": "https://example.org/terrain.tif",
                "sha256": sha256(samples).hexdigest(), "crs": 4283,
                "window": [0, 0, 8, 8], "transform": tuple(transform)[:6],
                "window_snapshot": str(snapshot),
            }
            detail = RasterElevationDetail(
                {"elevation": elevation, "zoom": 16, "feather_m": 10}, cache,
            )
        np.testing.assert_allclose(detail.spacing, [5.73, 4.77], atol=0.01)
        pixels = np.array([[4, 4], [4, 0.5]])
        np.testing.assert_array_equal(detail.elevation.sample(pixels), [12, 12])
        interior, edge = detail._weight(pixels)
        self.assertEqual(interior, 1)
        t = 0.5 * detail.spacing[1] / detail.feather_m
        self.assertAlmostEqual(edge, t * t * (3 - 2 * t))

    def test_zipped_native_windows_interpolate_across_their_shared_edge(self):
        transform = Affine(1, 0, 434000, 0, -1, 5646004)
        windows, downloads = [], {}
        for row in (4, 0):
            affine = transform @ Affine.translation(0, row)
            heights = np.broadcast_to(np.arange(row, row + 4, dtype="<f4")[:, None], (4, 6))
            url = f"https://example.org/{row}.zip"
            with MemoryFile() as memory:
                with memory.open(
                    driver="GTiff", width=6, height=4, count=1, dtype="float32",
                    crs=25833, transform=affine,
                ) as dataset:
                    dataset.write(heights, 1)
                buffer = BytesIO()
                with ZipFile(buffer, "w") as package:
                    package.writestr("terrain.tif", memory.read())
                downloads[url] = buffer.getvalue()
            windows.append({
                "url": url, "archive_member": "terrain.tif",
                "sha256": sha256(heights.tobytes()).hexdigest(),
                "window": [0, 0, 6, 4], "transform": tuple(affine)[:6], "crs": 25833,
            })
        recipe = {"elevation": {"windows": windows}, "zoom": 17, "feather_m": 2}
        pins = {window["url"]: window["sha256"] for window in windows}
        with (
            TemporaryDirectory() as cache,
            patch("outshine.sources.raster.urlopen",
                  side_effect=lambda request, **_: BytesIO(downloads[request.full_url])),
        ):
            detail = RasterElevationDetail(recipe, cache, pins=pins)
            with self.assertRaisesRegex(ValueError, "must match the capture source pins"):
                RasterElevationDetail(recipe, cache, pins={windows[0]["url"]: windows[0]["sha256"]})
            for window in windows:
                payload = Path(cache) / "surveys" / window["sha256"]
                snapshot = payload.with_suffix(".gz")
                snapshot.write_bytes(gzip.compress(payload.read_bytes()))
                window["window_snapshot"] = str(snapshot)
            with TemporaryDirectory() as empty, patch("outshine.sources.raster.urlopen") as network:
                frozen = RasterElevationDetail(recipe, empty, pins=pins)
                network.assert_not_called()
        self.assertEqual(detail.elevation.affine, transform)
        self.assertEqual(detail.elevation.shape, (8, 6))
        np.testing.assert_array_equal(detail.elevation.values, frozen.elevation.values)
        pixels = np.array([[3.75, 4, 4.25], [3, 3, 3]])
        np.testing.assert_allclose(detail.elevation.sample(pixels), [3.25, 3.5, 3.75])
        np.testing.assert_allclose(detail._weight(pixels), 1)

    def test_calibrated_terrain_cache_retains_opaque_black_and_masks_empty_tiles(self):
        buffer = BytesIO()
        pixels = np.zeros((256, 256, 4), dtype=np.uint8)
        pixels[0, :2] = [[0, 0, 0, 255], [4, 4, 4, 255]]
        Image.fromarray(pixels).save(buffer, format="PNG")
        encoded = buffer.getvalue()
        index = bytearray(64 + 4 * 8)
        index[80:88] = ((len(encoded) << 40) | len(index)).to_bytes(8, "little")
        metadata = {
            "tileInfo": {
                "rows": 256,
                "cols": 256,
                "spatialReference": {"latestWkid": 3857},
                "origin": {"x": 0, "y": 8192},
                "lods": [{"level": 18, "resolution": 1.0}],
            },
            "storageInfo": {
                "packetSize": 2,
                "storageFormat": "esriMapCacheStorageModeCompactV2",
            },
        }
        archive = BytesIO()
        with ZipFile(archive, "w") as package:
            package.writestr("root.json", dumps(metadata))
            package.writestr("tile/L18/R0000C0000.bundle", bytes(index) + encoded)
        payload = archive.getvalue()
        recipe = {
            "url": "https://example.org/terrain.tpkx",
            "sha256": sha256(payload).hexdigest(),
            "crs": 3857,
            "cache_zoom": 18,
            "window": [0, 255, 2, 2],
            "height_calibration_m": [1.0, 1.25],
            "smooth_m": 0.1,
        }
        with (
            TemporaryDirectory() as cache,
            patch("outshine.sources.tiles.urlopen", return_value=BytesIO(payload)),
        ):
            heights, affine, crs = display_terrain_window(recipe, cache)
            extended, _, _ = display_terrain_window(
                recipe | {"low_edge_m": [1.0, 2.0]},
                cache,
            )
        self.assertEqual(crs.to_epsg(), 3857)
        self.assertEqual(affine, Affine(1, 0, 0, 0, -1, 8192 - 255))
        np.testing.assert_array_equal(heights, [[np.nan, np.nan], [1, 6]])
        np.testing.assert_array_equal(extended, [[1, np.nan], [1, 6]])

    def test_contour_grid_interpolates_inside_coverage_and_masks_wide_gaps(self):
        xy = np.array([[0, 0], [10, 0], [0, -10], [10, -10]])
        values = np.c_[xy, 90 + xy @ [1, 2]]
        grid = interpolate_contours(values, 0, 0, 5, 5, 2, 4)
        self.assertAlmostEqual(grid[0, 0], 89.0)
        self.assertAlmostEqual(grid[-1, -1], 81.0)
        self.assertTrue(np.isnan(grid[2, 2]))

    def test_bounded_geotiff_download_pins_native_samples_and_grid(self):
        transform = Affine(5, 0, 16000000, 0, -5, -3900000)
        source = np.arange(16, dtype="f4").reshape(4, 4)
        source[1, 2] = -9999
        with MemoryFile() as file:
            with file.open(
                driver="GTiff",
                width=4,
                height=4,
                count=1,
                dtype="float32",
                crs=3857,
                transform=transform,
                nodata=-9999,
            ) as raster:
                raster.write(source, 1)
            payload = file.read()

        expected = source[1:3, 1:3].copy()
        expected[0, 1] = np.nan
        window_transform = transform @ Affine.translation(1, 1)
        recipe = {
            "download": True,
            "url": "https://example.org/elevation.tiff",
            "sha256": sha256(expected.astype("<f4").tobytes()).hexdigest(),
            "crs": 3857,
            "window": [1, 1, 2, 2],
            "transform": tuple(window_transform)[:6],
        }
        with TemporaryDirectory() as cache:
            with patch(
                "outshine.sources.raster.urlopen", return_value=BytesIO(payload)
            ) as download:
                values, affine, crs = pinned_raster_window(recipe, cache)
                download.assert_called_once()
            with patch("outshine.sources.raster.urlopen") as download:
                cached, _, _ = pinned_raster_window(recipe, cache)
                download.assert_not_called()
        self.assertEqual(affine, window_transform)
        self.assertEqual(crs.to_epsg(), 3857)
        np.testing.assert_array_equal(values, expected)
        np.testing.assert_array_equal(cached, expected)

        changed = recipe | {"transform": tuple(transform)[:6]}
        with (
            TemporaryDirectory() as cache,
            patch("outshine.sources.raster.urlopen", return_value=BytesIO(payload)),
            self.assertRaisesRegex(ValueError, "pinned raster grid changed"),
        ):
            pinned_raster_window(changed, cache)
