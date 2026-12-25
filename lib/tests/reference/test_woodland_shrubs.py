import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.mesh_buffers import combine_meshes
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.plant_sites import scatter_mesh
from outshine.vegetation.plants.maireana.pyramidata import FOLIAGE, black_bluebush
from outshine.vegetation.understory import fern, woodland_cover
from outshine.vegetation.woodland_shrubs import (
    prototype,
    shrub_batches,
    shrub_mesh,
    shrub_plan,
    woodland_shrubs,
)


class WoodlandShrubsTest(unittest.TestCase):
    def test_shoot_batches_keep_individual_axis_geometry_and_order(self):
        plan = shrub_plan(False, 0)
        stem, limbs, shoots = plan.levels
        # The last seven of 135 shoots start a second tube batch.
        plan = replace(plan, levels=(stem, limbs, replace(shoots, branches=15)))
        rows = plan.tables(sum(plan.axis_counts), sum(plan.leaf_counts))
        parts = []
        for i, path in enumerate(rows["axis_paths"]):
            order = np.count_nonzero(path >= 0)
            segments, sides = ((6, 5), (3, 5), (2, 3))[order]
            tube = axis_mesh(
                rows["axis_lengths"][i], rows["axis_bends"][i], *rows["axis_radii"][i], segments, sides,
            )
            vertices = tube["vertices"] @ rows["axis_frames"][i].T + rows["axis_origins"][i]
            parts.append((vertices, tube["faces"]))
        meshes, _ = shrub_mesh(plan, "wood", "leaf", wood_orders=3)
        for actual, expected in zip(meshes["wood"], combine_meshes(parts), strict=True):
            np.testing.assert_array_equal(actual, expected, strict=True)

    def test_grouped_shrub_keeps_limbs_unless_wood_is_explicitly_omitted(self):
        plan = shrub_plan(True, 1)
        coarse, _ = shrub_mesh(plan, "wood", "leaf", leaf_group=16)
        explicit, _ = shrub_mesh(plan, "wood", "leaf", leaf_group=16, wood_orders=2)
        bare, _ = shrub_mesh(plan, "wood", "leaf", leaf_group=16, wood_orders=0)
        self.assertEqual(list(bare), ["leaf"])
        for name, mesh in coarse.items():
            for actual, expected in zip(mesh, explicit[name], strict=True):
                np.testing.assert_array_equal(actual, expected, strict=True)
        for actual, expected in zip(bare["leaf"], coarse["leaf"], strict=True):
            np.testing.assert_array_equal(actual, expected, strict=True)

    def test_shrub_refinement_keeps_the_same_shoots_and_leaf_nodes(self):
        for sapling in (False, True):
            for form in (False, True):
                plan = shrub_plan(sapling, form)
                rows = plan.tables(sum(plan.axis_counts), sum(plan.leaf_counts))
                fine, reach = prototype(sapling, form, True)
                coarse, reduced = prototype(sapling, form, False)
                self.assertLessEqual(reduced, reach + 1e-12)
                for a, b in zip(fine["shrub wood"], coarse["shrub wood"], strict=True):
                    np.testing.assert_array_equal(a, b)
                name = "sapling leaves" if sapling else "shrub leaves"
                leaves = fine[name][0].reshape(len(rows["leaf_ids"]), -1, 3)
                simple = coarse[name][0].reshape(len(leaves), -1, 3)
                np.testing.assert_allclose(leaves[:, 2], rows["leaf_nodes"], atol=1e-12)
                np.testing.assert_allclose(leaves[:, -1], simple[:, -1])
                np.testing.assert_allclose(leaves[:, 2], simple[:, 1])
                lengths = np.linalg.norm(leaves[:, -1] - leaves[:, 2], axis=1)
                self.assertGreater(np.ptp(lengths), 0.015)
                areas = []
                for vertices, faces in (fine[name], coarse[name]):
                    a, b, c = vertices[faces].transpose(1, 0, 2)
                    areas.append(np.linalg.norm(np.cross(b - a, c - a), axis=1).sum() / 2)
                self.assertAlmostEqual(areas[1] / areas[0], 1., delta=0.04)

    def test_shrub_at_path_edge_reserves_the_fine_crown_from_both_views(self):
        _, reach = prototype(False, True, True)
        _, reduced = prototype(False, True, False)
        xy = np.array([[reach + 0.01, 0.], [(reach + reduced) / 2, 1.]])
        marks = np.tile([0.1, 0.5 + (1 - 0.66) / 1.5, 0.], (2, 1))
        source = SimpleNamespace(lon=0., lat=0., metres=np.array([1e5, 1e5]))
        with patch("outshine.vegetation.woodland_shrubs.tile_sites", return_value=[(xy, marks)]):
            views = []
            for distance in (2., 16.):
                batch, = shrub_batches(
                    lambda points: np.zeros(len(points)), source, shapely.box(0, -5, 5, 5),
                    np.array([distance, 0., 1.7]), 4,
                )
                views.append(batch)
        near, far = views
        self.assertEqual(len(near[3]), 1)
        np.testing.assert_array_equal(near[3], far[3])
        self.assertGreater(len(near[2]["shrub leaves"][1]), len(far[2]["shrub leaves"][1]))

    def test_only_the_smaller_fern_fits_beside_a_paved_walk(self):
        ground = np.array([[-5, -5, 0], [5, -5, 0], [5, 5, 0], [-5, 5, 0]])
        mesh = ground, [(0, 1, 2), (0, 2, 3)]
        source = SimpleNamespace(lon=0.0, lat=0.0, metres=np.array([1e5, 1e5]))
        candidates = np.array([[-0.5, -1], [-0.5, 1]])
        marks = np.array([[0.1, 0, 0], [0.1, 0.99, 0]])
        with patch(
            "outshine.vegetation.understory.tile_sites",
            return_value=[(candidates, marks)],
        ):
            def batch(scatter=None):
                result, = woodland_cover(
                    mesh, source, shapely.box(-5, -5, 0, 5), np.array([0, 0, 1.7]), 4,
                    low_cover=False, scatter=scatter,
                )
                return result

            name, points, faces = batch()
            _, template, anchors, yaw, scale = batch(lambda *args: args)
        self.assertEqual(name, "woodland ferns")
        self.assertIs(template, fern())
        self.assertEqual(len(anchors), 1)
        placed, indices = scatter_mesh(template, anchors, yaw, scale)
        np.testing.assert_array_equal(placed, points)
        np.testing.assert_array_equal(indices, faces)
        self.assertEqual(len(points), len(fern()[0]))
        self.assertTrue((points[:, :2] < 0).all())

    def test_bluebush_detail_switch_preserves_wood_and_leaf_area(self):
        for variant in range(4):
            with self.subTest(variant=variant):
                coarse, _ = black_bluebush(variant, False)
                fine, _ = black_bluebush(variant, True)
                for actual, expected in zip(
                    coarse["dune shrub wood"], fine["dune shrub wood"], strict=True
                ):
                    np.testing.assert_array_equal(actual, expected)
                areas, side_areas, counts = [], [], []
                for vertices, faces in (coarse[FOLIAGE], fine[FOLIAGE]):
                    a, b, c = vertices[faces].transpose(1, 0, 2)
                    triangle_areas = 0.5 * np.cross(b - a, c - a)
                    areas.append(np.linalg.norm(triangle_areas, axis=1).sum())
                    side_areas.append(np.abs(triangle_areas[:, :2]).sum(axis=0))
                    counts.append(len(faces))
                self.assertGreater(areas[1], 0.32)
                self.assertLess(counts[0], counts[1] / 80)
                np.testing.assert_allclose(areas[0], areas[1], rtol=1e-4)
                np.testing.assert_array_less(0.55 * side_areas[1], side_areas[0])

    def test_crowns_leave_the_reserved_path_clear_on_sloping_ground(self):
        xy = np.array([[-5, -5], [7, -5], [7, 5], [-5, 5]])
        ground = np.column_stack((xy, 0.2 * xy[:, 0]))
        mesh = ground, [(0, 1, 2), (0, 2, 3)]
        habitat = shapely.box(-5, -5, 7, 5).difference(shapely.box(0, -5, 2, 5))
        candidates = np.array([[-2.5, 1.0], [-0.05, 1.0], [1.0, 1.0]])
        marks = np.tile([0.1, 0.2, 0.0], (len(candidates), 1))
        source = SimpleNamespace(lon=0.0, lat=0.0, metres=np.array([1e5, 1e5]))
        with patch(
            "outshine.vegetation.woodland_shrubs.tile_sites",
            return_value=[(candidates, marks)],
        ):
            batches = list(
                woodland_shrubs(mesh, source, habitat, np.array([0, 0, 1.7]), 4)
            )
        ((_, _, products, poses),) = batches
        self.assertEqual(len(poses), 1)
        np.testing.assert_allclose(poses[0, :3], [-2.5, 1, -0.525])
        for mesh in products.values():
            vertices, _ = scatter_mesh(mesh, poses[:, :3], poses[:, 3], poses[:, 4])
            self.assertTrue((vertices[:, 0] < -1).all())
