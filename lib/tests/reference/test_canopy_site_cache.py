"""Tile-local canopy reuse across moving cameras."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.vegetation.ground_cover import GroundCoverPlan
from outshine.vegetation.plant_sites import tile_sites


class CanopySiteCacheTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name)

    def draw(self, *, cache=None, seed=23, lon=0.00275, radius=450, density=0.002):
        source = SimpleNamespace(
            lon=lon, lat=-0.00275, metres=np.array([111319.49, 111132.0])
        )
        batches = tile_sites(
            source,
            np.zeros(2),
            radius,
            seed,
            tiles=[(16, 32768, 32768)],
            density=density,
            cell_size=16,
            cache=cache,
        )
        return np.concatenate([np.column_stack(pair) for pair in batches])

    def test_moving_camera_reprojects_and_clips_reused_tile(self):
        first = self.draw(cache=self.cache)
        view = {"lon": 0.003, "radius": 350}
        expected = self.draw(**view)
        self.assertGreater(len(first), len(expected))
        with patch.object(GroundCoverPlan, "sites", side_effect=AssertionError):
            actual = self.draw(cache=self.cache, **view)
        np.testing.assert_array_equal(expected, actual)

    def test_recipe_changes_and_truncation_rebuild_one_slot(self):
        for options in ({}, {"seed": 8}, {"seed": 8, "density": 0.004}):
            np.testing.assert_array_equal(
                self.draw(cache=self.cache, **options), self.draw(**options)
            )
        (slot,) = self.cache.iterdir()
        slot.write_bytes(slot.read_bytes()[:100])
        np.testing.assert_array_equal(self.draw(cache=self.cache), self.draw())
        with patch.object(GroundCoverPlan, "sites", side_effect=AssertionError):
            self.draw(cache=self.cache)

    def test_partial_and_oversized_tiles_render_without_persistence(self):
        self.draw(cache=self.cache, radius=125)
        with patch("outshine.vegetation.site_cache._SLOT_BYTES", 64):
            np.testing.assert_array_equal(self.draw(cache=self.cache), self.draw())
        self.assertEqual(list(self.cache.iterdir()), [])
