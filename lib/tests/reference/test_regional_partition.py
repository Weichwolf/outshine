import os
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry import partition_cache
from outshine.geometry.mesh_buffers import SurfaceDraw
from outshine.terrain import surface_partition as regional
from outshine.terrain.building_obstacles import _collapsed_vertices, repair_blocks
from outshine.terrain.forest_roadside import WalkMargin, subdivide_open_shoulder
from outshine.terrain.ground_surface import (
    _partition_edges,
    _route_mask,
    clip_route_areas,
)
from outshine.terrain.native_tracks import NativeTracks, native_track_surfaces
from outshine.water.shore_grade import SHORE_REACH_M, ShoreProtection, shore_grade


class RegionalPartitionTest(TestCase):
    def test_regional_edges_keep_crossings_for_the_common_terrain_cut(self):
        # Enough cut cells to exercise the packed terrain rings too.
        x, y = np.meshgrid(np.arange(81) / 40, np.arange(41) / 40)
        self.vertices = np.column_stack((x.ravel(), y.ravel(), (x + y).ravel()))
        corners = np.arange(x.size).reshape(x.shape)[:-1, :-1].ravel()
        self.quads = corners[:, None] + [0, 1, 82, 81]
        self.labels = np.zeros(len(corners), dtype=int)
        self.areas = {
            7: shapely.box(.25, 0, 1.25, 1).difference(shapely.box(.4, .3, .6, .7)),
            5: shapely.box(.75, 0, 1.75, .5),
        }
        line = shapely.LineString([(0, .5), (2, .5)])
        breaks = [line, shapely.reverse(line)]
        with patch.object(shapely, "union_all", side_effect=AssertionError):
            edges = _partition_edges(self.areas, breaks, True)
        self.assertEqual(len(edges.geoms), 5)

        def coverage(parts):
            groups = {}
            for label, points, faces in parts:
                panels = points[faces]
                np.testing.assert_allclose(panels[..., 2], panels[..., :2].sum(axis=2))
                groups.setdefault(label, []).extend(shapely.polygons(panels[..., :2]))
            result = {label: shapely.union_all(group) for label, group in groups.items()}
            self.assertAlmostEqual(sum(shapely.area(group).sum() for group in groups.values()), 2)
            return result

        expected = coverage(self.draw(breaks=breaks))
        for adaptive in (False, True):
            parts = self.draw(regional=True, breaks=breaks, adaptive=adaptive)
            actual = coverage(parts)
            self.assertEqual(actual.keys(), expected.keys())
            for label, area in expected.items():
                self.assertTrue(actual[label].equals(area))
            self.check_parts(self.draw(regional=True, breaks=breaks, adaptive=adaptive), parts)

    def test_mixed_and_fixed_precision_edges_keep_the_original_overlay(self):
        line = shapely.LineString([(0, .4), (2, .4)])
        for extra in (shapely.Point(1, 1), shapely.set_precision(line, .1)):
            expected = _partition_edges(self.areas, [extra], False)
            self.assertEqual(_partition_edges(self.areas, [extra], True).wkb, expected.wkb)

    def test_adaptive_cuts_survive_refinement_and_renumbering_away_from_edges(self):
        self.draw(adaptive=True)
        # Split the uncut quad, shift all old vertex IDs and change one
        # uncut height. Cut parents and their ordered edge runs stay intact.
        self.vertices = np.vstack(([[1.5, 0, 2], [1.5, 1, 3]], self.vertices))
        self.vertices[4, 2] += 1
        self.quads = np.array([[2, 3, 6, 5], [3, 0, 1, 6], [0, 4, 7, 1]])
        self.labels = np.array([0, 0, 5])
        self.names[5] = "paving"
        expected = self.draw(cached=False)
        with patch.object(shapely, "polygonize", side_effect=AssertionError):
            actual = self.draw(adaptive=True)
        self.check_parts(actual, expected)
        self.assertEqual(len(list(self.cache.glob("*.npz"))), 1)

    def test_adaptive_cuts_follow_parent_fields_edges_and_material_priority(self):
        def compare(**options):
            expected = self.draw(cached=False, **options)
            with patch.object(shapely, "polygonize", wraps=shapely.polygonize) as split:
                self.check_parts(self.draw(adaptive=True, **options), expected)
                self.check_parts(self.draw(adaptive=True, **options), expected)
                split.assert_called_once()

        compare()
        self.vertices[0, 2] += .25
        compare()
        self.labels[0] = 5
        compare()
        self.areas = dict(reversed(self.areas.items()))
        compare()
        compare(cover_base=0)
        compare(breaks=[shapely.LineString([(0, .4), (.3, .4)])])
        for path in self.cache.glob("*.npz"):
            path.write_bytes(b"incomplete")
        compare()

    def test_walk_cuts_follow_fitted_heights_panel_stations_and_soil_edges(self):
        faces = np.array([[0, 1, 4], [0, 4, 3], [1, 2, 5]])
        blend = np.column_stack((np.zeros(6), self.vertices[:, 0]))
        draw = SurfaceDraw("sidewalk", self.vertices, faces, blend)

        def finish(cache):
            margin = WalkMargin(shapely.LineString([(-1, y), (3, y)]))
            return list(margin.subdivide(draw, (slice(0, 2),), cache=cache))

        for y, height, station in ((0, 1, 1), (0, 2, 1), (0, 2, 3), (0.2, 2, 3)):
            self.vertices[0, 2] = height
            blend[0, 1] = station
            reference = finish(None)
            fresh = finish(self.cache)
            with patch.object(regional, "partition_triangles", side_effect=AssertionError):
                warm = finish(self.cache)
            for result in (fresh, warm):
                self.assertIs(result[-1].vertices, draw.vertices)
                for actual, expected in zip(result, reference, strict=True):
                    np.testing.assert_array_equal(actual.vertices, expected.vertices)
                    np.testing.assert_array_equal(actual.faces, expected.faces)
                    np.testing.assert_array_equal(actual.blend, expected.blend)

    def test_shoulder_reuses_both_cuts_with_live_uncut_vertices(self):
        edge = shapely.LineString([(-0.5, -1), (-0.5, 2)])

        def finish(cache):
            return list(subdivide_open_shoulder(self.vertices, self.quads, edge, cache=cache))

        reference = finish(None)
        finish(self.cache)
        self.vertices = self.vertices.copy()
        with patch.object(regional, "partition_triangles", side_effect=AssertionError):
            warm = finish(self.cache)
        self.assertIs(warm[-1][0], self.vertices)
        for actual, expected in zip(warm, reference, strict=True):
            np.testing.assert_array_equal(actual[0], expected[0])
            np.testing.assert_array_equal(actual[1], expected[1])

    def test_outline_walks_keep_junction_order_cycles_and_segment_votes(self):
        from outshine.geometry.polygons import _outline_chains

        # A bent open chain, a ring attached to a junction, two coincident
        # rays and an isolated loop with equal numbers of opposing votes.
        lines = [
            [(0, 0), (1, 1), (2, 0), (1, -1), (0, 0)],
            [(0, 0), (0, 1), (-1, 1), (-2, 0)],
            [(0, 0), (0, 2), (-1, 3)],
            [(0, 0), (2, 2 + 1e-14), (3, 2)],
            [(6, 0), (7, 1), (8, 0), (7, -1), (6, 0)],
        ]
        segments = np.array([(a, b) for line in lines for a, b in pairwise(line)])
        points, ids = np.unique(segments.reshape(-1, 2), axis=0, return_inverse=True)
        edges = np.unique(np.sort(ids.reshape(-1, 2), axis=1), axis=0)
        expected = shapely.line_merge(shapely.multilinestrings(points[edges]))
        actual = _outline_chains(points, edges)
        self.assertIsNotNone(actual)
        self.assertEqual(actual.wkb, expected.wkb)

    def test_long_outline_keeps_all_vertices_in_one_chain_before_noding(self):
        from outshine.geometry.polygons import projected_triangles

        grid = np.indices((21, 51), dtype=float).transpose(1, 2, 0)
        a, b = grid[:-1, :-1], grid[1:, :-1]
        c, d = grid[1:, 1:], grid[:-1, 1:]
        triangles = np.stack((a, b, c, a, c, d), axis=2).reshape(-1, 3, 2)
        with patch.object(shapely, "node", wraps=shapely.node) as node:
            result = projected_triangles(triangles, 1e-6, 1e-10)
        chain = node.call_args.args[0]
        self.assertEqual(shapely.get_num_geometries(chain), 1)
        self.assertEqual(shapely.get_num_coordinates(chain), 141)
        self.assertTrue(result.equals(shapely.box(0, 0, 20, 50)))

    def test_projected_outline_preserves_holes_overlaps_and_split_edges(self):
        from outshine.geometry.polygons import projected_triangles, projected_union

        x, y = np.meshgrid(np.arange(25), np.arange(25))
        corners = np.stack((x, y), axis=-1)
        quads = np.stack((
            corners[:-1, :-1], corners[:-1, 1:], corners[1:, 1:], corners[1:, :-1],
        ), axis=2)
        keep = np.ones((24, 24), dtype=bool)
        keep[5:15, 5:15] = False
        xy = quads[keep][:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3, 2)
        xy[::3] = xy[::3, ::-1]
        extra = [
            [[3, 3], [7, 7], [3, 7]],  # Crosses the hole boundary.
            [[9, 9], [10, 9], [10, 10]],  # Island within the hole.
            [[24, 1], [24, 12], [27, 4]],  # Meets eleven unit edges.
            [[1, 1], [2, 1], [1, 2]],  # Nested in the existing surface.
        ]
        triangles = np.concatenate((xy, xy[:100], extra)).astype(float)
        panels = shapely.polygons(triangles)
        for grid in (None, 1e-6):
            expected = shapely.union_all(panels, grid_size=grid)
            with patch.object(shapely, "union_all", side_effect=AssertionError):
                result = projected_union(panels, grid)
                with patch.object(shapely, "polygons", wraps=shapely.polygons) as build:
                    raw = projected_triangles(triangles, grid, 1e-10)
                self.assertLess(sum(len(call.args[0]) for call in build.call_args_list), len(triangles))
                self.assertEqual(raw.wkb, result.wkb)
                with patch("outshine.geometry.polygons.PointGrid.pairs", return_value=None):
                    self.assertEqual(projected_triangles(triangles, grid, 1e-10).wkb, result.wkb)
            self.assertTrue(result.is_valid)
            self.assertTrue(result.equals(expected))
            self.assertEqual(shapely.get_precision(result), 0.)
            with (
                patch.object(shapely, "node", side_effect=shapely.errors.GEOSException),
                patch.object(shapely, "union_all", wraps=shapely.union_all) as overlay,
            ):
                recovered = projected_triangles(triangles, grid, 1e-10)
            overlay.assert_called_once()
            self.assertIsInstance(overlay.call_args.args[0], shapely.MultiLineString)
            self.assertTrue(recovered.equals(expected))

    def test_projected_triangles_preserve_area_threshold_and_boundary_samples(self):
        from outshine.geometry.polygons import projected_triangles

        # The outline sample lies on the diagonal shared by both triangles.
        square = np.array([[[0., 0.], [2., 0.], [2., 2.]], [[0., 0.], [0., 2.], [2., 2.]]])
        triangles = np.concatenate((np.tile(square, (256, 1, 1)), [
            [[3., 0.], [4., 0.], [3., 1.]],
            [[5., 0.], [6., 0.], [5., np.nextafter(1., 2.)]],
            [[7., 0.], [8., 0.], [7., np.nextafter(1., 0.)]],
        ]))
        result = projected_triangles(triangles, None, .5)
        expected = shapely.union_all(shapely.polygons(triangles[[0, 1, -2]]))
        self.assertTrue(result.equals(expected))

    def test_mesh_footprints_follow_projected_faces_but_not_heights_or_indices(self):
        from outshine.geometry.polygons import mesh_footprint

        faces = np.array([[0, 1, 4], [0, 4, 3], [0, 4, 3], [1, 1, 2]])
        mesh = self.vertices, faces
        expected = mesh_footprint(mesh)
        self.assertEqual(expected.area, 1.)
        self.assertEqual(mesh_footprint(mesh, cache=self.cache).wkb, expected.wkb)
        self.vertices[:, 2] += 0.5
        reindexed = self.vertices[::-1], len(self.vertices) - 1 - faces
        with patch.object(shapely, "union_all", side_effect=AssertionError):
            self.assertEqual(mesh_footprint(reindexed, cache=self.cache).wkb, expected.wkb)
        self.vertices[4, 0] += 0.1
        shifted = mesh_footprint(mesh, cache=self.cache)
        self.assertEqual(shifted.wkb, mesh_footprint(mesh).wkb)
        self.assertNotEqual(shifted.area, expected.area)
        faces[0, 1] = 2
        changed = mesh_footprint(mesh, cache=self.cache)
        self.assertEqual(changed.wkb, mesh_footprint(mesh).wkb)
        self.assertNotEqual(changed.area, shifted.area)

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name)
        self.vertices = np.array(
            [[x, y, x + y] for y in (0, 1) for x in (0, 1, 2)], dtype=float
        )
        self.quads = np.array([[0, 1, 4, 3], [1, 2, 5, 4]])
        self.labels = np.zeros(2, dtype=int)
        self.names = {0: "soil", 5: "road", 7: "water"}
        self.areas = {7: shapely.box(0, 0, 0.25, 1), 5: shapely.box(0, 0, 0.5, 1)}

    def draw(self, *, cached=True, **kwargs):
        return list(
            regional.partition_tile(
                self.vertices,
                self.quads,
                self.labels,
                self.names,
                self.areas,
                cache=self.cache if cached else None,
                **kwargs,
            )
        )

    def check_parts(self, parts, expected):
        for (label, points, faces), (name, vertices, indices) in zip(
            parts, expected, strict=True
        ):
            self.assertEqual(label, name)
            self.assertEqual(points is self.vertices, vertices is self.vertices)
            np.testing.assert_array_equal(points, vertices, strict=True)
            np.testing.assert_array_equal(faces, indices, strict=True)

    def test_entrance_destinations_reuse_only_the_same_projected_pavement(self):
        from outshine.architecture.buildings.entrances import _pavement_area

        # Include a repeated panel, a collapsed triangle and a nonconforming edge.
        self.vertices = np.vstack((self.vertices, [1., .5, 1.5]))
        triangles = np.array([[1, 2, 5], [1, 5, 6], [6, 5, 4], [1, 2, 5], [1, 1, 2]])
        meshes = [(self.vertices, self.quads[:1]), (self.vertices, triangles)]
        self.vertices[2, 0] += 0.0000004
        exact = _pavement_area(meshes, cache=None)
        self.assertEqual(_pavement_area(meshes, cache=self.cache).wkb, exact.wkb)
        self.vertices[:, 2] *= 3
        with patch.object(shapely, "union_all", side_effect=AssertionError):
            self.assertEqual(_pavement_area(meshes, cache=self.cache).wkb, exact.wkb)
        snapped = _pavement_area(meshes, cache=self.cache, grid_size=1e-6)
        self.assertNotEqual(snapped.area, exact.area)
        self.assertEqual(snapped.wkb, _pavement_area(meshes, cache=None, grid_size=1e-6).wkb)
        self.vertices[2, 0] += 1
        changed = _pavement_area(meshes, cache=self.cache)
        self.assertNotEqual(changed.area, exact.area)
        self.assertEqual(changed.wkb, _pavement_area(meshes, cache=None).wkb)
        self.assertTrue(_pavement_area([((), ())], cache=self.cache).is_empty)

    def test_local_cuts_keep_negative_labels_and_refit_changed_landing_breaks(self):
        self.names[-1] = "tunnel opening"
        self.areas[-1] = shapely.box(1.25, 0, 2, 1)
        for offset in (0.6, 0.8):
            breaks = [shapely.LineString([(0, offset), (2, offset)])]
            expected = self.draw(cached=False, breaks=breaks)
            self.check_parts(self.draw(breaks=breaks), expected)
            with patch.object(regional, "partition_triangles", side_effect=AssertionError):
                self.check_parts(self.draw(breaks=breaks), expected)
            self.assertIn("tunnel opening", [name for name, _, _ in expected])

    def test_repaired_obstacles_preserve_order_holes_and_changed_footprints(self):
        bow = shapely.Polygon([(0, 0), (2, 2), (2, 0), (0, 2)])
        ring = shapely.box(-5, -5, 5, 5) - shapely.box(-3, -3, 3, 3)
        parts = np.array([bow, ring, shapely.Polygon()])
        expected = shapely.to_wkb(shapely.make_valid(parts))

        def draw():
            return shapely.to_wkb(regional.repaired_footprints(parts, cache=self.cache))

        np.testing.assert_array_equal(draw(), expected)
        with patch.object(shapely, "make_valid", side_effect=AssertionError):
            np.testing.assert_array_equal(draw(), expected)
        parts[0] = shapely.box(0, 0, 1, 1)
        np.testing.assert_array_equal(draw(), shapely.to_wkb(shapely.make_valid(parts)))

    def test_disconnected_buildings_repair_only_touching_groups(self):
        isolated = [shapely.box(i, 10, i + 1, 11) for i in range(0, 510, 2)]
        # Straddle a query batch with a transitive chain and keep a second
        # group and an island inside a courtyard independent of that chain.
        lots = [
            *isolated[:249], shapely.box(0, 0, 1, 1), shapely.box(1, 0, 2, 1),
            shapely.box(2, 0, 3, 1), *isolated[249:],
            shapely.box(5, 0, 7, 1), shapely.box(7, 0, 8, 1),
            shapely.box(10, 0, 16, 6) - shapely.box(11, 1, 15, 5), shapely.box(12, 2, 13, 3),
        ]
        group = shapely.MultiPolygon(lots)
        expected = shapely.make_valid(group)
        with patch.object(shapely, "make_valid", wraps=shapely.make_valid) as repair:
            actual, = regional.repaired_footprints([group], cache=self.cache)
            sizes = shapely.get_num_geometries(repair.call_args.args[0])
            self.assertEqual(sorted(sizes), [2, 3])
        self.assertTrue(actual.equals(expected))
        self.assertTrue(actual.is_valid)
        self.assertEqual(actual.wkb, regional.repaired_footprints([group], cache=self.cache)[0].wkb)
        self.assertEqual(actual.wkb, regional.repaired_footprints([group], cache=None)[0].wkb)

    def test_medium_building_group_limits_repairs_to_shared_walls(self):
        isolated = [shapely.box(i, 8, i + 1, 9) for i in range(0, 28, 2)]
        court = shapely.box(0, 0, 6, 6) - shapely.box(1, 1, 5, 5)
        wing = shapely.box(6, 2, 8, 4)
        group = shapely.MultiPolygon([court, *isolated, wing])
        expected = shapely.make_valid(group)
        with patch.object(regional, "_repair_clusters", wraps=regional._repair_clusters) as repair:
            actual = regional.repaired_footprints([group], cache=None)
        repair.assert_called_once()
        np.testing.assert_array_equal(shapely.get_num_geometries(repair.call_args.args[0]), [2])
        self.check_obstacles(actual, [expected])

    def test_paired_building_repairs_preserve_wall_lines_and_overlap_parity(self):
        square = shapely.box(0, 0, 4, 4)
        courtyard = square - shapely.box(1, 1, 3, 3)
        pairs = [
            (square, shapely.box(3, 2, 5, 5)),  # two crossings
            (square, shapely.box(4, 1, 5, 3)),  # partial party wall
            (square, shapely.box(4, 4, 5, 5)),  # corner
            (square, shapely.box(1, -1, 3, 5)),  # four crossings
            (square, shapely.box(1, 1, 3, 3)),  # nested
            (square, shapely.box(2, 0, 5, 2)),  # overlap with coincident edges
            (courtyard, shapely.box(3, 2, 5, 5)),
            (square, square),
        ]
        clusters = shapely.multipolygons(pairs * 8)
        expected = shapely.make_valid(clusters)
        with patch.object(shapely, "make_valid", wraps=shapely.make_valid) as repair:
            actual = regional._repair_clusters(clusters)
        self.assertEqual(len(repair.call_args.args[0]), 6 * 8)
        self.check_obstacles(actual, expected)

    def check_obstacles(self, actual, expected):
        def pieces(shape):
            return sorted(shapely.to_wkb(shapely.normalize(regional.simple_parts([shape]))))

        for result, reference in zip(actual, expected, strict=True):
            self.assertEqual(pieces(result), pieces(reference))

    def test_block_repair_keeps_party_walls_courtyards_and_deep_overlaps(self):
        box = shapely.box
        chain = [box(i, 0, i + 1, 2) for i in range(4)]
        overlapping = [box(0, 0, 4, 4), box(3, 2, 6, 6), box(5, 4, 8, 8)]
        corner = [box(0, 0, 2, 2), box(2, 2, 3, 3), box(3, 3, 4, 4)]
        courtyard = [box(0, 0, 8, 8) - box(1, 1, 7, 7), *chain]
        nested = [box(i, i, 10 - i, 10 - i) for i in range(4)]
        grid = [box(i, j, i + 1, j + 1) for i in range(5) for j in range(5)]
        groups = [chain, overlapping, corner, courtyard, nested, grid]
        blocks = np.array([shapely.MultiPolygon(parts) for parts in groups] * 4)
        expected = shapely.make_valid(blocks)
        with patch.object(shapely, "make_valid", wraps=shapely.make_valid) as repair:
            actual = repair_blocks(blocks)
        self.assertLess(len(repair.call_args.args[0]), len(blocks))
        self.assertTrue(shapely.is_valid(actual).all())

        self.check_obstacles(actual, expected)

    def test_large_blocks_share_wall_repair_even_for_a_sparse_window(self):
        blocks = np.array([
            shapely.MultiPolygon([shapely.box(x, y, x + 1, y + 1) for x in range(24)])
            for y in (0, 10)
        ])
        expected = shapely.make_valid(blocks)
        with patch.object(shapely, "make_valid", side_effect=AssertionError):
            full = repair_blocks(blocks)
            near = repair_blocks(blocks, windows=[shapely.box(-1, -1, 1, 1)])
        self.check_obstacles(full, expected)
        self.assertEqual(near[0].wkb, full[0].wkb)
        self.assertIsNone(near[1])

    def test_courtyard_walls_use_both_rings_and_defer_nested_islands(self):
        box = shapely.box
        shell = box(0, 0, 10, 10) - box(1, 1, 9, 9) - box(1, 9.2, 3, 9.8)
        attached = box(10, 0, 12, 10)
        blocks = np.array([
            shapely.MultiPolygon([shell, attached, wing])
            for wing in [box(1, 1, 4, 4), box(2, 2, 4, 4)] * 8
        ])
        expected = shapely.make_valid(blocks)
        with patch.object(shapely, "make_valid", wraps=shapely.make_valid) as repair:
            actual = repair_blocks(blocks)
        repair.assert_called_once()
        np.testing.assert_array_equal(repair.call_args.args[0], blocks[1::2])
        self.check_obstacles(actual, expected)

    def test_collapsed_vertex_cannot_be_supplied_by_another_block(self):
        full = shapely.LineString([(0, 0), (1, 1e-13), (2, 0)])
        reduced = shapely.LineString([(0, 0), (2, 0)])
        before = np.array([full, full, reduced])
        after = np.array([reduced, full, full])
        np.testing.assert_array_equal(_collapsed_vertices(before, after), [0])

    def test_dense_or_self_crossing_building_parts_keep_the_whole_repair(self):
        box = shapely.box(0, 0, 2, 2)
        bow = shapely.Polygon([(0, 0), (2, 2), (2, 0), (0, 2)])
        buildings = [
            shapely.MultiPolygon([box] * 64),
            shapely.MultiPolygon([bow, *(shapely.box(i, 4, i + 1, 5) for i in range(64))]),
        ]
        actual = regional.repaired_footprints(buildings, cache=None)
        np.testing.assert_array_equal(shapely.to_wkb(actual), shapely.to_wkb(shapely.make_valid(buildings)))

    def test_route_layout_reuses_only_matching_tags_limits_and_projection(self):
        way = {
            "properties": {"class": "track", "surface": "dirt"},
            "geometry": {"type": "LineString", "coordinates": [(0, 50), (100, 50)]},
        }
        group = {"extent": 100, "features": [way]}
        bounds = shapely.box(-1, -1, 101, 101)

        def draw(focal=100., domain=bounds, cache=self.cache):
            parts = regional.route_footprints(
                group, np.array([0., 100.]), np.array([100., 0.]), domain, focal, cache=cache,
            )
            return {name: shape.wkb for name, shape in parts.items()}

        expected = draw(cache=None)
        self.assertEqual(draw(), expected)
        with patch.object(regional, "at_grade_routes", side_effect=AssertionError):
            self.assertEqual(draw(), expected)
        for options in ({"focal": 0.1}, {"domain": shapely.box(0, 0, 25, 100)}):
            self.assertEqual(draw(**options), draw(cache=None, **options))
            self.assertNotEqual(draw(**options), expected)
        way["properties"]["surface"] = "asphalt"
        self.assertEqual(draw(), draw(cache=None))
        self.assertNotEqual(draw(), expected)
        way["geometry"]["coordinates"][0] = (0, 25)
        self.assertEqual(draw(), draw(cache=None))

    def test_route_layout_tracks_whole_axes_at_the_pixel_cutoff_and_keeps_plazas(self):
        features = [
            {
                "properties": {"class": "path", "width": "1"},
                "geometry": {"type": "LineString", "coordinates": [(0, 100), (10, 100)]},
            },
            {
                "properties": {"class": "path", "subclass": "pedestrian", "width": "1"},
                "geometry": {
                    "type": "Polygon", "coordinates": [[(0, 150), (5, 150), (5, 155), (0, 150)]],
                },
            },
            {
                "properties": {"class": "path", "width": "1"},
                "geometry": {
                    "type": "MultiLineString", "coordinates": [[(0, 10), (5, 10)], [(0, 200), (5, 200)]],
                },
            },
        ]
        domain = shapely.box(-5, 0, 15, 210)

        def draw(focal):
            return regional.route_footprints(
                {"features": features, "extent": 1}, np.zeros(2), np.ones(2), domain, focal,
                cache=self.cache,
            )

        below = draw(np.nextafter(85., 0.))
        self.assertFalse(below["sidewalk"].covers(shapely.Point(5, 100)))
        self.assertTrue(below["sidewalk"].covers(shapely.Point(3, 200)))
        self.assertTrue(any(area.covers(shapely.Point(4, 151)) for area in below.values()))
        features[0]["properties"]["surface"] = "gravel"
        with patch.object(regional, "at_grade_routes", side_effect=AssertionError):
            self.assertEqual(draw(84.), below)
        at_limit = draw(85.)
        self.assertTrue(at_limit["unpaved path"].covers(shapely.Point(5, 100)))
        with patch.object(regional, "at_grade_routes", side_effect=AssertionError):
            self.assertEqual(draw(86.), at_limit)

    def test_walk_overlay_keeps_islands_holes_and_boundary_contacts(self):
        from outshine.terrain.ground_surface import _walk_overlay

        blocks = [shapely.box(10 * i, 0, 10 * i + 5, 5) for i in range(70)]
        blocks[3] = blocks[3].difference(shapely.box(31, 1, 34, 4))
        walks = shapely.MultiPolygon(blocks)
        paving = shapely.MultiPolygon([
            shapely.box(1, -1, 11, 1), shapely.box(25, 1, 27, 2),
            shapely.box(32, 2, 33, 3), shapely.box(50, 5, 51, 6),
        ])
        for mask in (paving, shapely.box(-20, 0, -10, 2), shapely.box(-1, -1, 701, 6)):
            combined, sidewalk = _walk_overlay(walks, mask, cut_first=True)
            self.assertTrue(sidewalk.is_valid)
            self.assertTrue(sidewalk.equals(walks.difference(mask)))
            other, trail = _walk_overlay(walks, mask, cut_first=False)
            self.assertTrue(other.equals(combined))
            self.assertTrue(trail.equals(mask.difference(walks)))
            self.assertTrue(combined.is_valid)
            self.assertTrue(combined.equals(walks.union(mask)))
        with (
            patch.object(shapely.MultiPolygon, "union", autospec=True, side_effect=shapely.MultiPolygon.union) as overlay,
            patch.object(shapely.MultiPolygon, "difference", autospec=True, side_effect=shapely.MultiPolygon.difference) as cut,
        ):
            _walk_overlay(walks, paving, cut_first=True)
            left, right = overlay.call_args.args[:2]
            self.assertEqual((len(left.geoms), len(right.geoms)), (4, 3))
            self.assertIs(cut.call_args.args[0], left)
            self.assertIs(cut.call_args.args[1], right)
            with patch("outshine.terrain.ground_surface._route_mask", side_effect=AssertionError):
                _walk_overlay(walks, paving, cut_first=False)
            self.assertIs(cut.call_args.args[0], paving)
            self.assertIs(cut.call_args.args[1], overlay.call_args.args[0])
        fixed = shapely.set_precision(walks, .5)
        combined, sidewalk = _walk_overlay(fixed, paving, cut_first=True)
        self.assertEqual(combined, fixed.union(paving))
        self.assertEqual(sidewalk, fixed.difference(paving))
        _, trail = _walk_overlay(fixed, paving, cut_first=False)
        self.assertEqual(trail, paving.difference(fixed))

    def test_route_mask_keeps_complete_rings_and_boundary_contacts(self):
        hole = shapely.box(-1, -1, 1, 1)
        ring = shapely.box(-2, -2, 2, 2).difference(hole)
        touching = shapely.box(5, 1, 8, 2)
        remote = [shapely.box(x, 0, x + 1, 1) for x in range(20, 60, 2)]
        mask = shapely.MultiPolygon([ring, *remote, touching])
        surface = shapely.box(-3, -1, 5, 1)
        selected = _route_mask(surface, mask)
        self.assertEqual(selected.wkb, shapely.MultiPolygon([ring, touching]).wkb)
        self.assertTrue(surface.difference(selected).equals(surface.difference(mask)))
        self.assertTrue(_route_mask(shapely.box(-10, 0, -8, 1), mask).is_empty)
        fixed = shapely.set_precision(mask, 0.5)
        self.assertIs(_route_mask(surface, fixed), fixed)
        self.assertIs(_route_mask(shapely.set_precision(surface, 0.5), mask), mask)

    def test_separate_tracks_skip_intervening_streets_and_share_one_blocker(self):
        tracks = shapely.MultiPolygon([shapely.box(0, 0, 5, 10), shapely.box(95, 0, 100, 10)])
        middle = [shapely.box(x, 2, x + 1, 5) for x in range(10, 90, 2)]
        shared = shapely.box(-1, 6, 101, 7)
        ring = shapely.box(93, 1, 98, 5).difference(shapely.box(96, 2, 97, 4))
        tangent = shapely.box(5, 1, 6, 3)
        mask = shapely.MultiPolygon([ring, *middle, shared, tangent])
        selected = _route_mask(tracks, mask)
        self.assertEqual(selected.wkb, shapely.MultiPolygon([ring, shared, tangent]).wkb)
        self.assertTrue(tracks.difference(selected).equals(tracks.difference(mask)))
        self.assertTrue(_route_mask(tracks, shapely.MultiPolygon(middle)).is_empty)

    def test_dense_track_queries_keep_the_bounded_tile_filter(self):
        tracks = shapely.MultiPolygon([shapely.box(0, y, 2000, y + 1) for y in range(0, 1600, 2)])
        streets = shapely.MultiPolygon([shapely.box(x, 0, x + 1, 1600) for x in range(0, 1600, 2)])
        with patch.object(shapely, "STRtree", side_effect=AssertionError):
            self.assertIs(_route_mask(tracks, streets), streets)

    def test_regional_unpaved_routes_preserve_paved_crossings_and_path_priority(self):
        features = [
            (shapely.LineString([(x, -8), (x, 8)]), {"class": "path" if x % 20 else "service", "surface": "asphalt"})
            for x in range(0, 400, 10)
        ]
        features.extend([
            (shapely.LineString([(-5, 0), (25, 0)]), {"class": "track", "surface": "dirt"}),
            (shapely.LineString([(5, -6), (15, 6)]), {"class": "path", "surface": "gravel"}),
        ])
        domain = shapely.box(-10, -10, 410, 10)
        with patch("outshine.terrain.ground_surface._route_mask", side_effect=lambda _, mask: mask):
            expected = regional.at_grade_routes(features, domain, focal=1000.)
        actual = regional.at_grade_routes(features, domain, focal=1000.)
        for name, surface in expected.items():
            self.assertTrue(actual[name].equals(surface), name)
        self.assertGreater(actual["unpaved road"].area, 0)
        self.assertGreater(actual["unpaved path"].area, 0)

    def test_local_route_union_skips_remote_surfaces_after_layout(self):
        domain = shapely.box(0, 0, 10, 10)
        crossing = shapely.box(-2, 2, 12, 3)
        touching = shapely.box(10, 6, 11, 7)
        remote = [shapely.box(x, 0, x + 1, 4) for x in range(20, 160, 2)]
        areas = [crossing, touching, *remote]
        with patch.object(shapely, "union_all", wraps=shapely.union_all) as union:
            result = clip_route_areas(areas, domain)
            self.assertEqual(list(union.call_args_list[0].args[0]), [crossing, touching])
        self.assertTrue(result.equals(crossing.intersection(domain)))
        self.assertTrue(clip_route_areas(remote, domain).is_empty)
        for shapes, window, grid in (
            (areas, domain, .25),
            (shapely.set_precision(areas, .25), domain, None),
            (areas, shapely.set_precision(domain, .25), None),
        ):
            with patch.object(shapely, "union_all", wraps=shapely.union_all) as union:
                clip_route_areas(shapes, window, grid_size=grid)
                self.assertEqual(len(union.call_args_list[0].args[0]), len(areas))

    def test_disconnected_route_groups_keep_overlaps_holes_and_edge_contacts(self):
        groups = [
            shape for x in range(0, 320, 10)
            for shape in (
                shapely.box(x, 0, x + 7, 7).difference(shapely.box(x + 1, 1, x + 3, 3)),
                shapely.box(x + 5, 4, x + 8, 9),
            )
        ]
        domain = shapely.box(1.5, -1, 310, 8)
        expected = clip_route_areas(groups, domain)
        actual = clip_route_areas(groups, domain, regional=True)
        self.assertTrue(actual.equals(expected))
        self.assertTrue(actual.is_valid)
        self.assertTrue(actual.geom_type.endswith("Polygon"))
        fixed = shapely.set_precision(groups, 0.5)
        with patch.object(shapely, "disjoint_subset_union_all", side_effect=AssertionError):
            for shapes, grid in ((fixed, None), (groups, .25)):
                reference = clip_route_areas(shapes, domain, grid_size=grid)
                result = clip_route_areas(shapes, domain, grid_size=grid, regional=True)
                self.assertEqual(reference.wkb, result.wkb)

    @skipIf(shapely.geos_version < (3, 12, 0), "requires disjoint subset union")
    def test_regional_walks_drop_collapsed_ends_before_clipping(self):
        walks = [shapely.box(x, 0, x + 1, 4) for x in range(0, 128, 2)]
        walks[0] = walks[0].difference(shapely.box(.2, 1, .8, 2))
        end = shapely.LineString([(1, 2), (1.5, 2)])
        domain = shapely.box(-1, -1, 120, 3)
        expected = clip_route_areas(walks, domain)
        with patch("outshine.terrain.ground_surface.clip_route_surface", wraps=regional.clip_route_surface) as clip:
            result = clip_route_areas([*walks, end], domain, regional=True)
        self.assertEqual(clip.call_args.args[0].geom_type, "MultiPolygon")
        self.assertTrue(result.is_valid)
        self.assertTrue(result.equals(expected))

    def test_regional_clip_skips_interior_walks_and_keeps_holes_and_split_parts(self):
        walks = [shapely.box(x, 0, x + 2, 4) for x in range(0, 256, 4)]
        walks[0] = walks[0].difference(shapely.box(.5, 1, 1.5, 3))
        # One path crosses a hole in the clipping domain, another only touches it.
        domain = shapely.box(-1, -1, 256, 6).difference(shapely.box(3, 1, 7, 3))
        network = shapely.MultiPolygon([*walks, shapely.box(256, 0, 257, 4)])
        expected = regional.clip_route_surface(network, domain)
        with patch.object(shapely, "intersection", wraps=shapely.intersection) as cut:
            clipped = regional.clip_route_surface(network, domain, regional=True)
            self.assertEqual(len(cut.call_args.args[0]), 2)
        self.assertTrue(clipped.is_valid)
        self.assertTrue(clipped.equals(expected))
        self.assertEqual(clipped.geoms[0].wkb, walks[0].wkb)
        self.assertEqual(len(clipped.geoms), 65)
        with patch.object(shapely, "intersection", side_effect=AssertionError):
            full = regional.clip_route_surface(network, shapely.box(-2, -2, 258, 8), regional=True)
        self.assertIs(full, network)

    def test_dissolved_route_tile_cut_skips_union_and_drops_isolated_touch(self):
        tile = shapely.box(0, 0, 10, 10)
        routes = dict.fromkeys(regional.ROUTE_MATERIALS, shapely.Polygon())
        routes["road"] = shapely.MultiPolygon([shapely.box(-2, 1, 6, 3), shapely.box(8, 6, 12, 7)])
        with patch.object(shapely, "union_all", side_effect=AssertionError):
            result = regional.clipped_routes(routes, tile, cache=None)
        self.assertEqual(result[regional.ROUTE_MATERIALS.index("road")].area, 14)
        routes["road"] = shapely.MultiPolygon([shapely.box(-2, 1, 6, 3), shapely.box(10, 6, 12, 7)])
        result = regional.clipped_routes(routes, tile, cache=None)
        self.assertTrue(result[regional.ROUTE_MATERIALS.index("road")].equals(shapely.box(0, 1, 6, 3)))

    def test_route_cuts_keep_empty_materials_and_follow_the_tile_and_layout(self):
        routes = dict.fromkeys(regional.ROUTE_MATERIALS, shapely.Polygon())
        tile = shapely.box(0, 0, 10, 10)
        routes["sidewalk"] = shapely.box(-2, 2, 12, 3)

        def cuts(bounds):
            parts = regional.clipped_routes(routes, bounds, cache=self.cache)
            return dict(zip(regional.ROUTE_MATERIALS, parts, strict=True))

        self.assertTrue(cuts(tile)["sidewalk"].equals(shapely.box(0, 2, 10, 3)))
        with patch.object(regional, "clip_route_surface", side_effect=AssertionError):
            self.assertTrue(cuts(tile)["road"].is_empty)
        routes["road"] = shapely.box(-2, 0, 12, 2)
        self.assertEqual(cuts(tile)["road"].area, 20)
        self.assertEqual(cuts(shapely.box(0, 0, 5, 5))["road"].area, 10)
        routes["road"] = shapely.set_precision(routes["road"], 0.25)
        for _ in range(2):
            fixed = cuts(shapely.set_precision(tile, 0.25))
            self.assertEqual(shapely.get_precision(fixed["road"]), 0.25)

    def test_independent_bank_distances_preserve_overlaps_holes_and_collapsed_walls(self):
        courtyard = shapely.box(-8, -8, 8, 8) - shapely.box(-3, -3, 3, 3)
        road = shapely.box(-10, -1, 10, 1)
        lots = [shapely.box(x, 4, x + 3, 6) for x in range(0, 60, 2)]
        shapes = [courtyard, road, *lots, shapely.LineString([(0, 2), (1, 2)]),
                  shapely.box(0, 2, 1, 2.0000001)]
        reference = regional.tile_reservation(shapes, cache=None, grid_size=1e-6, areas_only=True)
        xy = np.random.default_rng(3491).uniform((-15, -15), (80, 15), (5000, 2))
        xy[:7] = [[0, 2], [0, 1], [0, 0], [3, 0], [10, 5], [4, 4], [80, 0]]
        points = shapely.points(xy)
        expected = np.minimum(shapely.distance(reference, points), SHORE_REACH_M)
        with patch.object(shapely, "union_all", side_effect=AssertionError):
            obstacles = regional.bank_obstacles(shapes, cache=self.cache)
            with patch.object(shapely, "set_precision", side_effect=AssertionError):
                cached = regional.bank_obstacles(shapes, cache=self.cache)
            self.assertEqual(cached.wkb, obstacles.wkb)
            protection = ShoreProtection(cached, independent=True)
            grade = shore_grade((), courtyard, protection)
            for samples in (points, None):
                gaps = grade.protection.gaps(xy, points=samples)
                np.testing.assert_allclose(np.minimum(gaps, SHORE_REACH_M), expected, atol=1e-6, rtol=0)
            self.assertEqual(gaps[0], 1.)
            self.assertTrue(np.isinf(gaps[6]))
        changed = regional.bank_obstacles([*shapes, shapely.box(0, 1, 2, 3)], cache=self.cache)
        self.assertEqual(ShoreProtection(changed, independent=True).gaps(xy[:1])[0], 0)
        empty = regional.bank_obstacles([shapes[-2]], cache=None)
        self.assertTrue(np.isinf(ShoreProtection(empty, independent=True).gaps(xy)).all())

    def test_bank_protection_caches_only_areas_independently_of_line_reservations(self):
        shapes = [shapely.box(0, 0, 5, 5), shapely.LineString([(2, 2), (8, 8)])]
        full = regional.tile_reservation(shapes, cache=self.cache)
        self.assertEqual(full.geom_type, "GeometryCollection")
        area = regional.tile_reservation(shapes, cache=self.cache, areas_only=True)
        self.assertTrue(area.equals(shapes[0]))
        with patch.object(shapely, "union_all", side_effect=AssertionError):
            warm = regional.tile_reservation(shapes, cache=self.cache, areas_only=True)
            self.assertEqual(warm.wkb, area.wkb)
            self.assertEqual(regional.tile_reservation(shapes, cache=self.cache).wkb, full.wkb)

    def test_reservations_follow_live_obstacles_margin_and_precision(self):
        shapes = list(self.areas.values())
        for options in ({"margin": 2.0}, {"margin": 1.0}, {"grid_size": 1e-6}, {}):
            expected = regional.tile_reservation(shapes, cache=None, **options)
            cold = regional.tile_reservation(shapes, cache=self.cache, **options)
            with patch.object(shapely, "union_all", side_effect=AssertionError):
                warm = regional.tile_reservation(shapes, cache=self.cache, **options)
            self.assertEqual(cold.wkb, expected.wkb)
            self.assertEqual(warm.wkb, expected.wkb)
        self.assertEqual(len(list(self.cache.glob("*.npz"))), 4)
        shapes.append(shapely.box(1, 0, 2, 1))
        changed = regional.tile_reservation(shapes, cache=self.cache)
        self.assertEqual(changed.area, expected.area + 1)

    def test_sparse_rock_repair_keeps_the_entire_connected_building(self):
        # Selecting one of sixteen blocks before choosing the repair algorithm
        # would switch to direct GEOS repair and could change buffered corners.
        lots = shapely.MultiPolygon([
            shapely.box(i, y, i + 1, y + 1) for y in range(0, 160, 10) for i in range(8)
        ])
        windows = [shapely.box(-1, -1, 1, 1)]
        full = regional.repaired_footprints([lots], cache=self.cache)
        sparse = regional.repaired_footprints([lots], cache=self.cache, windows=windows)
        self.assertTrue(sparse[0].covers(shapely.Point(7.5, .5)))
        self.assertFalse(sparse[0].intersects(shapely.Point(.5, 10.5)))
        other = regional.repaired_footprints([lots], cache=self.cache, windows=[shapely.box(0, 10, 1, 11)])
        self.assertTrue(other[0].covers(shapely.Point(.5, 10.5)))

        def reserve(shapes):
            return regional.relief_reservation(shapes, np.zeros((1, 2)), margin=.5, fade=.5, cache=self.cache)

        self.assertEqual(reserve(sparse).wkb, reserve(full).wkb)

    def test_sparse_relief_keeps_entire_near_parts_through_the_fade(self):
        near = shapely.box(4, -1, 40, 1)
        far = shapely.box(90, 90, 91, 91)
        nested = shapely.GeometryCollection([shapely.MultiPolygon([near, far])])
        line = shapely.LineString([(-5, -1), (-5, 1)])
        samples = np.array([[0., 0.], [3., 0.]])
        shapes = [nested, line]
        local = regional.relief_reservation(shapes, samples, margin=2., fade=3., cache=self.cache)
        full = regional.tile_reservation(shapes, margin=2., cache=self.cache)
        self.assertTrue(local.covers(near))
        self.assertTrue(local.covers(line))
        self.assertFalse(local.intersects(far))
        self.assertTrue(full.covers(far))
        points = shapely.points(samples)
        np.testing.assert_array_equal(shapely.distance(local, points), shapely.distance(full, points))
        with patch.object(regional, "tile_reservation", side_effect=AssertionError):
            empty = regional.relief_reservation(shapes, samples[:0], margin=2., fade=3., cache=None)
            self.assertTrue(empty.is_empty)

    def test_dense_margins_preserve_clearances_and_unreserved_gaps(self):
        x, y = np.indices((18, 18)).reshape(2, -1) * 3.0
        keep = (x < 18) | (x > 33) | (y < 18) | (y > 33)
        lots = shapely.box(x[keep], y[keep], x[keep] + 1, y[keep] + 1)
        banks = shapely.linestrings(np.stack((
            np.column_stack((x, y)), np.column_stack((x + 1, y + 0.5)),
        ), axis=1))[keep]
        probes = np.random.default_rng(11).uniform(-3, 55, (4096, 2))
        for shapes in (lots, banks):
            expected = shapely.union_all(shapes).buffer(2, quad_segs=2)
            with patch.object(shapely, "buffer", wraps=shapely.buffer) as buffer:
                result = regional.tile_reservation(shapes, cache=self.cache, margin=2)
                self.assertEqual(len(buffer.call_args.args[0]), len(shapes))
            self.assertTrue(result.is_valid)
            self.assertFalse(result.intersects(shapely.Point(25, 25)))
            self.assertLess(result.symmetric_difference(expected).area, 1e-8)
            np.testing.assert_array_equal(
                shapely.intersects_xy(result, *probes.T), shapely.intersects_xy(expected, *probes.T),
            )
            warm = regional.tile_reservation(shapes, cache=self.cache, margin=2)
            self.assertEqual(warm.wkb, result.wkb)

    @skipIf(shapely.geos_version < (3, 12, 0), "requires GEOS disjoint subset union")
    def test_separate_obstacle_groups_keep_holes_lines_and_overlapping_margins(self):
        x, y = np.indices((24, 24)).reshape(2, -1) * 10.
        lots = shapely.box(x, y, x + 4, y + 4)
        court = shapely.box(-30, 0, -10, 20).difference(shapely.box(-26, 4, -14, 16))
        line = shapely.LineString([(0, -12), (20, -12)])
        shapes = [
            shapely.GeometryCollection([shapely.multipolygons(lots), line]),
            shapely.box(3, 1, 7, 3), court,
        ]
        expected = regional._reservation_margin(shapely.union_all(shapes), 2.)
        with patch.object(shapely, "disjoint_subset_union_all", wraps=shapely.disjoint_subset_union_all) as union:
            actual = regional.tile_reservation(shapes, cache=self.cache, margin=2.)
            union.assert_called_once()
        self.assertTrue(actual.is_valid)
        self.assertTrue(actual.covers(line))
        self.assertTrue(actual.covers(shapely.Point(8.5, 2)))
        self.assertFalse(actual.intersects(shapely.Point(-20, 10)))
        self.assertLess(actual.symmetric_difference(expected).area, 1e-8)
        probes = np.random.default_rng(93).uniform(-32, 245, (8000, 2))
        np.testing.assert_array_equal(
            shapely.intersects_xy(actual, *probes.T), shapely.intersects_xy(expected, *probes.T),
        )
        with patch.object(regional, "obstacle_union", side_effect=AssertionError):
            warm = regional.tile_reservation(shapes, cache=self.cache, margin=2.)
            self.assertEqual(warm.wkb, actual.wkb)

    def test_dense_stacks_and_nested_fixed_precision_keep_the_general_union(self):
        stack = [shapely.box(0, 0, 3, 4)] * 520
        x = np.arange(520) * 9.
        fixed = shapely.set_precision(shapely.box(x, 0, x + 4, 3), 0.25)
        with patch.object(shapely, "disjoint_subset_union_all", side_effect=AssertionError):
            for shapes in (stack, [shapely.GeometryCollection(fixed)]):
                expected = shapely.union_all(shapes)
                actual = regional.obstacle_union(shapes)
                self.assertEqual(actual.wkb, expected.wkb)
                self.assertEqual(shapely.get_precision(actual), shapely.get_precision(expected))

    def test_connected_streets_keep_open_courtyards_and_separate_inner_lots(self):
        x, y = np.indices((16, 16)).reshape(2, -1) * 12.0
        yards = shapely.box(x + 1, y + 1, x + 11, y + 11)
        yards[0] = shapely.box(1, 1, 3, 11)
        streets = shapely.box(0, 0, 192, 192).difference(shapely.coverage_union_all(yards))
        lots = shapely.box(x + 5, y + 5, x + 6, y + 6)
        obstacles = shapely.union_all([streets, *lots[1:]])
        margin = 1.6
        # The number of isolated lots alone underestimates the street margins.
        self.assertLess(8 * len(obstacles.geoms) * margin**2, 192**2)
        expected = obstacles.buffer(margin, quad_segs=2)
        with patch.object(shapely, "buffer", wraps=shapely.buffer) as buffer:
            result = regional._reservation_margin(obstacles, margin)
            self.assertTrue(any(call.args[1] == -margin for call in buffer.call_args_list))
        self.assertTrue(result.is_valid)
        self.assertLess(result.symmetric_difference(expected).area, 1e-8)
        self.assertTrue(result.contains(shapely.Point(2, 6)))
        self.assertTrue(result.contains(shapely.Point(17.5, 17.5)))
        self.assertFalse(result.contains(shapely.Point(21, 21)))

    def test_sparse_or_fixed_grid_margins_keep_the_single_buffer(self):
        x = 4 * np.arange(256)
        shapes = shapely.box(x, 0, x + 1, 1)
        for areas, margin in (
            (shapes, 0.125),
            (shapely.set_precision(shapes, 0.125), 3.0),
            (shapes, -0.25),
        ):
            expected = shapely.union_all(areas).buffer(margin, quad_segs=2)
            result = regional.tile_reservation(areas, cache=None, margin=margin)
            self.assertEqual(result.wkb, expected.wkb)
            self.assertEqual(shapely.get_precision(result), shapely.get_precision(expected))

    def test_reservations_recover_from_truncation_and_preserve_fixed_precision(self):
        shapes = list(self.areas.values())
        expected = regional.tile_reservation(shapes, cache=self.cache)
        (slot,) = self.cache.glob("*.npz")
        slot.write_bytes(b"broken")
        self.assertEqual(regional.tile_reservation(shapes, cache=self.cache).wkb, expected.wkb)
        snapped = shapely.set_precision(shapes, 0.125)
        for _ in range(2):
            result = regional.tile_reservation(snapped, cache=self.cache)
            self.assertEqual(shapely.get_precision(result), 0.125)

    def test_warm_view_reuses_cuts_but_binds_live_terrain_and_materials(self):
        self.draw()
        self.vertices = self.vertices.copy()
        self.names[5] = "paving"
        expected = self.draw(cached=False)
        self.assertTrue(any(v is self.vertices for _, v, _ in expected))
        self.assertTrue(any(v is not self.vertices for _, v, _ in expected))
        with patch.object(regional, "partition_triangles", side_effect=AssertionError):
            self.check_parts(self.draw(), expected)

    def test_track_contours_follow_the_footprint_axis_and_tyres(self):
        area = shapely.box(-4, -2, 4, 2)
        axis = shapely.LineString([(-4, 0), (4, 0)])
        tyre = shapely.LineString([(-4, 0.7), (4, 0.7)])
        tracks = NativeTracks(area, tyre, axis)
        expected = tracks.partition_edges().wkb
        self.assertEqual(tracks.partition_edges(cache=self.cache).wkb, expected)
        with patch.object(NativeTracks, "breaks", side_effect=AssertionError):
            self.assertEqual(tracks.partition_edges(cache=self.cache).wkb, expected)
        for changed in (
            NativeTracks(area.buffer(1), tyre, axis),
            NativeTracks(area, tyre.offset_curve(0.3), axis),
            NativeTracks(area, tyre, axis.offset_curve(-0.1)),
        ):
            result = changed.partition_edges(cache=self.cache).wkb
            self.assertNotEqual(result, expected)
            self.assertEqual(result, changed.partition_edges().wkb)

    def test_track_selection_retains_chains_beyond_the_road_and_skips_remote_spurs(self):
        # The middle three strips form one interacting group, including
        # two outside the fitted road bounds. The fifth is independent.
        offsets = [-20., 0., 2.6, 5.2, 12., 20.]
        area = shapely.MultiPolygon([shapely.box(x, 0, x + 2, 1) for x in offsets])
        axis = shapely.MultiLineString([[(x, .5), (x + 2, .5)] for x in offsets])
        tyres = shapely.MultiLineString([[(x, .35), (x + 2, .35)] for x in offsets])
        tracks = NativeTracks(area, tyres, axis)
        # An unreferenced vertex must not expand the road to the remote spur.
        vertices = np.vstack((self.vertices, [13., .5, 0.]))
        selected = tracks.for_road_meshes([(vertices, self.quads)])
        self.assertEqual(selected.footprint.bounds, area.bounds)
        for group in (selected.footprint, selected.tyres, selected.axis):
            self.assertEqual([part.bounds[0] for part in group.geoms], [-20., 0., 2.6, 5.2, 20.])

        def draw(network):
            return native_track_surfaces(self.vertices, self.quads, network, network.partition_edges())

        self.check_parts(draw(selected), draw(tracks))
        self.assertIsNone(tracks.for_road_meshes([(self.vertices + 100, self.quads)]))
        self.assertIsNone(tracks.for_road_meshes([(self.vertices, self.quads[:0])]))

    def test_visible_panels_keep_complete_nearby_tyres_in_a_connected_network(self):
        # Two panels see separate pieces of one connected footprint. The
        # narrow tyre just outside the first panel still influences its wear.
        footprint = shapely.box(-15, -5, 215, 5)
        axis = shapely.LineString([(-15, .5), (215, .5)])
        runs = [[(x, .2), (x + 1, .2)] for x in range(4, 205, 2)]
        runs.append([(50, 3.), (51, 3.)])
        runs.extend([[(-12, .7), (3, .7)], [(0, 1.53), (2, 1.53)], [(0, 1.56), (2, 1.56)]])
        network = NativeTracks(footprint, shapely.MultiLineString(runs), axis)
        mesh = self.vertices, self.quads
        other = self.vertices + [100., 0., 0.], self.quads
        self.assertIs(network.for_road_meshes([mesh, other]), network)
        selected = network.for_road_meshes([mesh, other], visible_only=True)
        self.assertIs(selected.footprint, footprint)
        self.assertIs(selected.axis, axis)
        self.assertEqual(selected.tyres.bounds, network.tyres.bounds)
        self.assertLess(len(selected.tyres.geoms), 10)
        self.assertIn(shapely.LineString(runs[-3]), selected.tyres.geoms)
        self.assertIn(shapely.LineString(runs[-2]), selected.tyres.geoms)
        self.assertIn(shapely.LineString([(100, .2), (101, .2)]), selected.tyres.geoms)
        self.assertNotIn(shapely.LineString(runs[-1]), selected.tyres.geoms)

        def draw(tracks, vertices, faces):
            return native_track_surfaces(vertices, faces, tracks, tracks.partition_edges(cache=self.cache))

        for vertices, faces in (mesh, other):
            self.check_parts(draw(selected, vertices, faces), draw(network, vertices, faces))
            pressure = np.ones(len(vertices))
            np.testing.assert_array_equal(
                selected.vegetation_blend(vertices, pressure), network.vegetation_blend(vertices, pressure),
            )

    def test_track_cuts_reuse_fitted_planes_until_the_wheel_path_moves(self):
        def draw(y, cache):
            axis = shapely.LineString([(0., y), (2., y)])
            tracks = NativeTracks(shapely.box(0., 0., 1.75, 1.), axis, axis)
            return list(native_track_surfaces(
                self.vertices, self.quads, tracks, axis, cache=cache,
            ))

        expected = draw(0.5, None)
        self.check_parts(draw(0.5, self.cache), expected)
        with patch.object(regional, "partition_triangles", side_effect=AssertionError):
            self.check_parts(draw(0.5, self.cache), expected)
        self.check_parts(draw(0.25, self.cache), draw(0.25, None))
        self.assertEqual(len(list(self.cache.glob("*.npz"))), 2)

    def test_refitted_heights_priority_and_new_bank_stations_replace_old_cuts(self):
        self.draw()
        self.vertices[0, 2] += 1
        self.check_parts(self.draw(), self.draw(cached=False))
        self.areas = dict(reversed(self.areas.items()))
        self.check_parts(self.draw(), self.draw(cached=False))
        breaks = [shapely.LineString([(0, 0.5), (2, 0.5)])]
        self.check_parts(
            self.draw(breaks=breaks), self.draw(cached=False, breaks=breaks)
        )

    def test_banks_and_terrain_survive_independently_and_rebuild_truncated_files(self):
        self.draw()
        self.draw(cover_base=0)
        slots = list(self.cache.glob("*.npz"))
        self.assertEqual(len(slots), 2)
        for slot in slots:
            slot.write_bytes(slot.read_bytes()[:20])
        for base in (None, 0):
            self.check_parts(
                self.draw(cover_base=base), self.draw(cached=False, cover_base=base)
            )

    def test_cold_writes_share_an_inventory_until_an_external_change(self):
        field = np.arange(32)

        def store(name):
            partition_cache.store_partition(self.cache / f"{name}.npz", name, field=field)

        with patch.object(partition_cache, "scandir", wraps=partition_cache.scandir) as scans:
            for i in range(20):
                store(str(i))
            self.assertEqual(scans.call_count, 1)
            # Another producer publishes a record outside this writer.
            path = self.cache / "outside.npz"
            np.savez(path, field=np.arange(4096))
            os.utime(path, (1, 1))
            stamp = self.cache.stat().st_mtime_ns
            os.utime(self.cache, ns=(stamp, stamp + 2_000_000_000))
            budget = sum(p.stat().st_size for p in self.cache.glob("*.npz"))
            with patch.object(partition_cache, "_CACHE_BYTES", budget):
                store("next")
            self.assertEqual(scans.call_count, 2)
            self.assertFalse(path.exists())
            self.assertTrue((self.cache / "next.npz").exists())

    def test_revisiting_a_view_protects_its_cuts_when_storage_fills(self):
        from os import utime

        self.draw()
        (original,) = self.cache.glob("*.npz")
        budget = original.stat().st_size * 2
        with patch.object(partition_cache, "_CACHE_BYTES", budget):
            self.vertices[:, 2] += 1
            self.draw()
            (other,) = set(self.cache.glob("*.npz")) - {original}
            utime(original, (1, 1))
            utime(other, (2, 2))
            self.vertices[:, 2] -= 1
            self.draw()
            self.vertices[:, 2] += 2
            self.draw()
            self.assertTrue(original.exists())
            self.assertFalse(other.exists())
            self.assertLessEqual(
                sum(p.stat().st_size for p in self.cache.glob("*.npz")), budget
            )

    def test_replacing_a_record_only_needs_space_for_its_growth(self):
        from os import utime

        first, second = self.cache / "first.npz", self.cache / "second.npz"
        field = np.arange(128)
        partition_cache.store_partition(first, "first", field=field)
        partition_cache.store_partition(second, "second", field=field)
        utime(first, (1, 1))
        utime(second, (2, 2))
        budget = first.stat().st_size + second.stat().st_size
        with patch.object(partition_cache, "_CACHE_BYTES", budget):
            partition_cache.store_partition(second, "second", field=field + 1)
            self.assertTrue(first.exists())
            with np.load(second, allow_pickle=False) as data:
                np.testing.assert_array_equal(data["field"], field + 1)
            partition_cache.store_partition(second, "second", field=np.arange(129))
            self.assertFalse(first.exists())
            self.assertLessEqual(second.stat().st_size, budget)

    def test_oversized_partitions_still_render_without_writing(self):
        with patch.object(partition_cache, "_CACHE_BYTES", 1):
            self.check_parts(self.draw(), self.draw(cached=False))
        self.assertFalse(list(self.cache.iterdir()))
