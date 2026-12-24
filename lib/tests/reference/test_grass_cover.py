"""Grass roots follow the rendered terrain, including material cutouts."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.mesh_buffers import SurfaceDraw
from outshine.terrain.ground_surface import surface_elevations
from outshine.vegetation import default_cover
from outshine.vegetation.grass_cover import blades
from outshine.vegetation.grass_season import STRAW_BLADES
from outshine.vegetation.ground_cover import GroundCoverPlan
from outshine.vegetation.meadow import meadow_cover, meadow_tuft, short_tuft
from outshine.vegetation.observed_low import FORB_LEAVES, forb_clump
from outshine.vegetation.open_ground import (
    OpenGroundSample,
    basal_tuft,
    small_shoot,
    tall_grass_tuft,
)
from outshine.vegetation.plant_sites import scatter_mesh
from outshine.world.scene import SceneView


class GrassCoverTest(unittest.TestCase):
    def test_subpixel_grass_folds_keep_the_bend_and_the_root_of_each_blade(self):
        points, faces = basal_tuft()
        strips = small_shoot("grass blades", points, faces)
        self.assertIsNone(small_shoot("grass blades", points.copy(), faces))
        self.assertEqual(len(strips.faces), len(faces) // 2)
        source = points.reshape(-1, 7, 3)
        bent = source[:, :6].reshape(-1, 2, 3, 3).mean(axis=2)
        small = strips.vertices.reshape(-1, 5, 3)
        np.testing.assert_allclose(small[:, 4], source[:, 6])
        np.testing.assert_allclose((small[:, :2] + small[:, 2:4]) * .5, bent, atol=1e-8)
        self.assertTrue(np.all(strips.faces // 5 == np.arange(len(small)).repeat(3)[:, None]))

    def test_each_stature_spans_all_headings_and_each_shape_spans_the_detail_band(self):
        plan = GroundCoverPlan(seed=83, density_m2=16, cell_m=3)
        marks = plan.sites((0, 0), (64, 64), include_ids=False)["marks"]
        turn, detail = default_cover._tuft_variation(marks)
        short = marks[:, 0] < default_cover.SHORT_TUFT_FRACTION
        variant = np.floor(marks[:, 1] * 3)

        def check_spread(values):
            counts, _ = np.histogram(values, bins=12, range=(0, 1))
            np.testing.assert_allclose(counts, len(values) / 12, rtol=0.12)

        for group in (short, ~short):
            check_spread(turn[group] / (2 * np.pi))
        for shape in range(3):
            check_spread(detail[variant == shape])

        # Camera culling can change both the subset and the submission order.
        selected = slice(None, None, -7)
        repeated = default_cover._tuft_variation(marks[selected])
        np.testing.assert_array_equal(repeated, (turn[selected], detail[selected]))

    def test_instancing_preserves_fitted_roots_and_unscattered_meshes(self):
        mesh = short_tuft(0)
        roots = np.array([[1., 2., 3.], [-5., 2., 0.1]])
        yaw = np.array([0.4, -2.])
        scale = np.array([1.2, 0.8])

        def cover(seed, *, scatter):
            yield "grass blades", *scatter(mesh, roots, yaw, scale)
            yield "ground", *mesh

        world = SimpleNamespace(canopy_seed=1, grass_and_understory=cover)
        tuft, ground = SceneView.understory_batches(world)
        _, vertices, faces, poses = tuft
        self.assertIs(vertices, mesh[0])
        self.assertIs(faces, mesh[1])
        actual = scatter_mesh((vertices, faces), poses[:, :3], poses[:, 3], poses[:, 4])
        expected = scatter_mesh(mesh, roots, yaw, scale)
        for got, want in zip(actual, expected, strict=True):
            np.testing.assert_array_equal(got, want)
        np.testing.assert_array_equal(ground[3], [[0., 0., 0., 0., 1.]])

    def test_large_tufts_still_respect_edges_beyond_the_clearance_band(self):
        # Both roots have more than a metre of clearance. The second
        # plant's overhanging leaves would still cross the edge.
        roots = np.array([[0., 0.], [3.75, 0.]])
        marks = np.tile([0., 0.25, 0.01], (2, 1))
        tuft = np.array([[0., 0., 0.], [2., 0., 1.], [0., 0.1, 1.]]), np.array([[0, 1, 2]])
        support = (lambda xy: np.zeros(len(xy)), shapely.box(-5, -5, 5, 5))
        zero = np.zeros(2)
        sample = OpenGroundSample(zero + 1, zero, zero, zero, zero)
        habitat = SimpleNamespace(source=None, seed=1, sample=lambda xy: sample)
        with (
            patch.object(default_cover, "rock_support", return_value=support),
            patch.object(default_cover, "open_ground_sites", return_value=(roots, marks)),
            patch.object(default_cover, "short_tuft", return_value=tuft),
        ):
            [(name, vertices, _)] = default_cover.grass_batches(
                habitat, {}, np.zeros(3), shapely.Polygon(),
                lambda xy: np.zeros(len(xy), dtype=bool), basal_turf=False,
            )
        self.assertEqual(name, "grass blades")
        self.assertEqual(len(vertices), 3)
        np.testing.assert_array_equal(vertices[0], np.zeros(3))

    def test_regional_grass_uses_the_fitted_surface_across_an_offset_window(self):
        def strip(start, stop, name="ground"):
            xy = np.array([[start, -3], [stop, -3], [stop, 3], [start, 3]])
            return SurfaceDraw(name, np.c_[xy, 0.1 * (xy[:, 0] - 250)], np.array([[0, 1, 2, 3]]))

        eye = np.array([248., 0., 1.7])
        local = strip(241, 250)
        surfaces = {"ground": (local.vertices, np.array([[0, 1, 2], [0, 2, 3]]))}
        draws = [
            local, strip(250, 254, "regional wood"), strip(254, 256, "sidewalk"),
            strip(256, 260), strip(260, 261, "regional water"), strip(420, 430),
        ]
        regional = default_cover.regional_grass_support(draws, eye, 250, "ground")
        self.assertEqual(len(regional[1]), 4)
        self.assertIsNone(default_cover.regional_grass_support(draws, np.zeros(3), 250, "ground"))
        along = default_cover.regional_grass_support(
            reversed(draws), np.zeros(3), 250, "ground", np.array([[0., 0.], eye[:2]]),
        )

        def sample(xy):
            zero = np.zeros(len(xy))
            return OpenGroundSample(zero + 1, zero, zero, zero, 0.1 * (xy[:, 0] - 250))

        def sites(source, centre, reach, domain, seed, density):
            xy = np.c_[[248., 250., 252., 255., 258., 260.5], np.zeros(6)]
            picked = xy[shapely.contains_xy(domain, *xy.T)]
            return picked, np.tile([0.51, 0.25, 0.01], (len(picked), 1))

        def grass(extra):
            habitat = SimpleNamespace(source=None, seed=1, sample=sample)
            with patch.object(default_cover, "open_ground_sites", side_effect=sites):
                [(name, vertices, _)] = default_cover.grass_batches(
                    habitat, surfaces, eye, shapely.Polygon(),
                    lambda xy: np.zeros(len(xy), dtype=bool), basal_turf=False, regional=extra,
                )
            self.assertEqual(name, "grass blades")
            return vertices

        local_only = grass(None)
        plants = grass(regional)
        np.testing.assert_allclose(grass(along), plants)
        self.assertEqual(len(plants), 4 * len(local_only))
        for group, east in zip(np.split(plants, 4), (248, 250, 252, 258), strict=True):
            np.testing.assert_allclose(group, local_only + [east - 248, 0, 0.1 * (east - 248)])

    def test_path_edge_keeps_the_same_grass_roots_across_detail_levels(self):
        # Vary clearance and yaw at a straight path edge. Keep the same
        # candidates through the distance fade to isolate the footprint test.
        sites = np.column_stack((-np.linspace(.001, 1., 256), np.zeros(256)))
        marks = np.column_stack((
            np.mod(np.arange(256) * .618, 1), np.mod(np.arange(256) * .417, 1), np.full(256, 1e-5),
        ))
        support = (lambda xy: np.zeros(len(xy)), shapely.box(-5, -5, 0, 5))
        zero = np.zeros(len(sites))
        straw = (np.arange(len(sites)) % 2).astype(float)

        def draw(distance, bunch):
            sample = OpenGroundSample(zero + 1, straw, zero, zero, zero, tall_grass=bunch)
            habitat = SimpleNamespace(source=None, seed=1, sample=lambda xy: sample)
            with (
                patch.object(default_cover, "rock_support", return_value=support),
                patch.object(default_cover, "open_ground_sites", return_value=(sites, marks)),
                patch.object(default_cover, "scatter_mesh", wraps=scatter_mesh) as scatter,
            ):
                batches = list(default_cover.grass_batches(
                    habitat, {}, np.array([0., distance, 1.7]), shapely.Polygon(),
                    lambda xy: np.zeros(len(xy), dtype=bool), basal_turf=False,
                ))
            roots, spikes = [], []
            for (name, vertices, _), call in zip(batches, scatter.call_args_list, strict=True):
                self.assertLess(vertices[:, 0].max(), 0.)
                positions = roots if name in ("grass blades", STRAW_BLADES) else spikes
                positions.extend(call.args[1][:, 0])
            if distance == 5.:
                self.assertTrue(spikes)
            self.assertTrue(set(spikes) <= set(roots))
            self.assertEqual(len(roots), len(set(roots)))
            self.assertTrue(0 < len(roots) < len(sites))
            return sorted(roots)

        for bunch in (0., 1.):
            near = draw(5., bunch)
            for distance in (27., 44., 52.):
                with self.subTest(bunch=bunch, distance=distance):
                    np.testing.assert_array_equal(draw(distance, bunch), near)

    def test_meadow_stature_survives_both_detail_changes(self):
        roots = np.array([[0., 0.]])
        marks = np.array([[0.65, 0.35, 0.01]])
        support = (lambda xy: np.zeros(len(xy)), shapely.box(-5, -5, 5, 5))
        zero = np.zeros(1)
        sample = OpenGroundSample(zero + 1, zero, zero, zero, zero)
        habitat = SimpleNamespace(source=None, seed=1, sample=lambda xy: sample)

        def draw(distance):
            with (
                patch.object(default_cover, "rock_support", return_value=support),
                patch.object(default_cover, "open_ground_sites", return_value=(roots, marks)),
            ):
                [(name, vertices, faces)] = default_cover.grass_batches(
                    habitat, {}, np.array([distance, 0., 0.]), shapely.Polygon(),
                    lambda xy: np.zeros(len(xy), dtype=bool), basal_turf=False,
                )
            self.assertEqual(name, "grass blades")
            return vertices[:, 2].max(), len(faces)

        heights, triangles = zip(*(draw(distance) for distance in (23.9, 24.1, 51.)), strict=True)
        np.testing.assert_allclose(heights, heights[0])
        self.assertGreater(triangles[0], triangles[1])
        self.assertGreater(triangles[1], triangles[2])

    def test_rosettes_keep_all_petiole_roots_and_leaf_tips_across_detail(self):
        for dry in (False, True):
            for variant in range(3):
                for short in (False, True):
                    near, far = (
                        forb_clump(short, variant, dry_ground=dry, detailed=detail)[0]
                        for detail in (True, False)
                    )
                    # One petiole row, blade rows, and a single tip.
                    fine = near.reshape(-1, 46, 3)
                    coarse = far.reshape(-1, 16, 3)
                    np.testing.assert_allclose(fine[:, 2, :2], 0., atol=1e-12)
                    self.assertTrue((fine[:, 2, 2] < 0).all())
                    self.assertTrue((fine[:, -1, 2] > 0).all())
                    np.testing.assert_allclose(fine[:, [2, -1]], coarse[:, [1, -1]])
                    self.assertTrue((fine[:, 7, 2] > fine[:, 2, 2]).all())
                    # Coarse vertices stay inside the same reserved footprint.
                    self.assertTrue(shapely.MultiPoint(near[:, :2]).convex_hull.covers(
                        shapely.MultiPoint(far[:, :2])
                    ))

    def test_bloom_keeps_its_rosette_and_cannot_escape_a_path_reservation(self):
        sites = np.array([[0., 0.], [1.995, 0.]])
        marks = np.tile([0.61, 0.36, 0.001], (2, 1))
        ones, zero = np.ones(2), np.zeros(2)
        habitat = SimpleNamespace(
            source=None, seed=1,
            sample=lambda xy: OpenGroundSample(ones, zero, ones, zero, zero),
        )
        support = (lambda xy: np.zeros(len(xy)), shapely.box(-4., -4., 2., 4.))

        def draw(distance):
            with (
                patch.object(default_cover, "rock_support", return_value=support),
                patch.object(default_cover, "open_ground_sites", return_value=(sites, marks)),
            ):
                return {name: vertices for name, vertices, _ in default_cover.grass_batches(
                    habitat, {}, np.array([0., distance, 1.7]), shapely.Polygon(),
                    lambda xy: np.zeros(len(xy), dtype=bool), basal_turf=False,
                )}

        near, middle, far = (draw(distance) for distance in (2., 13., 26.))
        self.assertIn("meadow purple flowers", near)
        self.assertIn("meadow purple flowers", middle)
        self.assertNotIn("meadow purple flowers", far)
        self.assertLess(max(points[:, 0].max() for points in near.values()), 0.5)
        np.testing.assert_allclose(middle[FORB_LEAVES], far[FORB_LEAVES])
        np.testing.assert_allclose(
            near[FORB_LEAVES].reshape(10, 46, 3)[:, -1],
            far[FORB_LEAVES].reshape(10, 16, 3)[:, -1],
        )

    def test_open_grass_bends_outward_from_the_initial_lean(self):
        # Each folded cross section has a centre crease and two margins.
        # Only the tip is a single vertex.
        forms = [
            (basal_tuft(), 2),
            *((short_tuft(i), 2) for i in range(3)),
            *((meadow_tuft(tall)[0], 2) for tall in (False, True)),
            (tall_grass_tuft(False), 3),
            (tall_grass_tuft(True), 2),
        ]
        for (vertices, _), segments in forms:
            blades = vertices.reshape(-1, 3 * segments + 1, 3)
            root, first, tip = blades[:, 1], blades[:, 4], blades[:, -1]
            lean = first - root
            reach = tip - first
            self.assertTrue(np.all(root[:, 2] < 0))
            self.assertTrue(np.all(tip[:, 2] > 0))
            self.assertTrue(np.all(np.sum(lean[:, :2] * reach[:, :2], axis=1) > 0))
            self.assertTrue(np.all(reach[:, 2] / (segments - 1) < lean[:, 2]))

    def test_coarse_tall_grass_keeps_the_retained_blade_roots_and_tips(self):
        near = tall_grass_tuft(False)[0].reshape(-1, 10, 3)
        far = tall_grass_tuft(True)[0].reshape(-1, 7, 3)
        self.assertLess(len(far), len(near))
        np.testing.assert_allclose(far[:, [1, -1]], near[:len(far), [1, -1]])

    def test_season_switches_blades_at_the_same_solved_roots(self):
        mesh = (
            ((0, 0, 0), (3, 0, 3), (0, 3, 0), (3, 3, 3)),
            ((0, 1, 2), (1, 3, 2)),
        )
        source = SimpleNamespace(lon=18.0, lat=49.0, metres=np.array([73000, 111000]))
        sites = np.array(((0.6, 0.5), (1.1, 0.5), (4.0, 0.5)))
        marks = np.tile((0.3, 0.4, 0.08), (len(sites), 1))
        anchors = []
        for season, expected in ((0.18, "grass blades"), (0.94, STRAW_BLADES)):
            with (
                patch("outshine.vegetation.grass_cover.tile_sites", return_value=[(sites, marks)]),
                patch("outshine.vegetation.grass_cover.scatter_mesh", wraps=scatter_mesh) as scatter,
            ):
                result = list(blades(
                    mesh, source, np.array([0, 0, 1.7]), 2226,
                    exclude=lambda xy: xy[:, 0] > 1,
                    seasonal_straw=season,
                ))
            self.assertEqual([name for name, _, _ in result], [expected])
            anchors.append(scatter.call_args.args[1])
        np.testing.assert_allclose(anchors, [[[0.6, 0.5, 0.592]]] * 2)

    def test_roots_follow_slopes_without_filling_a_path(self):
        vertices = [
            (0, 0, 0),
            (2, 0, 2),
            (0, 2, 2),
            (2, 2, 4),
            (3, 0, 3),
            (5, 0, 5),
            (3, 2, 5),
        ]
        mesh = vertices, [(0, 1, 2), (1, 3, 2), (4, 5, 6)]
        sites = np.array([(0.25, 0.5), (1, 1), (2.5, 1), (3.5, 1)])
        np.testing.assert_allclose(
            surface_elevations(mesh, sites), [0.75, 2, -np.inf, 4.5]
        )

    def test_meadow_leaves_and_flowers_stop_at_the_solved_path_edges(self):
        vertices = [(x, y, 0.15 * x) for x in (0, 2, 3, 5) for y in (0, 2)]
        mesh = vertices, [(0, 2, 1), (1, 2, 3), (4, 6, 5), (5, 6, 7)]
        xy = np.array([(1, 1), (1.97, 1), (2.5, 1), (3.03, 1), (4, 1)])
        marks = np.tile((0.98, 0.65, 0.10), (len(xy), 1))
        with (
            patch(
                "outshine.vegetation.meadow.tile_sites", side_effect=([(xy, marks)], [])
            ),
            patch(
                "outshine.vegetation.meadow.patch_density",
                return_value=np.full(len(xy) - 1, 0.5),
            ),
        ):
            products = list(
                meadow_cover(mesh, None, np.array([2.5, 1, 2]), 17, focal_pixels=700)
            )
        self.assertIn("meadow purple flowers", {name for name, _, _ in products})
        for _, points, _ in products:
            x = points[:, 0]
            self.assertTrue(np.all((x <= 2) | (x >= 3)))
        self.assertTrue(
            any(
                np.any((points[:, 0] > 1.8) & (points[:, 0] < 2))
                for name, points, _ in products
                if name == "meadow blades"
            )
        )

    def test_midground_meadow_keeps_grass_between_near_plants_and_ground_material(self):
        vertices = [(x, y, 0) for x in (30, 50) for y in (-5, 5)]
        mesh = vertices, [(0, 2, 1), (1, 2, 3)]
        sites = (np.array([(38.0, 0)]), np.array([(0.98, 0.65, 0.10)]))
        with (
            patch("outshine.vegetation.meadow.tile_sites", side_effect=([], [sites])),
            patch(
                "outshine.vegetation.meadow.patch_density", return_value=np.array([0.5])
            ),
        ):
            products = list(
                meadow_cover(mesh, None, np.array([0, 0, 1.7]), 17, focal_pixels=700)
            )
        self.assertEqual(
            [(name, len(faces)) for name, _, faces in products], [("meadow blades", 9)]
        )
