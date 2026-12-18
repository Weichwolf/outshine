"""Tile-local canopy reuse across moving cameras."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.canopy_light import CanopyLight, StandGroundLight
from outshine.vegetation.ground_cover import GroundCoverPlan
from outshine.vegetation.open_ground import (
    OpenGroundHabitat,
    OpenGroundSample,
    sample_ground_field,
)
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

    def ground_habitat(self, *, height_id="a", detail=None, climate_id="a", root_x=0., **options):
        source = SimpleNamespace(
            lon=0., lat=0., metres=np.array([111319.49, 111132.]), cover_cache=self.cache, datum=10.,
        )
        elevation = SimpleNamespace(detail=detail, receipts={(1, 0, 0): {"sha256": height_id}})
        trees = CanopyLight(((np.array([[root_x, 0.]]), 3., 9., 1.8),), cache=self.cache)
        light = StandGroundLight(trees, shapely.box(-500, -500, 500, 500), lambda xy: np.ones(len(xy)), .5)
        params = {
            "source": source, "height_at": None, "water": shapely.Polygon(), "seed": 5,
            "season_month": 6., "climate": SimpleNamespace(digest=climate_id, surface_digest="b"),
            "canopy_light": light, "inland_water": shapely.Polygon(), "field_elevation": elevation,
            "substrate": SimpleNamespace(seed=5, elevation=elevation),
        }
        return OpenGroundHabitat(**(params | options))

    def test_ground_fields_replay_all_channels_only_at_matching_samples(self):
        xy = np.array([[0., 0.], [5., 6.], [7., 2.]])
        values = np.arange(30.).reshape(10, 3)
        for mix in (None, np.eye(3)):
            habitat = self.ground_habitat(seed=5 if mix is None else 6)
            sample = OpenGroundSample(*values[:6], mix, values[6:8].T, *values[8:])
            with patch.object(OpenGroundHabitat, "sample", return_value=sample) as draw:
                first = sample_ground_field(habitat, xy)
                second = sample_ground_field(habitat, xy.copy())
                self.assertEqual(draw.call_count, 1)
                sample_ground_field(habitat, xy[::-1])
                self.assertEqual(draw.call_count, 2)
            for expected, built, loaded in zip(sample, first, second, strict=True):
                if expected is None:
                    self.assertIsNone(built)
                    self.assertIsNone(loaded)
                else:
                    np.testing.assert_array_equal(expected, built, strict=True)
                    np.testing.assert_array_equal(expected, loaded, strict=True)

    def test_ground_fields_track_world_inputs_and_skip_custom_callbacks(self):
        key = self.ground_habitat().field_key
        self.assertIsNotNone(key)
        self.assertEqual(self.ground_habitat().field_key, key)
        for change in (
            {"height_id": "b"}, {"climate_id": "b"}, {"season_month": 7.}, {"snow_depth_m": .1},
            {"water": shapely.box(0., 0., 5., 5.)}, {"inland_water": shapely.box(0., 1., 5., 5.)},
            {"root_x": 3.}, {"seed": 6},
        ):
            with self.subTest(change=change):
                self.assertNotEqual(key, self.ground_habitat(**change).field_key)
        for change in (
            {"detail": object()}, {"woodland_herb_exclusion": lambda xy: True},
            {"field_elevation": None}, {"canopy_light": None},
        ):
            self.assertIsNone(self.ground_habitat(**change).field_key)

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
