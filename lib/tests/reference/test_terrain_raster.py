from hashlib import sha256
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from affine import Affine
from outshine.sources.raster import pinned_raster_window
from rasterio.io import MemoryFile


class TerrainRasterTest(TestCase):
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
