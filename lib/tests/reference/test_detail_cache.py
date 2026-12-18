"""Persistence of deterministic material tiles between renderer processes."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np
from outshine.materials import ground_detail
from outshine.materials.detail_cache import material_tile, material_tiles


class MaterialTileTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_crowns_of_different_radii_overlap_across_tile_seams(self):
        from outshine.materials.canopy_material import CANOPY_TILE_M, bake_canopy
        from scipy.ndimage import gaussian_filter

        size = 128
        centres = np.array([[0.2, 0.4], [127.8, 0.1], [64.5, 64.5]])
        radius = np.array([3.8, 8.0, 6.0])
        aspect = np.array([0.78, 0.95, 0.80])
        angle = np.array([0.9, 0.0, 1.1])
        height = np.array([0.9, 0.7, 0.75])
        rng = Mock()
        rng.uniform.side_effect = [centres, aspect, angle, height]
        rng.random.return_value = np.zeros(len(centres))
        rng.lognormal.return_value = radius
        _, _, relief, _ = bake_canopy(rng, size, lambda _: np.zeros((size, size)))

        # An independent full-tile evaluation uses the nearest periodic image.
        rows, cols = np.indices((size, size)) + 0.5
        expected = np.zeros((size, size), dtype=np.float32)
        for (y, x), r, a, yaw, h in zip(centres, radius, aspect, angle, height, strict=True):
            dx = (cols - x + size / 2) % size - size / 2
            dy = (rows - y + size / 2) % size - size / 2
            c, s = np.cos(yaw), np.sin(yaw)
            distance = (c * dx + s * dy) ** 2 + ((c * dy - s * dx) / a) ** 2
            weight = np.maximum(0, 1 - distance / (r * size / CANOPY_TILE_M) ** 2)
            np.maximum(expected, h * weight**2 * (3 - 2 * weight), out=expected)
        blurred = gaussian_filter(expected, 0.60, mode="wrap")
        np.testing.assert_allclose(relief, 0.46 * (blurred - blurred.mean()), atol=1e-7)

    def test_regular_and_reduced_tiles_replay_after_process_cache_clear(self):
        lookup = ground_detail.ground_detail
        self.addCleanup(lookup.cache_clear)
        lookup.cache_clear()
        with material_tiles(self.root):
            expected = {name: lookup(name) for name in ("asphalt", "pavement paint", "leaf")}
        lookup.cache_clear()
        with material_tiles(self.root), patch.object(ground_detail, "_bake_detail", side_effect=AssertionError):
            for name, pixels in expected.items():
                np.testing.assert_array_equal(lookup(name), pixels, strict=True)

    def test_recipe_change_corruption_and_nested_scope_rebuild(self):
        pixels = np.arange(64, dtype="f4").reshape(4, 4, 4)
        bake = Mock(return_value=pixels)

        def load():
            np.testing.assert_array_equal(material_tile("stone", 4, bake), pixels, strict=True)

        with material_tiles(self.root):
            load()
            with material_tiles(None):
                load()
            load()
            self.assertEqual(bake.call_count, 2)
            path, = self.root.rglob("*.npz")
            path.write_bytes(path.read_bytes()[:50])
            load()
            self.assertEqual(bake.call_count, 3)
            np.savez(path, key=path.stem, pixels=pixels[:1])
            load()
            self.assertEqual(bake.call_count, 4)
            with patch("outshine.materials.detail_cache._recipes", return_value="revised"):
                load()
                load()
            self.assertEqual(bake.call_count, 5)
