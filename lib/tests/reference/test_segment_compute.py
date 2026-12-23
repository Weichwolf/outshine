"""Compare offscreen segment searches with ordered CPU terrain cuts."""

import unittest
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.cut_cells import _line_cells, _successors, successor_kernel
from outshine.geometry.cut_nodes import cut_nodes
from outshine.geometry.polygons import (
    individual_polygons,
    simple_ring_kernel,
    valid_parts,
)
from outshine.geometry.segment_crossings import (
    first_containing_parts,
    grid_crossings,
    grid_distances,
    line_margin_distance,
    point_distance_kernel,
    polygon_clearance,
    segment_clearance,
    segment_grid,
    surface_part_kernel,
    triangle_parents,
)
from outshine.geometry.triangle_projection import (
    _cut_triangles,
    lift_kernel,
    project_triangles,
    triangle_kernel,
    triangulate_polygons,
)
from outshine.rendering.compute import supports_compute
from outshine.rendering.image import gl_context
from outshine.terrain import wall_ground
from outshine.terrain.ground_surface import surface_labels
from outshine.terrain.surface_relief import coarse_face_coverage
from outshine.vegetation.open_ground import BANK_INFLUENCE_M, OpenGroundHabitat
from outshine.vegetation.woodland_placement import woodland_stem_filter
from outshine.water.shore_grade import SHORE_REACH_M, ShoreProtection


class SegmentComputeTest(unittest.TestCase):
    def setUp(self):
        try:
            from outshine.rendering.segment_compute import segment_compute
        except ImportError as error:
            self.skipTest(f"OpenGL unavailable: {error}")
        self.compute = segment_compute

    def context(self):
        try:
            ctx = gl_context()
        except Exception as error:  # noqa: BLE001 - platform-specific glcontext errors
            self.skipTest(f"OpenGL unavailable: {error}")
        self.addCleanup(ctx.release)
        if not supports_compute(ctx):
            self.skipTest("OpenGL compute unavailable")
        return ctx

    def test_no_compute_keeps_cpu_path(self):
        with self.compute(SimpleNamespace(version_code=410)):
            self.assertIsNone(point_distance_kernel.get())
            self.assertIsNone(simple_ring_kernel.get())
            self.assertIsNone(successor_kernel.get())
            self.assertIsNone(lift_kernel.get())
            self.assertIsNone(triangle_kernel.get())
            self.assertIsNone(segment_grid.get())
            self.assertIsNone(surface_part_kernel.get())

    def test_lift_matches_terrain_planes_and_only_snaps_unique_corners(self):
        ctx = self.context()
        rng = np.random.default_rng(49)
        count = 4103
        terrain = rng.uniform(-5., 5., (count, 3, 4))[:, :, :3]
        terrain[:, :, :2] += rng.uniform(-4000., 4000., (count, 1, 2))
        # Two nearby source corners must not snap the same query point.
        terrain[0] = [[0., 0., 2.], [8e-7, 0., 3.], [0., 1., 4.]]
        points = terrain[:, :, :2].copy()
        points[:, 0, 0] += 4e-7
        points[:, 1, 1] += 6e-7
        cells = shapely.polygons(points)
        cells[1] = shapely.Polygon()
        cells[2] = shapely.box(*shapely.bounds(cells[2]))
        for tolerance in (0., 5e-7):
            expected = project_triangles(cells, terrain, corner_tolerance=tolerance)
            with (
                self.subTest(tolerance=tolerance), self.compute(ctx),
                patch("outshine.geometry.triangle_projection._lift", side_effect=AssertionError),
            ):
                actual = project_triangles(cells, terrain, corner_tolerance=tolerance)
            for result, reference in zip(actual, expected, strict=True):
                np.testing.assert_array_equal(result, reference, strict=True)
        self.assertIsNone(lift_kernel.get())
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_cut_triangles_preserve_ears_flips_and_deferred_rows(self):
        ctx = self.context()
        rng = np.random.default_rng(715)
        groups = []
        for count in range(5, 17):
            angle = -np.arange(count) * (2 * np.pi / count)
            directions = np.column_stack((np.cos(angle), np.sin(angle)))
            rings = directions * rng.uniform(.25, 2., (67, count, 1))
            groups.extend(shapely.polygons(rings + rng.uniform(-4000, 4000, (67, 1, 2))))
        # A tie, a courtyard, and a near-flat bend at a large origin.
        groups.extend([
            shapely.Polygon([(5, 0), (3, -4), (-3, -4), (-5, 0), (0, 5)]),
            shapely.box(0, 0, 8, 8).difference(shapely.box(2, 2, 6, 6)),
            shapely.Polygon(np.array([(2, 0), (0, 0), (0, 1), (1, 1 - 1e-6), (2, 1)]) + 2048.),
        ])
        cells = np.asarray(groups)
        expected = triangulate_polygons(cells)
        with self.compute(ctx):
            kernel = triangle_kernel.get()
            self.assertIsNotNone(kernel)
            offsets = np.r_[0, shapely.get_num_coordinates(cells[:-3]).cumsum(dtype=np.int32)]
            corners = kernel(shapely.get_coordinates(cells[:-3]), offsets)
            self.assertTrue((corners >= 0).all())
            # The first oversized ring must defer before indexing local arrays.
            angle = -np.arange(18) * (2 * np.pi / 17)
            large = np.column_stack((np.cos(angle), np.sin(angle))) * rng.uniform(.5, 1., (18, 1))
            large[-1] = large[0]
            self.assertEqual(kernel(large, np.array([0, len(large)], dtype="i4"))[0, 0], -1)
            tie = shapely.get_coordinates(cells[-3])
            self.assertEqual(kernel(tie, np.array([0, len(tie)], dtype="i4"))[0, 0], -1)
            with patch("outshine.geometry.triangle_projection._cell_triangles", side_effect=AssertionError):
                _cut_triangles(cells[:-3])
            actual = _cut_triangles(cells)
        for result, reference in zip(actual, expected, strict=True):
            np.testing.assert_array_equal(result, reference, strict=True)
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_cut_successors_match_sorted_rays_and_defer_ambiguous_or_dense_nodes(self):
        ctx = self.context()
        rng = np.random.default_rng(343)
        # Include opposite rays on the axes and directions either side of pi.
        directions = np.array([(1., 0.), (0., 1.), (-1., 0.), (0., -1.), (-1., 1e-5), (-1., -1e-5)])
        node = np.repeat(np.arange(1500), len(directions))
        vectors = np.tile(directions, (1500, 1))
        vectors *= rng.uniform(1e-5, 1e4, (len(node), 1))
        order = rng.permutation(len(node))
        node, vectors = node[order], vectors[order]
        expected, _ = _successors(None, vectors, node)
        with self.compute(ctx):
            kernel = successor_kernel.get()
            np.testing.assert_array_equal(kernel(node, vectors), expected)
            np.testing.assert_array_equal(_successors(None, vectors, node)[0], expected)
            bad = vectors.copy()
            bad[0] = 0.
            self.assertIsNone(kernel(node, bad))
            bad[0] = vectors[np.flatnonzero(node == node[0])[-1]]
            self.assertIsNone(kernel(node, bad))
            crowded = node.copy()
            crowded[:33] = 1500
            angle = np.arange(33) * (2 * np.pi / 33)
            vectors[:33] = np.column_stack((np.cos(angle), np.sin(angle)))
            self.assertIsNone(kernel(crowded, vectors))
        self.assertIsNone(successor_kernel.get())
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_cut_successors_keep_polygon_walk_order_on_a_shuffled_grid(self):
        ctx = self.context()
        ids = np.arange(65 * 65).reshape(65, 65)
        starts = np.r_[ids[:-1].ravel(), ids[:, :-1].ravel()]
        ends = np.r_[ids[1:].ravel(), ids[:, 1:].ravel()]
        edges = np.column_stack((starts, ends))
        np.random.default_rng(23).shuffle(edges)
        nodes = edges.ravel()
        xy = np.column_stack(divmod(nodes, 65)).astype(float)
        sizes = np.full(len(edges), 2)
        expected = _line_cells(xy, sizes, nodes)
        with self.compute(ctx), patch("numpy.arctan2", side_effect=AssertionError):
            actual = _line_cells(xy, sizes, nodes)
        self.assertEqual(len(actual), 64 * 64)
        np.testing.assert_array_equal(shapely.to_wkb(actual), shapely.to_wkb(expected))

    def test_simple_rings_defer_contacts_and_holes_before_footprint_repair(self):
        ctx = self.context()
        shell = [(0, 0), (5, 0), (5, 4), (0, 4)]
        courtyard = [(1, 1), (2, 1), (2, 2), (1, 2)]
        parts = np.array([
            shapely.Polygon(shell),
            shapely.Polygon([(0, 0), (4, 0), (2, 1), (4, 4), (0, 4)]),
            shapely.Polygon([(0, 0), (4, 4), (0, 4), (4, 0)]),
            shapely.Polygon([(0, 0), (4, 0), (2, 0), (2, 2)]),
            shapely.Polygon([(0, 0), (4, 0), (4, 4), (2, 0), (0, 4)]),
            shapely.Polygon([(0, 0), (1, 1e-15), (2, 0), (0, 4)]),
            shapely.Polygon(shell, [courtyard]),
            shapely.Polygon(courtyard, [shell]),
            shapely.Polygon(),
            shapely.Point(1, 2),
            shapely.Point(0, 0).buffer(1, quad_segs=16),
            *([shapely.Polygon(shell)] * 4096),
        ], dtype=object)
        expected, owners = individual_polygons(parts)
        with self.compute(ctx):
            with patch.object(shapely, "is_valid", wraps=shapely.is_valid) as exact:
                valid = valid_parts(parts)
                np.testing.assert_array_equal(exact.call_args.args[0], parts[2:11])
            np.testing.assert_array_equal(valid, shapely.is_valid(parts))
            actual, index = individual_polygons(parts)
            np.testing.assert_array_equal(index, owners)
            np.testing.assert_array_equal(actual, expected)
        self.assertIsNone(simple_ring_kernel.get())
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_ring_certificates_match_geos_for_shuffled_vertices(self):
        ctx = self.context()
        rng = np.random.default_rng(144)
        with self.compute(ctx):
            for size in (3, 4, 9, 32):
                points = rng.uniform(-1., 1., (4103, size, 2))
                points *= 10. ** rng.uniform(-7., 5., (len(points), 1, 1))
                parts = shapely.polygons(points + rng.uniform(-1e6, 1e6, (len(points), 1, 2)))
                np.testing.assert_array_equal(valid_parts(parts), shapely.is_valid(parts))
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_point_grid_matches_tree_at_strict_limits_and_defers_dense_cells(self):
        from scipy.spatial import cKDTree

        ctx = self.context()
        rng = np.random.default_rng(411)
        samples = rng.uniform(30., 300., (16001, 3))[:, :2]
        samples[0] = 0
        xy = rng.uniform(-10., 320., (8193, 3))[:, :2]
        xy[:5] = [(0, 0), (3, 4), (0, np.nextafter(5., 0.)), (-5, 0), (-6, 0)]
        with self.compute(ctx):
            kernel = point_distance_kernel.get()
            for reach in (5., np.nextafter(5., np.inf)):
                expected = cKDTree(samples).query(xy, distance_upper_bound=reach)[0]
                np.testing.assert_array_equal(kernel(samples, xy, reach), expected)
            self.assertIsNone(kernel(samples, xy[:64], 5.))
            self.assertIsNone(kernel(samples, xy, 1000.))
            samples[:5000] = 0
            outside = np.full_like(xy, -6.)
            outside[-1] = samples[-1]
            np.testing.assert_array_equal(
                kernel(samples, outside, 5.), cKDTree(samples).query(outside, distance_upper_bound=5.)[0],
            )
            self.assertIsNone(kernel(samples, xy, 5.))
        self.assertIsNone(point_distance_kernel.get())
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_relief_grid_preserves_deep_interiors_holes_and_partial_fades(self):
        from outshine.terrain.regional_incision import ReliefObstacles

        ctx = self.context()
        shape = shapely.box(-180., -120., 180., 120.).difference(shapely.box(-85., -80., 85., 80.))
        buildings = [shapely.segmentize(shape, .15), shapely.LineString([(-150, 130), (150, 130)])]
        xy = np.random.default_rng(352).uniform(-200., 200., (17003, 2))
        expected = ReliefObstacles.build(buildings, 4.).clearance(xy, 12.)
        with self.compute(ctx), patch("outshine.terrain.regional_incision.cKDTree", side_effect=AssertionError):
            actual = ReliefObstacles.build(buildings, 4.).clearance(xy, 12.)
        np.testing.assert_array_equal(actual, expected)

    def test_polygon_clearance_keeps_holes_overlaps_and_threshold_ties(self):
        ctx = self.context()
        house = shapely.box(-12, -10, 12, 10).difference(shapely.MultiPolygon([
            shapely.box(-9, -5, -3, 5), shapely.box(3, -5, 9, 5),
        ]))
        wing = shapely.Polygon([(5, -2), (15, 5), (15, 5), (15, -4)])
        parts = np.array([wing, house, shapely.box(-7, -1, -6, 1), shapely.reverse(house)])
        xy = np.random.default_rng(3491).uniform(-20, 20, (32769, 2))
        owners = np.arange(len(xy)) % len(parts)
        inner, outer = .588, .60000001
        owners[:6] = 1
        xy[:6] = [[12 + inner, 0], [12 + outer, 0], [-9 + outer, 0], [-6, 3], [6, 0], [0, 0]]
        distances = shapely.distance(parts[owners], shapely.points(xy))
        features = [('building', part, {}) for part in parts]
        available = woodland_stem_filter(shapely.box(-20, -20, 20, 20), features)
        expected = available(xy)
        with self.compute(ctx):
            actual = polygon_clearance(xy, parts, owners, inner, outer)
            np.testing.assert_array_equal(actual[:6], [-1, -1, -1, 0, 0, 1])
            self.assertTrue(np.all(distances[actual == 1] < inner))
            self.assertTrue(np.all(distances[actual == 0] > outer))
            self.assertLess(np.sum(actual == -1), len(xy) // 100)
            np.testing.assert_array_equal(available(xy), expected)
            self.assertIsNone(polygon_clearance(xy[:5], parts, owners[:5], inner, outer))
            self.assertIsNone(polygon_clearance(xy + 1e9, parts, owners, inner, outer))
            self.assertIsNone(polygon_clearance(xy, parts, owners[:-1], inner, outer))
            self.assertIsNone(polygon_clearance(xy, parts, owners + 1, inner, outer))
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_clearance_along_a_long_diagonal_and_beyond_its_endpoints(self):
        ctx = self.context()
        origin = np.array([8e6, -7e6])
        tangent = np.array([.6, .8])
        outward = np.array([.8, -.6])
        end = origin + 500000 * tangent
        # Include a repeated endpoint. Its distance is a point distance.
        wall = shapely.Polygon([origin, end, end, end - 8 * outward, origin - 8 * outward])
        inner, outer = .588, .60000001
        gaps = np.array([inner - 2e-6, inner, .595, outer, outer + 2e-6])
        points = np.vstack([
            origin + 250000 * tangent + gaps[:, None] * outward,
            origin - gaps[:, None] * tangent,
            end + gaps[:, None] * tangent,
        ])
        xy = np.tile(points, (300, 1))
        with self.compute(ctx):
            actual = polygon_clearance(xy, np.array([wall]), np.zeros(len(xy), dtype=int), inner, outer)
        np.testing.assert_array_equal(actual, np.tile([1, -1, -1, -1, 0], 900))
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_surface_bands_preserve_holes_priority_and_strict_contacts(self):
        ctx = self.context()
        ring = shapely.box(-5, -5, 5, 5).difference(shapely.box(-2, -2, 2, 2))
        island = shapely.Point(8, 8).buffer(2)
        wedge = shapely.Polygon([(-10, -10), (10, 10), (10, -10)])
        footprints = {9: shapely.MultiPolygon([ring, island]), 2: wedge, 3: shapely.box(0, 0, 5, 5)}
        xy = np.random.default_rng(3491).uniform(-12, 12, (16389, 2))
        xy[:8] = [[1, 1], [2, 0], [5, 0], [np.nextafter(5., 0.), 0],
                  [np.nextafter(5., 6.), 0], [8, 8], [10, 8], [4, 4]]
        points = shapely.points(xy)
        base = np.arange(len(xy)) % 2
        parts = shapely.get_parts(list(footprints.values()))
        for eligible in (None, 0):
            expected = surface_labels(points, base, footprints, cover_base=eligible)
            with self.compute(ctx):
                indices = first_containing_parts(points, parts)
                self.assertIsNotNone(indices)
                self.assertEqual(indices[0], -2)
                self.assertEqual(indices[5], 1)
                actual = surface_labels(points, base, footprints, cover_base=eligible)
                np.testing.assert_array_equal(actual, expected)
                np.testing.assert_array_equal(surface_labels(xy, base, footprints, cover_base=eligible), expected)
        self.assertIsNone(surface_part_kernel.get())
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_surface_bands_bound_dense_overlaps(self):
        ctx = self.context()
        parts = np.repeat(shapely.box(0, 0, 5, 5), 2100)
        points = shapely.points(np.ones((4096, 2)))
        with self.compute(ctx):
            self.assertIsNone(first_containing_parts(points, parts))

    def test_margin_distances_keep_separate_rings_and_exact_reach(self):
        rings = shapely.MultiLineString([
            [(offset + x, 0) for x in range(20)] for offset in (0, 50)
        ])
        xy = np.tile([[3., 0.], [17., 2.], [35., 0.], [49., 1.], [59., 3.]], (1800, 1))
        expected = np.minimum(shapely.distance(rings, shapely.points(xy)), 2.)
        with self.compute(self.context()):
            actual = line_margin_distance(rings, xy, 2.)
        np.testing.assert_array_equal(np.minimum(actual, 2.), expected)

    def test_grid_distances_include_exact_reach_and_degenerate_edges(self):
        ctx = self.context()
        rng = np.random.default_rng(3491)
        starts = rng.uniform(-100., 100., (1200, 2))
        lines = np.stack((starts, starts + rng.normal(size=starts.shape)), axis=1)
        lines[:2] = [[[110., 0.], [110., 0.]], [[111., 1.], [114., 5.]]]
        lines[2] = lines[1, ::-1]
        samples = rng.uniform(-115., 115., (50001, 2))
        samples[:5] = [[110., .5], [110., np.nextafter(.5, 1.)], [111., 1.], [112.5, 3.], [114.3, 5.]]
        index = shapely.STRtree(shapely.linestrings(lines))
        _, expected = index.query_nearest(shapely.points(samples), all_matches=False, return_distance=True)
        with self.compute(ctx):
            for count in (1879, len(samples)):
                for reach in (.5, 3.):
                    actual = grid_distances(index, samples[:count], reach)
                    self.assertIsNotNone(actual)
                    gaps = expected[:count]
                    np.testing.assert_array_equal(actual, np.where(gaps <= reach, gaps, np.inf))
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_tighter_distance_box_keeps_near_ties_in_later_cells(self):
        # The left cell supplies a distance of one first. A slightly
        # farther edge in the right cell still requires CPU resolution.
        samples = np.array([[0., 0.], [.25, 0.], [-.25, 0.]])
        lines = np.array([[x, -1., x, 1.] for x in (-4., -1., 1. + 1e-14, 4.)])
        with self.compute(self.context()):
            with segment_grid.get()(lines, sample_count=len(samples)) as query:
                ids = query(samples, reach=5., unique_edge=True)
        np.testing.assert_array_equal(ids, [-2, 2, 1])

    def test_short_clearance_batches_bound_grid_build_cost(self):
        xy = np.zeros((1024, 2))
        token = segment_grid.set(self.fail)
        try:
            for edges in (16, 8 * len(xy) + 1):
                self.assertIsNone(grid_distances(range(edges), xy, 1.))
        finally:
            segment_grid.reset(token)

    def test_bank_grid_keeps_owner_priority_and_shared_endpoint_order(self):
        edges = shapely.linestrings([
            [(0, 0), (4, 0)], [(4, 0), (4, 4)], [(0, 2), (3, 2)], [(6, 0), (6, 0)],
        ])
        owners = np.array([5, 2, 1, 3])
        index = shapely.STRtree(edges)
        xy = np.tile([
            [4., 0.], [4.5, -.5], [1., 1.], [2., -1.], [6., 0.], [8., 1.],
            [2., np.nextafter(-1., -2.)], [1., .25],
        ], (2200, 1))
        points = shapely.points(xy)
        query = segment_clearance(index, owners=owners)
        expected = query(xy, 1., points=points)
        ctx = self.context()
        with self.compute(ctx):
            ranked = grid_distances(index, xy, 1., owners=owners)
            self.assertIsNotNone(ranked)
            for actual in (ranked, query(xy, 1., points=points)):
                for result, reference in zip(actual, expected, strict=True):
                    np.testing.assert_array_equal(result, reference)
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_bank_owner_query_skips_only_interchangeable_segment_ties(self):
        edges = shapely.linestrings([
            [(0, 0), (4, 0)], [(4, 0), (4, 4)], [(4, 4), (8, 4)],
        ])
        index = shapely.STRtree(edges)
        owners = np.array([5, 5, 2])
        shared = np.tile([4.5, -.5], (2048, 1))
        xy = np.vstack((shared, [[3.5, 4.5], [4., 4.], [4., 2.], [10., 4.]]))
        query = segment_clearance(index, owners=owners)
        gaps, expected = query(xy, 1.)
        for gpu in (False, True):
            with self.subTest(gpu=gpu), self.compute(self.context()) if gpu else nullcontext():
                with patch("outshine.geometry.segment_crossings._ordered_nearest", side_effect=AssertionError):
                    if gpu:
                        result = grid_distances(index, shared, 1., owners=owners, owner_only=True)
                        self.assertIsNotNone(result)
                        distance, ids = result
                    else:
                        distance, ids = query(shared, 1., owner_only=True)
                    np.testing.assert_array_equal(distance, gaps[:len(shared)])
                    np.testing.assert_array_equal(owners[ids], 5)
                distance, ids = query(xy, 1., owner_only=True)
                np.testing.assert_array_equal(distance, gaps)
                np.testing.assert_array_equal(ids < 0, expected < 0)
                np.testing.assert_array_equal(owners[ids], owners[expected])
                np.testing.assert_array_equal(query(xy, 1.)[1], expected)

    def test_overloaded_bank_grid_retries_the_full_ordered_query(self):
        # Each diagonal touches all 64 cells, exceeding the link budget.
        lines = np.tile([[-10., -10.], [10., 10.]], (64, 1, 1))
        index = shapely.STRtree(shapely.linestrings(lines))
        owners = np.arange(64)[::-1]
        xy = np.tile([[0., 0.], [1., 1.5], [1., 9.], [20., 0.]], (256, 1))
        query = segment_clearance(index, owners=owners)
        expected = query(xy, 1.)
        with self.compute(self.context()):
            self.assertIsNone(grid_distances(index, xy, 1., owners=owners))
            actual = query(xy, 1.)
        for result, reference in zip(actual, expected, strict=True):
            np.testing.assert_array_equal(result, reference)

    def test_open_ground_grid_keeps_filled_water_islands_and_moisture_limit(self):
        ctx = self.context()
        water = shapely.box(-80, -80, 80, 80) - shapely.box(-40, -40, 40, 40)
        habitat = OpenGroundHabitat(None, None, water, 7, 4)
        xy = np.mgrid[-120:121, -120:121].reshape(2, -1).T.astype(float)
        xy[0] = [np.nextafter(80. + BANK_INFLUENCE_M, 80.), 0.]
        wet = shapely.intersects_xy(water, *xy.T)
        expected = np.minimum(shapely.distance(water, shapely.points(xy)), BANK_INFLUENCE_M)
        with self.compute(ctx), patch(
            "outshine.vegetation.open_ground._dense_bank_distances", side_effect=AssertionError,
        ):
            np.testing.assert_array_equal(habitat._bank_distance(xy, wet=wet), expected)
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_shore_clearance_preserves_holes_and_buried_edges(self):
        ctx = self.context()
        yard = shapely.box(-30, -20, 30, 20) - shapely.box(-8, -8, 8, 8)
        path = shapely.box(0, -2, 35, 2)
        area = yard.union(path)
        xy = np.random.default_rng(3491).uniform(-60, 60, (16385, 2))
        xy[:5] = [[35 + SHORE_REACH_M, 0], [50, 0], [30, 0], [-4, 0], [0, 0]]
        points = shapely.points(xy)
        separate = ShoreProtection(shapely.GeometryCollection([yard, path]), independent=True)
        for protection in (ShoreProtection(area), separate):
            expected = protection.gaps(xy, points=points)
            np.testing.assert_array_equal(expected[:5], [SHORE_REACH_M, np.inf, 0., 4., 0.])
            with self.compute(ctx):
                np.testing.assert_array_equal(protection.gaps(xy, points=points), expected)
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_parents_preserve_boundary_predicates_and_overlapping_face_order(self):
        xy = np.indices((48, 48)).reshape(2, -1).T.astype(float)
        faces = xy[:, None] + np.array([[0., 0.], [1., 0.], [0., 1.]])
        faces[::2] = faces[::2, ::-1]
        ground = np.dstack((faces, np.ones(faces.shape[:2])))
        samples = shapely.points(np.vstack((xy + .25, xy + .75)))
        ctx = self.context()
        with self.compute(ctx):
            source = shapely.polygons(faces)
            expected = shapely.STRtree(source).query(samples, predicate="within")
            with patch("shapely.STRtree", side_effect=AssertionError):
                np.testing.assert_array_equal(triangle_parents(ground, source, samples), expected)

            with patch("shapely.polygons", side_effect=AssertionError):
                np.testing.assert_array_equal(triangle_parents(ground, None, samples), expected)

            ground[-1] = ground[0]
            source = shapely.polygons(ground[:, :, :2])
            points = np.vstack((xy + .25, xy + .75))
            points[-4:] = [
                [0., 0.], [.5, .5], [.5, np.nextafter(.5, 0.)], [.5, np.nextafter(.5, 1.)],
            ]
            samples = shapely.points(points)
            expected = shapely.STRtree(source).query(samples, predicate="within")
            with patch("outshine.geometry.segment_crossings.bounded_pairs", side_effect=AssertionError):
                np.testing.assert_array_equal(triangle_parents(ground, source, samples), expected)
                np.testing.assert_array_equal(triangle_parents(ground, None, samples), expected)
                np.testing.assert_array_equal(triangle_parents(ground, None, points), expected)
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_ordered_paths_with_shared_corners_and_diagonal_cuts(self):
        xy = np.indices((40, 40)).reshape(2, -1).T - 20
        rings = np.array([[[0, 0], [1, 0], [0, 1], [0, 0]], [[1, 1], [0, 1], [1, 0], [1, 1]]])
        terrain = shapely.linestrings((xy[:, None, None] + rings).reshape(-1, 4, 2))
        edge = shapely.LineString([(-19, -18), (0, 0), (1.2, 11.5), (17.01, -4.5)])
        expected = cut_nodes(terrain, edge, 1e-6)
        self.assertIsNotNone(expected)
        with self.compute(self.context()), patch("outshine.geometry.cut_nodes.bounded_pairs", side_effect=AssertionError):
            for _ in range(2):
                actual = cut_nodes(terrain, edge, 1e-6)
                for a, b in zip(actual, expected, strict=True):
                    np.testing.assert_array_equal(a, b)
        self.assertIsNone(segment_grid.get())

        # A dense self query can exhaust its budget while the smaller
        # subset of non-grid edges still fits the same GPU index.
        with self.compute(self.context()):
            build = segment_grid.get()
            calls = []

            @contextmanager
            def limited(segments):
                with build(segments) as search:
                    def query(*args, **kwargs):
                        calls.append(len(args))
                        return search(*args, **kwargs) if args else None

                    yield query

            segment_grid.set(limited)
            actual = cut_nodes(terrain, edge, 1e-6)
            self.assertEqual(calls[:2], [0, 1])
            for a, b in zip(actual, expected, strict=True):
                np.testing.assert_array_equal(a, b)

    def test_medium_cut_uses_grid_for_faces_paths_and_parent_lookup(self):
        xy = np.indices((16, 32)).reshape(2, -1).T.astype(float)
        faces = xy[:, None] + np.array([[0., 0.], [1., 0.], [0., 1.]])
        ground = np.dstack((faces, np.zeros(faces.shape[:2])))
        lines = np.array([[[0., 0.25], [16., 0.25]], [[0., 2.], [16., 2.]]])
        rings = shapely.linestrings(faces[:, [0, 1, 2, 0]])
        edges = shapely.multilinestrings(lines)
        expected = cut_nodes(rings, edges, 1e-6)
        self.assertIsNotNone(expected)
        with self.compute(self.context()):
            np.testing.assert_array_equal(grid_crossings(faces, lines), xy[:, 1] <= 2)
            with patch("outshine.geometry.cut_nodes.bounded_pairs", side_effect=AssertionError):
                actual = cut_nodes(rings, edges, 1e-6)
            for a, b in zip(actual, expected, strict=True):
                np.testing.assert_array_equal(a, b)
            with patch("shapely.STRtree", side_effect=AssertionError):
                owners = triangle_parents(ground, None, xy + .25)
            np.testing.assert_array_equal(owners, np.tile(np.arange(len(xy)), (2, 1)))

    def test_face_hits_with_tangencies_and_both_windings(self):
        xy = np.indices((96, 96)).reshape(2, -1).T
        faces = xy[:, None, :] + np.array([[0., 0.], [1., 0.], [0., 1.]])
        faces[::2] = faces[::2, ::-1]
        rng = np.random.default_rng(313)
        lines = rng.uniform(3, 90, (800, 1, 2)) + rng.uniform(-2, 2, (800, 2, 2))
        lines[:4] = [
            [(0., 0.), (1., 0.)], [(0., 1.), (1., 0.)],
            [(0.5, np.nextafter(1.5, 2.)), (1., 2.)], [(0.5, np.nextafter(2.5, 2.)), (1., 3.)],
        ]
        _, touched = shapely.STRtree(shapely.polygons(faces)).query(shapely.linestrings(lines), predicate="intersects")
        expected = np.zeros(len(faces), dtype=bool)
        expected[touched] = True
        with self.compute(self.context()):
            np.testing.assert_array_equal(grid_crossings(faces, lines), expected)

    def test_relief_classification_handles_holes_and_boundary_contacts(self):
        xy = np.indices((101, 101)).reshape(2, -1).T.astype(float)
        vertices = np.column_stack((xy, xy.sum(axis=1)))
        start = np.arange(len(xy)).reshape(101, 101)[:-1, :-1].ravel()
        faces = start[:, None] + [0, 101, 1]
        faces[::2] = faces[::2, ::-1]
        # Include a hole strictly inside a triangle and a disconnected island.
        area = shapely.box(5, 5, 75, 90).difference(shapely.box(22.1, 23.1, 22.2, 23.2))
        area = area.union(shapely.box(80.3, 20, 94.5, 40))
        shapely.prepare(area)
        expected, contacts = coarse_face_coverage(vertices, faces, area, split_contacts=True)
        with self.compute(self.context()), patch("shapely.polygons", wraps=shapely.polygons) as polygons:
            actual, touching = coarse_face_coverage(vertices, faces, area, split_contacts=True)
            self.assertLess(len(polygons.call_args.args[0]), len(faces))
            np.testing.assert_array_equal(actual, expected)
            np.testing.assert_array_equal(touching, contacts)
            actual, touching = coarse_face_coverage(vertices, faces, area, split_contacts=False)
            np.testing.assert_array_equal(actual, expected)
            self.assertIsNone(touching)

    def test_indexed_sparse_cuts_preserve_tangencies_and_shared_corners(self):
        xy = np.indices((101, 101)).reshape(2, -1).T.astype(float)
        # The cropped vertex view has a height column between XY pairs.
        vertices = np.column_stack((xy, xy.sum(axis=1)))
        start = np.arange(len(xy)).reshape(101, 101)[:-1, :-1].ravel()
        faces = start[:, None] + [0, 101, 1]
        faces[::2] = faces[::2, ::-1]
        edges = shapely.LineString([(0., 0.), (100., 100.)])
        lines = shapely.get_coordinates(edges)[None]
        expected = shapely.intersects(shapely.polygons(xy[faces]), edges)
        ctx = self.context()
        with self.compute(ctx):
            for dtype in (np.int64, np.int32, np.uint32):
                actual = grid_crossings(vertices[:, :2], lines, triangles=faces.astype(dtype))
                np.testing.assert_array_equal(actual, expected)
            # Invalid indices must not reach a shader storage buffer.
            self.assertIsNone(grid_crossings(vertices, lines, triangles=faces))
            self.assertIsNone(grid_crossings(xy, lines, triangles=faces[:, :2]))
            for value in (-1, len(xy), 2**32):
                bad = faces.astype(np.int64)
                bad[0, 0] = value
                self.assertIsNone(grid_crossings(xy, lines, triangles=bad))
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_resident_segments_emit_each_crossing_once_and_reset_for_external_queries(self):
        segments = np.array([
            [0., 0., 4., 4.], [0., 4., 4., 0.], [2., 0., 2., 4.], [0., 0., 0., 4.],
        ])
        with self.compute(self.context()), segment_grid.get()(segments) as search:
            for _ in range(2):
                left, right = search()
                self.assertEqual(sorted(zip(left, right, strict=True)), [(0, 1), (0, 2), (1, 2)])
                rows, hits = search(np.array([[-1., 2., 5., 2.]]))
                np.testing.assert_array_equal(rows, np.zeros(4))
                np.testing.assert_array_equal(np.sort(hits), np.arange(4))

    def test_outside_queries_skip_crowded_border_cells_but_keep_tangencies(self):
        # A dense group at the western edge exceeds the per-query traversal
        # limit. A distant cut must not be clamped into that group.
        segments = np.tile([0., 0., 0., 0.], (32769, 1))
        segments[-1] = [10., 10., 10., 10.1]
        cuts = np.array([[-2., 0., -1., 0.], [10., 10.05, 11., 10.05]])
        with self.compute(self.context()):
            with segment_grid.get()(segments) as search:
                rows, hits = search(cuts)
                np.testing.assert_array_equal(rows, [1])
                np.testing.assert_array_equal(hits, [len(segments) - 1])
            points = np.array([[-1., 0.], [10.25, 10.]])
            with segment_grid.get()(segments, sample_count=len(points)) as search:
                # Exhaust the traversal budget, then reset it on the same grid.
                crowded = np.zeros_like(points)
                self.assertIsNone(search(crowded, reach=.25))
                np.testing.assert_array_equal(search(points, reach=.25), [-1, len(segments) - 1])
                # Leave overflow set in the scratch storage reused by the next build.
                self.assertIsNone(search(crowded, reach=.25))
            faces = np.zeros((512, 3, 2))
            faces[-1] = [[9., 9.], [11., 9.], [10., 11.]]
            with segment_grid.get()(faces, parent_count=len(points)) as search:
                np.testing.assert_array_equal(search(points), [-1, len(faces) - 1])

    def test_long_queries_cover_each_cell_once_and_reject_parallel_misses(self):
        x = np.arange(1024, dtype=float) + .5
        segments = np.column_stack((x, np.zeros_like(x), x, np.ones_like(x)))
        queries = np.array([[0., 0., 1024., 1.], [1024., 0., 0., 1.]])
        with self.compute(self.context()):
            with segment_grid.get()(segments) as search:
                rows, edges = search(queries)
                np.testing.assert_array_equal(
                    np.sort(rows * len(x) + edges), np.arange(2 * len(x)),
                )
            with segment_grid.get()(np.tile([0., 0., 10., 10.], (16, 1))) as search:
                rows, _ = search(np.array([[1., 2., 8., 9.], [1., 1., 8., 8.]]))
                np.testing.assert_array_equal(rows, np.ones(16))

    def test_mixed_query_lengths_cover_the_last_partial_workgroup(self):
        x = np.arange(1024, dtype=float) + .5
        segments = np.column_stack((x, np.zeros_like(x), x, np.ones_like(x)))
        # Mix short and tile-wide cuts in the same dispatch. The final
        # workgroup contains only one query and must still visit every cell.
        end = np.arange(65) * 16
        cuts = np.tile([0., .25, 0., .75], (len(end), 1))
        cuts[:, 2] = end
        with self.compute(self.context()), segment_grid.get()(segments) as search:
            rows, edges = search(cuts)
        expected = np.flatnonzero(x < end[:, None])
        np.testing.assert_array_equal(np.sort(rows * len(x) + edges), expected)

    def test_pair_ownership_can_start_on_different_axes_of_each_envelope(self):
        # The two diagonals overlap across several grid rows and columns.
        # One starts farther west, the other farther south.
        segments = np.array([[0., 2., 8., 10.], [10., 0., 2., 8.]])
        anchors = np.linspace(0., 10., 398)
        padding = np.column_stack((anchors, anchors, anchors, anchors))
        with self.compute(self.context()), segment_grid.get()(np.vstack((segments, padding))) as search:
            rows, hits = search()
            pairs = (rows < 2) & (hits < 2)
            np.testing.assert_array_equal(rows[pairs], [0])
            np.testing.assert_array_equal(hits[pairs], [1])
            rows, hits = search(segments[::-1].copy())
            pairs = hits < 2
            np.testing.assert_array_equal(np.sort(2 * rows[pairs] + hits[pairs]), [0, 3])

    def test_snap_centres_certify_only_strict_hits_and_exclude_own_ends(self):
        ctx = self.context()
        with self.compute(ctx):
            for origin in (0., -8e9):
                # A crossing, two opposite corner tangencies, an edge just
                # beyond the square and a segment incident to this pixel.
                edges = np.array([
                    [-2., -2., 2., 2.], [-2., 1., 1., -2.], [-2., -1., 1., 2.],
                    [-2., .500001, 2., .500001], [0., 0., 1., 1.],
                ])
                pixels = np.full((1, 2), origin)
                with segment_grid.get()((edges + origin) / 1e6) as search:
                    rows, ids, pending = search(
                        pixels, np.array([1, 1, 1, 1, 0]), np.full(5, 2), snap_scale=1e6,
                    )
                    np.testing.assert_array_equal(rows, 0)
                    np.testing.assert_array_equal(ids[~pending], [0])
                    np.testing.assert_array_equal(np.sort(ids[pending]), [1, 2, 3])
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_snap_box_uses_extreme_corners_for_both_segment_slopes(self):
        boxes = np.array([[2., 2.9, 3., 3.9], [2., 3., 3., 4.], [2., 3.1, 3., 4.1]])
        with self.compute(self.context()):
            for end in (10., -10.):
                segment = np.tile([0., 0., 10., end], (16, 1))
                bounds = boxes.copy()
                if end < 0:
                    bounds[:, [1, 3]] = -boxes[:, [3, 1]]
                with segment_grid.get()(segment) as search:
                    rows, _ = search(bounds, np.full(16, 3), np.full(16, 4))
                    np.testing.assert_array_equal(np.sort(rows), np.repeat([0, 1], 16))

    def test_footings_keep_all_contacts_and_retry_an_overloaded_wall_grid(self):
        xy = np.indices((65, 65)).reshape(2, -1).T.astype(float)
        vertices = np.column_stack((xy, xy[:, 0] - 2 * xy[:, 1]))
        starts = np.arange(len(xy)).reshape(65, 65)[:-1, :-1].ravel()
        ground = [(vertices, starts[:, None] + [0, 65, 66, 1])]
        # Two walls in each lower triangle, plus a corner touch and a
        # degenerate face whose elevation must never lower either wall.
        a = np.repeat(xy[starts[::16]], 2, axis=0) + np.tile([[.5, .1], [.6, .2]], (256, 1))
        a[0] = (0, 0)
        b = a + [.2, .1]
        b[0] = (-.2, -.1)
        ground.append((np.array([[0., 0., -500.]]), np.zeros((1, 3), dtype=int)))
        parent = np.arange(len(a))
        low = np.full(len(a), 100.)
        fit = wall_ground.fitted_perimeter_minima
        expected = fit(a, b, parent, low, ground)
        self.assertTrue(np.all(expected < low))
        self.assertEqual(expected[0], 0.)
        with self.compute(self.context()):
            with patch.object(wall_ground, "footing_triangles", side_effect=AssertionError):
                np.testing.assert_array_equal(fit(a, b, parent, low, ground), expected)
            # Each wall spans the whole grid, exhausting its link capacity.
            a = np.full_like(a, -100.)
            b = np.full_like(b, -10.)
            with patch.object(wall_ground, "footing_triangles", wraps=wall_ground.footing_triangles) as retry:
                np.testing.assert_array_equal(fit(a, b, parent, low, ground), low)
                retry.assert_called_once()

    def test_point_owners_reset_overflow_and_use_only_the_current_result_range(self):
        ctx = self.context()
        xy = np.indices((130, 130), dtype=float).reshape(2, -1).T.copy()
        edges = np.column_stack((xy, xy + [0., .25]))
        with self.compute(ctx):
            with segment_grid.get()(edges, sample_count=len(xy)) as search:
                # A single query covering all 130² cells exceeds the scan limit.
                self.assertIsNone(search(xy, reach=200.))
                owners = search(xy, reach=.1)
                self.assertTrue(owners.flags.c_contiguous)
                np.testing.assert_array_equal(owners, np.arange(len(xy)))
            faces = xy[:513, None] + [[0., 0.], [.5, 0.], [0., .5]]
            points = xy[:513] + [.1, .1]
            points[0] = xy[0]
            points[1] = [-1., -1.]
            with segment_grid.get()(faces, parent_count=len(points)) as search:
                actual = search(points)
                np.testing.assert_array_equal(actual, np.r_[-2, -1, np.arange(2, 513)])
            np.testing.assert_array_equal(owners, np.arange(len(xy)))
        self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_smaller_grid_retains_its_own_link_limit(self):
        x = np.arange(512, dtype=float)
        vertical = np.column_stack((x, x * 0, x, x * 0 + 1))
        across = np.array([[-1., .5, 512., .5]])
        with self.compute(self.context()):
            with segment_grid.get()(vertical) as search:
                self.assertEqual(len(search(across)[0]), len(x))
            # Each diagonal occupies 25 cells in a 5 x 5 grid. The link
            # budget is 24 per segment even after a larger allocation.
            diagonal = np.tile([0., 0., 1., 1.], (100, 1))
            with segment_grid.get()(diagonal) as search:
                self.assertIsNone(search(across))
            with segment_grid.get()(vertical[:32]) as search:
                np.testing.assert_array_equal(np.sort(search(across)[1]), np.arange(32))

    def test_overloaded_grid_discards_partial_results(self):
        lines = np.tile([[-10., -10.], [10., 10.]], (1024, 1, 1))
        faces = np.tile([[0., 0.], [1., 0.], [0., 1.]], (8192, 1, 1))
        with self.compute(self.context()):
            self.assertIsNone(grid_crossings(faces, lines))
