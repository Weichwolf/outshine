import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from affine import Affine
from outshine.vegetation.cliff_heath import CliffHeath, mainland_heath
from outshine.vegetation.coastal_scrub import (
    SCRUB_BATCH,
    ScrubSites,
    coastal_scrub_sites,
    coastal_woodland_stand,
    scrub_geometry,
    scrub_patch,
)
from outshine.vegetation.fractional_cover import CoverFractions, sample_cover_fractions
from pyproj import Transformer


class CoastalScrubTest(unittest.TestCase):
    def test_cliff_heath_uses_mainland_contacts_and_leaves_open_ground(self):
        ocean = shapely.box(-150, -200, 0, 200)
        stack = shapely.box(-70, -12, -50, 12)
        water = SimpleNamespace(water_class="ocean", footprint=ocean.difference(stack))
        mapped = shapely.box(-120, -120, 420, 120)
        footprint, shore = mainland_heath(mapped, [water])
        self.assertFalse(footprint.intersects(stack))
        self.assertTrue(footprint.covers(shapely.Point(50, 0)))
        self.assertFalse(footprint.covers(shapely.Point(400, 0)))
        source = SimpleNamespace(lon=114.1, lat=-27.83, metres=np.array([98_000, 111_000]))
        dem = SimpleNamespace(sample_with_zoom=lambda lat, lon, **_: (np.full_like(lon, 60), None))
        heath = CliffHeath.from_scene(
            source, footprint, shore, 2228, features=(),
            exclusion=shapely.box(47, -4, 52, 4), fractions=(), dem=dem,
        )
        self.assertFalse(heath.footprint.covers(shapely.Point(50, 0)))
        amounts, mixtures = heath.field(np.array([[14, 10], [70, 10], [319, 10]]))
        self.assertGreater(amounts[1], amounts[2])
        self.assertGreater(mixtures[0, 1], mixtures[2, 1])
        np.testing.assert_allclose(mixtures.sum(axis=1), 1)

    def test_fractional_cover_suppresses_scrub_on_bare_ground_and_fades_into_fallback(self):
        source = SimpleNamespace(lon=0.0, lat=0.0, metres=np.ones(2))
        window = CoverFractions(
            Transformer.from_crs(4326, 4326, always_xy=True),
            Affine.identity(),
            np.array([[[170, 5, 0]], [[22, 202, 0]], [[255, 255, 0]]], dtype=np.uint8),
        )
        sites = np.array(((0.5, 0.5), (1.5, 0.5), (2.0, 0.5), (2.5, 0.5)))
        green, bare, confidence = sample_cover_fractions(source, sites, (window,))
        np.testing.assert_allclose(confidence, (1, 1, 0.5, 0))
        self.assertAlmostEqual(float(green[0]), 170 / 255)
        self.assertAlmostEqual(float(bare[2]), 202 / 255)
        previous = scrub_patch(source, sites, 2228)
        updated = scrub_patch(source, sites, 2228, (window,))
        self.assertGreater(updated[0], previous[0])
        self.assertLess(updated[1], 0.3 * previous[1])
        self.assertEqual(updated[3], previous[3])

    def test_sparse_coastal_woodland_keeps_anchors_and_reduces_crown_height(self):
        xy = np.array(((1, 1), (2, 1), (11, 1), (12, 1), (20, 4)))
        marks = np.array((
            (0.1, 0.01, 1.90), (0.2, 0.005, 1.50),
            (0.3, 0.01, 1.90), (0.4, 0.003, 1.50),
            (0.5, 0.005, 1.90),
        ))
        areas = {"vic-evc-2": shapely.box(0, 0, 4, 3), "vic-evc-72": shapely.box(10, 0, 14, 3)}
        kept, values = coastal_woodland_stand((xy, marks), areas)
        np.testing.assert_array_equal(kept, xy[[1, 3, 4]])
        np.testing.assert_array_equal(values[:, :2], marks[[1, 3, 4], :2])
        self.assertLess(values[1, 2], values[0, 2])
        self.assertLess(values[0, 2], 1.0)
        self.assertEqual(values[2, 2], 1.90)
        self.assertEqual(marks[1, 2], 1.50)

    def test_remote_scrub_keeps_a_reflectance_footprint_without_instances(self):
        source = SimpleNamespace(lon=0.0, lat=0.0, metres=np.array((111319.49, 111132.0)))
        area = shapely.box(2400, 0, 2510, 90)
        water = shapely.box(2400, 0, 2510, 16)
        sites = coastal_scrub_sites(
            source, {"vic-evc-5": area}, np.zeros(2), 2228,
            receipts=(), features=(), exclusion=water,
        )
        self.assertEqual(sites.xy.shape, (0, 2))
        self.assertTrue(sites.footprint.covers(shapely.Point(2450, 60)))
        self.assertFalse(sites.footprint.intersects(water))

    def test_fitted_support_and_exclusive_tile_ownership(self):
        xy = np.array(((-1, 1), (0, 1), (1, 1), (3, 1)))
        marks = np.repeat([[0.2, 0.3, 0.5]], len(xy), axis=0)
        footprint = shapely.box(-2, 0, 4, 2)
        sites = ScrubSites(xy, marks, np.ones(len(xy)), footprint)
        triangles = np.array(((0, 1, 2), (0, 2, 3)))
        sloped = np.array(((-2, 0, 2), (2, 0, 6), (2, 2, 6), (-2, 2, 2)))
        road = np.array(((2, 0, 6), (4, 0, 8), (4, 2, 8), (2, 2, 6)))
        supports = [("regional wood", sloped, triangles), ("road", road, triangles)]
        left = tuple(sites.rooted(supports, (-2, 0, 0, 2), np.zeros(2)))
        right = tuple(sites.rooted(supports, (0, 0, 4, 2), np.zeros(2)))
        self.assertEqual(left[0][0][0], SCRUB_BATCH)
        self.assertEqual(right[0][0], left[0][0])
        roots = np.concatenate((left[0][1], right[0][1]))
        np.testing.assert_array_equal(roots[:, :2], xy[:3])
        np.testing.assert_allclose(roots[:, 2], (2.945, 3.945, 4.945), atol=1e-6)

    def test_morphology_stays_low_at_each_detail_level(self):
        for variant in range(4):
            meshes = [
                scrub_geometry(group)
                for group in (variant, variant + 4, variant + 8)
            ]
            tops = [max(v[:, 2].max() for v, _ in parts.values()) for parts in meshes]
            radius = max(
                np.linalg.norm(vertices[:, :2], axis=1).max()
                for parts in meshes for vertices, _ in parts.values()
            )
            self.assertLess(max(tops) - min(tops), 0.11)
            self.assertLess(1.39 * max(tops), 1.56)
            self.assertLess(1.39 * radius, 2.0)
