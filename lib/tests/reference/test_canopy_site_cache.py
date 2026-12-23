"""Tile-local canopy reuse across moving cameras."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry import packed_arrays
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.cover_cache import root_heights
from outshine.terrain.ground_surface import at_grade_width, ground_heights
from outshine.vegetation import bank_graminoids, woodland_shrubs
from outshine.vegetation.canopy_light import CanopyLight, StandGroundLight
from outshine.vegetation.ground_cover import GroundCoverPlan
from outshine.vegetation.open_ground import (
    OpenGroundHabitat,
    OpenGroundSample,
    sample_ground_field,
    surface_weights,
)
from outshine.vegetation.plant_sites import tile_sites
from outshine.vegetation.template_cache import (
    cached_template,
    template_meshes,
    woodland_templates,
)
from outshine.vegetation.woodland_placement import woodland_stem_filter


class CanopySiteCacheTest(unittest.TestCase):
    def test_visible_roots_reuse_heights_and_voids_only_on_unchanged_ground(self):
        source = SimpleNamespace(cover_cache=self.cache, lon=0., lat=0.)
        vertices = np.array([[0., 0., 1.], [2., 0., 3.], [0., 2., 5.], [2., 2., 7.]])
        faces = np.array([[0, 1, 2]])
        sites = np.array([[.5, .5], [1.5, 1.5], [0., 1.]])
        probes = []

        def sample(meshes, xy):
            probes.append(xy)
            return ground_heights(meshes, xy)

        def roots(mask=(True, True, True)):
            return root_heights(source, [(vertices, faces)], sites, np.array(mask), sample)

        np.testing.assert_array_equal(roots((True, True, False)), [2.5, -np.inf])
        np.testing.assert_array_equal(roots((False, True, True)), [-np.inf, 3.])
        np.testing.assert_array_equal(roots(), [2.5, -np.inf, 3.])
        np.testing.assert_array_equal(np.vstack(probes), sites)
        sites[:2] = sites[1::-1].copy()
        np.testing.assert_array_equal(roots(), [-np.inf, 2.5, 3.])
        vertices[:, 2] += 1
        np.testing.assert_array_equal(roots(), [-np.inf, 3.5, 4.])
        faces[0] = [1, 3, 2]
        np.testing.assert_array_equal(roots(), [6.5, -np.inf, -np.inf])

    def test_rooted_fork_depends_on_fitted_trunk_and_every_limb(self):
        from outshine.vegetation import woodland_fork

        position = np.array([2., -1., 0.])
        triangles = np.array([[0, 1, 2]], dtype=np.uint64)
        stem = {"vertices": np.eye(3), "faces": triangles}
        limb = np.eye(3)
        parts = [(limb, triangles)]

        def union(inputs, origin, scale, radius):
            return inputs[0][0] + inputs[1][0] + origin, inputs[0][1]

        def tree(angle=.1, scale=1., radius=.2):
            return woodland_fork.joined_wood(stem, parts, position, angle, scale, radius)

        with (
            woodland_templates(self.cache),
            patch("outshine.vegetation.template_cache._manifold_version", return_value="test"),
            patch.object(woodland_fork, "_join", side_effect=union) as join,
        ):
            expected = tree()
            for first, saved in zip(expected, tree(), strict=True):
                np.testing.assert_array_equal(first, saved, strict=True)
            join.assert_called_once()
            path, = (self.cache / "derived" / "woodland-templates").glob("*.npz")
            path.write_bytes(b"incomplete")
            tree()
            stem["vertices"][0, 2] += .01
            tree()
            limb[2, 2] += .05
            tree()
            tree(angle=.2)
            tree(scale=.9)
            tree(radius=.15)
            position[1] += .05
            tree()
            parts[0] = limb, triangles[:, ::-1]
            tree()
            self.assertEqual(join.call_count, 9)

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name)

    def test_bank_and_shrub_templates_keep_detail_materials_and_clearance(self):
        bank = bank_graminoids.bank_form
        shrub = woodland_shrubs.prototype

        def variants():
            for form in (-1, 0, 1):
                levels, radius = bank(form)
                for meshes in levels:
                    yield meshes, radius
            for sapling in (True, False):
                for detail in (True, False):
                    yield shrub(sapling, False, detail)

        for fn in (bank, shrub):
            fn.cache_clear()
            self.addCleanup(fn.cache_clear)
        with woodland_templates(self.cache):
            original = list(variants())
            bank.cache_clear()
            shrub.cache_clear()
            with (
                patch.object(bank_graminoids, "reed", side_effect=AssertionError),
                patch.object(bank_graminoids, "sedge", side_effect=AssertionError),
                patch.object(woodland_shrubs, "shrub_mesh", side_effect=AssertionError),
            ):
                restored = list(variants())
        for (first, reach), (second, radius) in zip(original, restored, strict=True):
            self.assertEqual(reach, radius)
            self.assertEqual(list(first), list(second))
            for material, mesh in first.items():
                for a, b in zip(mesh, second[material], strict=True):
                    np.testing.assert_array_equal(a, b, strict=True)

    @unittest.skipIf(packed_arrays._blosc is None, "Requires Blosc in imagecodecs")
    def test_tree_templates_restore_unsigned_triangle_tables_and_regenerate_without_codec(self):
        points = np.eye(3)
        faces = np.tile(np.array([0, 1, 2], dtype=np.uint64), (4096, 1))[:, ::-1]
        builds = []

        def build():
            builds.append(True)
            return MeshBuffers({"bark": (points, faces)})

        with woodland_templates(self.cache):
            template_meshes("tree", (), build)
            path, = self.cache.rglob("*.npz")
            self.assertLess(path.stat().st_size, faces.nbytes)
            restored = template_meshes("tree", (), build)
            self.assertEqual(len(builds), 1)
            np.testing.assert_array_equal(restored["bark"][1], faces, strict=True)
            restored["bark"][1][:] = 0
            with patch.object(packed_arrays, "_blosc", None):
                template_meshes("tree", (), build)
            plain = template_meshes("tree", (), build)
            self.assertEqual(len(builds), 2)
            np.testing.assert_array_equal(plain["bark"][1], faces, strict=True)

    def test_tree_templates_replay_independent_arrays_for_one_recipe_and_detail(self):
        builds = []

        @cached_template
        def generate(plant, step, *, season=1, **options):
            builds.append(step)
            meshes = MeshBuffers()
            meshes["bark"] = np.eye(3), np.int32([[0, 1, 2]])
            meshes["needles"] = np.eye(3, dtype="f4"), np.array([[2, 1, 0]])
            meshes.surface_blends["bark"] = np.float32([.125, .5, .75])
            return meshes

        tree = SimpleNamespace(identity="a")
        settings = {"species": "spruce", "has_stem": True, "leaf_area_ratio": .75, "season": np.int8(1)}
        with woodland_templates(self.cache):
            first = generate(tree, 4, **settings)
            first["bark"][0][:] = 0
            first.surface_blends["bark"][:] = 0
            second = generate(tree, 4, species="spruce", has_stem=True, leaf_area_ratio=.75)
            self.assertEqual(builds, [4])
            self.assertEqual(list(second), ["bark", "needles"])
            np.testing.assert_array_equal(second["bark"][0], np.eye(3), strict=True)
            np.testing.assert_array_equal(second["needles"][1], np.array([[2, 1, 0]]), strict=True)
            np.testing.assert_array_equal(
                second.surface_blends["bark"], np.float32([.125, .5, .75]), strict=True,
            )
            path = next(self.cache.rglob("*.npz"))
            with np.load(path, allow_pickle=False) as archive:
                invalid = dict(archive)
            invalid["faces0"][0, 0] = 3
            np.savez(path, **invalid)
            repaired = generate(tree, 4, **settings)
            np.testing.assert_array_equal(repaired["bark"][1], [[0, 1, 2]])
            self.assertEqual(builds, [4, 4])
            builds.clear()
            path.write_bytes(b"partial")
            generate(tree, 4, **settings)
            generate(tree, 8, **settings)
            generate(SimpleNamespace(identity="b"), 4, **settings)
            for change in ({"has_stem": False}, {"species": "pine"}, {"leaf_area_ratio": .5}, {"season": 2}):
                generate(tree, 4, **(settings | change))
            self.assertEqual(len(builds), 7)
            with woodland_templates(None):
                generate(tree, 4, **settings)
            generate(tree, 4, **settings)
            self.assertEqual(len(builds), 8)
        generate(tree, 4, **settings)
        self.assertEqual(len(builds), 9)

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
                for light in (0.4, 0.4, 0.8):
                    sample_ground_field(habitat, xy, openness=np.full(len(xy), light))
                self.assertEqual(draw.call_count, 4)
            for expected, built, loaded in zip(sample, first, second, strict=True):
                if expected is None:
                    self.assertIsNone(built)
                    self.assertIsNone(loaded)
                else:
                    np.testing.assert_array_equal(expected, built, strict=True)
                    np.testing.assert_array_equal(expected, loaded, strict=True)

    def test_surface_weights_follow_receivers_and_keep_shoulder_edits_local(self):
        xy = np.arange(2 * 4096, dtype=np.float32).reshape(-1, 2) / 100
        habitat = self.ground_habitat()
        mineral = np.tile([.2, .3], (len(xy), 1))

        def draw(field, points):
            return surface_weights(field.source, points, field.substrate, field)

        with (
            patch.object(StandGroundLight, "__call__", return_value=np.full(len(xy), .4)) as light,
            patch.object(habitat.substrate, "sample", create=True, return_value=mineral) as sample,
        ):
            first = draw(habitat, xy)
            np.testing.assert_array_equal(first, np.tile(np.float32([.2, .3, .84]), (len(xy), 1)))
            expected = first.copy()
            first[:, 1] = 1
            np.testing.assert_array_equal(draw(habitat, xy.copy()), expected, strict=True)
            self.assertEqual((sample.call_count, light.call_count), (1, 1))
            draw(habitat, xy[::-1])
            self.assertEqual((sample.call_count, light.call_count), (2, 2))
            for change in ({"root_x": 1.}, {"height_id": "b"}, {"detail": object()}):
                field = self.ground_habitat(**change)
                field.substrate.sample = sample
                draw(field, xy)
            self.assertEqual((sample.call_count, light.call_count), (5, 5))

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

    def test_repeated_corners_share_only_exact_horizontal_positions(self):
        xy = np.array([[2., 1.], [0., 3.], [2., 1.], [2., 4.], [2., 1.], [0., 3.]])
        xy[4, 0] = np.nextafter(2., 3.)
        source = SimpleNamespace(metres=np.ones(2), lon=0., lat=0.)
        probes = []

        def minerals(lat, lon):
            probes.append(len(lat))
            return np.column_stack((lat, lon)) / 8

        def light(points):
            probes.append(len(points))
            return points[:, 0] / 4

        habitat = SimpleNamespace(field_key=None, canopy_light=light)
        weights = surface_weights(source, xy, SimpleNamespace(sample=minerals), habitat)
        self.assertEqual(probes, [4, 4])
        expected = np.column_stack((xy[:, ::-1] / 8, 1 - (xy[:, 0] / 4)**2))
        np.testing.assert_array_equal(weights, expected.astype("f4"), strict=True)
        weights[0] = 0
        np.testing.assert_array_equal(weights[2], expected[2])

    def test_receiver_splits_preserve_each_crowns_contribution_order(self):
        from scipy.spatial import cKDTree

        rng = np.random.default_rng(48)
        crowns = rng.normal(size=(320, 2)) * 25
        light = CanopyLight(((crowns, 3., rng.uniform(4, 11, len(crowns)), 1.8),))
        receivers = rng.normal(size=(4113, 2)) * 18
        receivers[:1200, 0] = 2.
        receivers[1600:2200] = receivers[0]
        receivers[-1] = [1e5, 0.]

        def median_split(points, **options):
            return cKDTree(points)

        with patch("outshine.vegetation.canopy_light.cKDTree", median_split):
            reference = light(receivers)
        np.testing.assert_array_equal(light(receivers), reference, strict=True)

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
        with patch("outshine.vegetation.woodland_placement.at_grade_width", wraps=at_grade_width) as width:
            np.testing.assert_array_equal(choose(), mask)
        width.assert_called_once()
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
