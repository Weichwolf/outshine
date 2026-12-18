"""Tile-local canopy reuse across moving cameras."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.canopy_light import CanopyLight
from outshine.vegetation.ground_cover import GroundCoverPlan
from outshine.vegetation.plant_sites import tile_sites
from outshine.vegetation.woodland_placement import woodland_stem_filter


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

    def test_ground_light_reuses_only_matching_stands_and_receivers(self):
        roots = np.array([[0., 0.], [8., 2.]])
        points = np.array([[0., 1.], [5., 3.], [12., 6.]])

        def light(*, height=9., depth=1.8, cache=self.cache):
            return CanopyLight(((roots, 3., height, depth),), cache=cache)

        expected = light(cache=None)(points)
        original = light()
        np.testing.assert_array_equal(original(points), expected)
        with patch.object(CanopyLight, "_transmission", side_effect=AssertionError):
            np.testing.assert_array_equal(light()(points.copy()), expected)
        (slot,) = self.cache.iterdir()
        slot.write_bytes(b"incomplete")
        np.testing.assert_array_equal(light()(points), expected)
        np.testing.assert_array_equal(light()(points[::-1]), expected[::-1])
        for change in ({"height": 5.}, {"depth": 0.9}):
            refreshed = light(**change)(points)
            np.testing.assert_array_equal(refreshed, light(cache=None, **change)(points))
            self.assertFalse(np.array_equal(refreshed, expected))
        roots[0, 0] += 2.
        np.testing.assert_array_equal(light()(points), light(cache=None)(points))
        np.testing.assert_array_equal(original(points), expected)

    def test_stem_mask_reuses_only_matching_candidates_and_clearance_rules(self):
        woods = shapely.box(-40, -40, 40, 40)
        path = shapely.LineString([(-20, 0), (20, 0)])
        house = shapely.box(-10, 8, 10, 12)
        opening = shapely.box(5, 15, 10, 20)
        xy = np.array([[0., 0.], [0., 2.], [0., 4.8], [0., 10.], [6., 18.]])

        def choose(*, points=xy, width=1., kind="path", structure=None, footprint=house, gap=opening):
            features = [
                ("transportation", path, {"width": width, "class": kind, "brunnel": structure}),
                ("building", footprint, {}),
            ]
            return woodland_stem_filter(woods, features, gap, cache=self.cache)(points)

        mask = [False, True, True, False, False]
        np.testing.assert_array_equal(choose(), mask)
        with patch("outshine.vegetation.woodland_placement.shapely.STRtree", side_effect=AssertionError):
            np.testing.assert_array_equal(choose(points=xy.copy()), mask)
        (slot,) = self.cache.iterdir()
        slot.write_bytes(slot.read_bytes()[:40])
        np.testing.assert_array_equal(choose(), mask)
        np.testing.assert_array_equal(choose(points=xy[::-1]), mask[::-1])
        self.assertFalse(choose(width=10.)[2])
        self.assertFalse(choose(kind="minor")[1])
        self.assertTrue(choose(structure="tunnel")[0])
        self.assertTrue(choose(footprint=shapely.box(-10, 22, 10, 25))[3])
        self.assertTrue(choose(gap=None)[4])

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
