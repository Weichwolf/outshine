import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.terrain.sandstone import KORBOUS_SANDSTONE_UNIT, WADI_SANDSTONE_UNIT
from outshine.terrain.sandstone_slabs import fit_sandstone_slab
from outshine.terrain.sandstone_talus import (
    BLOCK_RIM_VERTICES,
    TalusBlock,
    fit_block,
    footslope,
    fracture_slab,
    korbous_footslope,
    unobstructed_blocks,
    wadi_footslope,
)


class SandstoneTalusTests(unittest.TestCase):
    def test_observed_cap_keeps_its_datum_and_buries_the_full_foot(self):
        record = {
            "longitude": -79.301,
            "latitude": 39.066,
            "half_span_m": (1.2, 0.8),
            "angle_deg": 28,
            "cap_m": 1200.66,
            "grade": (0.10, 0.02),
        }
        def source(offset, datum):
            return SimpleNamespace(
                metric=lambda lon, lat: np.asarray(offset)[None, :], datum=datum,
            )

        def ground(points):
            return points @ np.array((0.24, -0.08))

        clearance = shapely.box(-3, -3, 3, 3)
        mesh, footprint, block = fit_sandstone_slab(
            record, source((0, 0), 1200), ground, clearance, 2357,
        )
        vertices, faces = mesh
        foot = vertices[:BLOCK_RIM_VERTICES]
        np.testing.assert_array_less(foot[:, 2], ground(foot[:, :2]) - 0.06)
        rim = vertices[-BLOCK_RIM_VERTICES - 2:-2]
        np.testing.assert_allclose(rim[:, 2] - rim[:, :2] @ record["grade"], 0.66, atol=0.04)
        self.assertTrue(clearance.covers(footprint))
        self.assertIsNone(fit_sandstone_slab(
            record, source((0, 0), 1200), ground,
            clearance.difference(shapely.box(0.43, -3, 0.75, 3)), 2357,
        ))
        offset = np.array((5, 9))
        moved, _, other = fit_sandstone_slab(
            record, source(offset, 1200.15), lambda xy: ground(xy - offset) - 0.15,
            shapely.box(2, 6, 8, 12), 2357,
        )
        self.assertEqual(block.identifier, other.identifier)
        np.testing.assert_array_equal(moved[1], faces)
        np.testing.assert_allclose(moved[0] - [*offset, -0.15], vertices, atol=1e-12)

    def test_korbous_apron_checks_the_geology_of_the_upslope_source(self):
        def elevation(points):
            east, north = points.T
            slope = 0.29 * east + 0.33 * np.maximum(east - 55, 0)
            return np.where(north < 100, slope, 0)

        atlas = SimpleNamespace(
            geology_indices={KORBOUS_SANDSTONE_UNIT: 1},
            geology_cells=lambda lat, lon: (lon > 95) & (lat < 20),
        )
        source = SimpleNamespace(
            lat=0.0, lon=0.0, metres=np.ones(2), covered_height=elevation
        )
        points = np.array(((0, 0), (0, 55), (0, 125), (65, 0), (-70, 0)))
        uphill, selected = korbous_footslope(atlas, source, points)
        np.testing.assert_array_equal(selected, (True, False, False, False, False))
        np.testing.assert_allclose(uphill[0], (1, 0))

    def test_wadi_apron_requires_a_higher_and_steeper_mapped_rock_source(self):
        def elevation(points):
            east, north = points.T
            uphill = 0.18 * east + 0.36 * np.maximum(east - 21, 0)
            return np.where(north > -20, uphill, 0)

        atlas = SimpleNamespace(
            geology_indices={WADI_SANDSTONE_UNIT: 1},
            geology_cells=lambda lat, lon: (lon > 41) & (lat > -20) & (lat < 50),
        )
        source = SimpleNamespace(
            lat=0.0, lon=0.0, metres=np.ones(2), covered_height=elevation
        )
        points = np.array(((0, 0), (65, 0), (-65, 0), (0, -85), (0, 115)))
        uphill, eligible = wadi_footslope(atlas, source, points)
        np.testing.assert_array_equal(eligible, (True, False, False, False, False))
        np.testing.assert_allclose(uphill[0], (1, 0), atol=1e-12)

    def test_foot_below_steep_source_is_distinct_from_flat_ground_and_scarp(self):
        def elevation(points):
            x, y = points.T
            return np.where(y > -10, 0.19 * x + 0.62 * np.maximum(x - 5, 0), 0)

        points = np.array(((0, 0), (15, 0), (-32, 0), (0, -20)))
        uphill, selected = footslope(SimpleNamespace(covered_height=elevation), points)
        np.testing.assert_array_equal(selected, (True, False, False, False))
        np.testing.assert_allclose(uphill[0], (1, 0))

    def test_slab_is_a_closed_thin_solid_with_outward_faces(self):
        vertices, faces = fracture_slab(
            np.array((1.6, 1.04, 0.38)), 1.2, np.random.default_rng(26)
        )
        edges = faces[:, ((0, 1), (1, 2), (2, 0))].reshape(-1, 2)
        _, inverse, counts = np.unique(
            np.sort(edges, axis=1), axis=0, return_inverse=True, return_counts=True
        )
        np.testing.assert_array_equal(counts, 2)
        orientation = np.where(edges[:, 0] < edges[:, 1], 1, -1)
        np.testing.assert_array_equal(np.bincount(inverse, weights=orientation), 0)
        a, b, c = vertices[faces].transpose(1, 0, 2)
        self.assertGreater(np.einsum("ij,ij->", np.cross(a, b), c) / 6, 0)
        self.assertLess(np.ptp(vertices[:, 2]), 0.45 * np.ptp(vertices[:, 1]))

    def test_wadi_fractures_make_an_asymmetric_closed_block(self):
        vertices, faces = fracture_slab(
            np.array((1.6, 1.04, 0.7)),
            1.2,
            np.random.default_rng(26),
            irregular=True,
        )
        rings = vertices[:-2].reshape(-1, BLOCK_RIM_VERTICES, 3)
        crown = np.linalg.norm(rings[-1, :, :2], axis=1)
        shoulder = np.linalg.norm(rings[2, :, :2], axis=1)
        self.assertLess(crown.mean(), 0.85 * shoulder.mean())
        sides = faces[:, ((0, 1), (1, 2), (2, 0))].reshape(-1, 2)
        _, counts = np.unique(np.sort(sides, axis=1), axis=0, return_counts=True)
        np.testing.assert_array_equal(counts, 2)
        a, b, c = vertices[faces].transpose(1, 0, 2)
        self.assertGreater(np.einsum("ij,ij->", np.cross(a, b), c), 0)

    def test_weathered_blocks_have_a_narrower_raised_crown(self):
        radius = np.array((1.5, 1.08, 0.7))
        vertices, faces = fracture_slab(
            radius, 0.8, np.random.default_rng(22), irregular=True, weathered=True
        )
        rims = vertices[:-2].reshape(5, BLOCK_RIM_VERTICES, 3)
        spans = np.ptp(rims[:, :, :2], axis=1)
        self.assertTrue((spans[-1] < 0.8 * spans[2]).all())
        self.assertGreater(vertices[-1, 2], rims[-1, :, 2].mean())
        a, b, c = vertices[faces].transpose(1, 0, 2)
        self.assertGreater(np.einsum("ij,ij->", np.cross(a, b), c), 0)

    def test_block_buries_to_lowest_support_and_respects_full_route_clearance(self):
        def height(points):
            return points @ np.array((0.23, -0.17))

        point = np.array((0, 0))
        radii = np.array((1.14, 0.72, 0.43))
        domain = shapely.box(-3, -3, 3, 3)
        mesh, outline, _ = fit_block(
            point, radii, 0.36, np.random.default_rng(13), height, domain
        )
        vertices, _ = mesh
        foot = vertices[:BLOCK_RIM_VERTICES]
        self.assertTrue((height(foot[:, :2]) - foot[:, 2] > 0.02).all())
        self.assertGreater(vertices[:, 2].max(), 0.22)
        self.assertTrue(domain.covers(outline))

        # The block centre is outside the road cut, but a corner occupies it.
        road = shapely.box(0.60, -3, 1.55, 3)
        self.assertFalse(shapely.intersects_xy(road, *point))
        self.assertIsNone(
            fit_block(
                point,
                radii,
                0.36,
                np.random.default_rng(13),
                height,
                domain.difference(road),
            )
        )

    def test_overlapping_fragments_keep_parent_and_larger_fragment(self):
        outlines = [
            shapely.box(-2, -2, 0, 0),
            shapely.box(-0.2, -0.5, 0.1, -0.2),
            shapely.box(1, 1, 2, 2),
            shapely.box(1.7, 1.5, 1.9, 2.1),
        ]
        blocks = [TalusBlock(i, (0, 0, 0), (1, 1, 1)) for i in (8, 9, 17, 18)]
        np.testing.assert_array_equal(unobstructed_blocks(outlines, blocks), (0, 2))
