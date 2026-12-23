import json
import unittest
from datetime import UTC, datetime
from functools import partial
from importlib.resources import files
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.triangle_contacts import TriangleContacts
from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
    terrain_triangles,
)
from outshine.terrain.lattice import lattice, terrain_grid, terrain_height
from outshine.vegetation import PlantPlan
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.bole_epiphytes import bole_rosettes
from outshine.vegetation.borneo_trees import BORNEO_TREE
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.deciduous_season import deciduous_leaf_fraction
from outshine.vegetation.guinean_forest import (
    CROWN_WIDTHS_M,
    GUINEAN_TREE,
    guinean_plan,
    sapling_batches,
)
from outshine.vegetation.montane_trees import conifer_sites
from outshine.vegetation.plants.asplenium import africanum
from outshine.vegetation.plants.chamaecyparis import obtusa
from outshine.vegetation.plants.picea import abies
from outshine.vegetation.plants.polylepis import reticulata
from outshine.vegetation.regional_canopy import broadleaf_crown, crown_template
from outshine.vegetation.trunk_climbers import bole_contact, climbing_bole
from outshine.vegetation.woodland import (
    _StemParts,
    _tree_templates,
    avenue_plan,
    crown_leaf_frames,
    foliage_step,
    geometry,
    represented_leaves,
    scaffold_parts,
    stand_plan,
    woodland_surface,
)
from outshine.vegetation.woodland_fork import joined_wood
from outshine.vegetation.woodland_leaves import (
    blade_kite,
    chestnut_blades,
    chestnut_leaf,
    cluster_leaves,
    grouped_blades,
    leaf_area_centre,
)
from outshine.vegetation.woodland_roots import ROOTED_STEM_REACH_M, lateral_roots
from outshine.vegetation.woodland_stem import (
    lean_tree,
    rooted_stem,
    stem_profile,
    template_stem,
)
from scipy.spatial import cKDTree


class WoodlandTest(unittest.TestCase):
    def test_stand_leaf_roll_is_shared_across_detail_and_season_only_for_the_same_plan(self):
        from outshine.vegetation import woodland, woodland_leaves

        plans = [stand_plan("oak", form) for form in (0, 1)]
        requests = [(0, 16, 1.), (1, 32, .7), (0, 128, .45), (0, 1024, 1.)]

        def foliage(form, step, ratio):
            return geometry(
                plans[form], step, has_stem=False, species="oak", leaf_area_ratio=ratio,
            )["foliage"]

        with (
            patch.object(woodland, "_stand_frames", woodland._stand_frames.__wrapped__),
            patch.object(woodland_leaves, "_kite_shapes", woodland_leaves._kite_shapes.__wrapped__),
        ):
            reference = [foliage(*request) for request in requests]
        woodland._stand_frames.cache_clear()
        with patch.object(woodland, "crown_leaf_frames", wraps=crown_leaf_frames) as roll:
            for request, expected in zip(requests, reference, strict=True):
                for actual, target in zip(foliage(*request), expected, strict=True):
                    np.testing.assert_array_equal(actual, target)
            self.assertEqual(roll.call_count, len(plans))

    def test_probe_families_only_share_clustered_broadleaves_of_one_form_and_season(self):
        templates = {
            key: [(0, 0, 0, 0, 1)] for key in (
                ("oak", 0, 32, False, 0), ("oak", 0, 128, True, 0),
                ("oak", 1, 128, True, 0), ("oak", 0, 128, True, 1),
                ("beech", 0, 128, True, 0), ("oak", 0, 16, True, 0), ("oak", 0, 4, True, 0),
            )
        }
        plans = {(species, form): object() for species, form, *_ in templates}
        with patch("outshine.vegetation.woodland.geometry", side_effect=lambda *a, **kw: MeshBuffers(foliage=1)):
            batches = _tree_templates(plans, templates, 1., True)
            families = [getattr(mesh, "probe_family", None) for _, _, mesh, _ in batches]
        self.assertIs(families[0], families[1])
        self.assertIs(families[0], families[-2])
        self.assertEqual(len(set(families)), 5)
        self.assertIsNone(families[-1])

    def test_probe_stems_keep_caps_and_scaffolds_with_original_vertex_indices(self):
        from outshine.vegetation.woodland_stem import probe_stem_faces

        for species, plan in (("oak", stand_plan("oak", 0)), (abies.SPECIES, abies.spruce_plan(1))):
            meshes = geometry(plan, 32, has_stem=True, species=species)
            vertices, faces = meshes[f"{species} bark"]
            reduced = probe_stem_faces(vertices, faces)
            self.assertLess(len(reduced), len(faces))
            cap = faces[np.flatnonzero(faces[:, 1] == 0)[0], 0]
            self.assertIn(cap, reduced)
            self.assertIn(cap + 1, reduced)
            scaffold = reduced[(reduced > cap + 1).any(axis=1)]
            if species == abies.SPECIES:
                starts = np.arange(cap + 2, len(vertices), 22)
                endpoints = starts[:, None] + np.r_[0:5, 15:22]
                np.testing.assert_array_equal(np.unique(scaffold), endpoints.ravel())
            else:
                np.testing.assert_array_equal(scaffold, faces[2 * cap:])
            edges = np.vstack([reduced[:, pair] for pair in ((0, 1), (1, 2), (2, 0))])
            np.testing.assert_array_equal(
                np.unique(edges, axis=0),
                np.unique(edges[:, ::-1], axis=0),
            )
            pruned = np.delete(faces, 1, axis=0)
            self.assertIs(probe_stem_faces(vertices, pruned), pruned)

    def test_clustered_bark_is_only_available_for_trees_with_template_stems(self):
        plans = {("oak", 0): stand_plan("oak", 0)}
        templates = {
            ("oak", 0, step, rooted, 0): [(0, 0, 0, 0, 1)]
            for step in (16, 32, 128) for rooted in (True, False)
        }
        for key, (_, _, meshes, _) in zip(templates, _tree_templates(plans, templates, 1., True), strict=True):
            self.assertIsNotNone(meshes.probe_family)
            self.assertEqual("oak bark" in meshes, not key[3])

    def test_shared_crowns_preserve_stem_variants_and_sky_geometry_in_either_order(self):
        plan = stand_plan("oak", 0)
        plans = {("oak", 0): plan}
        keys = [(4, True), (4, False), (16, False)]
        for ratio in (0., .75):
            expected = {
                (step, rooted): geometry(plan, step, has_stem=not rooted, species="oak", leaf_area_ratio=ratio)
                for step, rooted in keys
            }
            for order in (keys, keys[::-1]):
                templates = {
                    ("oak", 0, step, rooted, 0): [(i, 0, 0, 0, 1)]
                    for i, (step, rooted) in enumerate(order)
                }
                with patch("outshine.vegetation.woodland.geometry", wraps=geometry) as build:
                    draws = list(_tree_templates(plans, templates, ratio, True))
                self.assertEqual(build.call_count, 2)
                for i, ((step, rooted), (_, group, meshes, locations)) in enumerate(zip(order, draws, strict=True)):
                    self.assertEqual(group, step)
                    self.assertEqual(locations[0, 0], i)
                    reference = expected[step, rooted]
                    self.assertEqual(list(meshes), list(reference))
                    for name, mesh in meshes.items():
                        for actual, target in zip(mesh, reference[name], strict=True):
                            np.testing.assert_array_equal(actual, target, strict=True)
                    if step == 4 and ratio:
                        name, sky = meshes.skylight_foliage
                        for actual, target in zip(sky, expected[16, False][name], strict=True):
                            np.testing.assert_array_equal(actual, target, strict=True)
                    else:
                        self.assertFalse(hasattr(meshes, "skylight_foliage"))

    def test_packed_stems_keep_unsigned_forks_and_signed_root_offsets(self):
        stems = _StemParts()
        points = np.eye(3)
        stems.add("bark", points, np.array([[0, 1, 2]], dtype=np.uint64))
        stems.add("moss", points, np.array([[2, 1, 0]]))
        stems.add("bark", points + 1, np.array([[2, 0, 1]]))
        stems.surface_blends["bark"] = [0.] * 3 + [1.] * 3
        meshes = stems.meshes()
        self.assertEqual(list(meshes), ["bark", "moss"])
        self.assertEqual(meshes.surface_blends["bark"], [0.] * 3 + [1.] * 3)
        vertices, faces = meshes["bark"]
        np.testing.assert_array_equal(vertices, np.vstack((points, points + 1)))
        np.testing.assert_array_equal(faces, np.array([[0, 1, 2], [5, 3, 4]]), strict=True)

    def test_detailed_twigs_keep_path_order_and_local_indices_across_batches(self):
        plan = stand_plan("oak", 0)
        tree = geometry(plan, 1, has_stem=False, species="oak", leaf_area_ratio=0)
        vertices, faces = tree["oak bark"]
        self.assertIsInstance(vertices, np.ndarray)
        self.assertEqual(faces.dtype, np.dtype(int))
        start = first = 0
        for depth in range(2, len(plan.levels)):
            rings, sides = (4, 6) if depth == 2 else (3, 4)
            paths = list(plan.paths(order=depth))
            for i, path in enumerate(paths):
                if i % 128 in (0, 127) or i == len(paths) - 1:
                    axis = plan.axis(path)
                    part = axis_mesh(axis.length, axis.bend, *plan.radii(path), rings, sides)
                    world = part["vertices"] @ axis.frame.T + axis.origin
                    expected = lean_tree(plan, world, oak=True)
                    np.testing.assert_array_equal(vertices[start:start + len(expected)], expected)
                    indices = part["faces"] + start
                    np.testing.assert_array_equal(faces[first:first + len(indices)], indices)
                start += (rings + 1) * sides + 2
                first += 2 * (rings + 1) * sides
        self.assertEqual((len(vertices), len(faces)), (start, first))

    def test_stand_plans_survive_repeated_requests_across_detail_levels(self):
        stand_plan.cache_clear()
        self.addCleanup(stand_plan.cache_clear)
        forms = {(species, i): stand_plan(species, i) for species in ("oak", "beech") for i in range(2)}
        self.assertEqual(len(set(forms.values())), 4)
        for key, plan in forms.items():
            self.assertIs(stand_plan(*key), plan)
        self.assertIsNot(avenue_plan(0), forms["oak", 0])

    def test_dormant_temperate_broadleaf_retains_the_same_near_wood(self):
        march = datetime(2014, 3, 9, tzinfo=UTC)
        july = datetime(2014, 7, 20, tzinfo=UTC)
        self.assertEqual(deciduous_leaf_fraction(38.75, march, 8), 0)
        self.assertEqual(deciduous_leaf_fraction(38.75, july, 8), 1)
        self.assertEqual(deciduous_leaf_fraction(-43.5, july, 8), 1)
        self.assertEqual(deciduous_leaf_fraction(38.75, march, 13), 1)
        plant = stand_plan("oak", 1)
        with patch.object(PlantPlan, "tables", side_effect=AssertionError("dormant leaves")):
            dormant = geometry(plant, 4, has_stem=True, species="oak", leaf_area_ratio=0)
        summer = geometry(plant, 4, has_stem=True, species="oak")
        self.assertEqual(set(dormant), {"oak bark"})
        self.assertIn("foliage", summer)
        for bare, foliated in zip(dormant["oak bark"], summer["oak bark"], strict=True):
            np.testing.assert_array_equal(bare, foliated)

    def test_epiphytic_strap_ferns_use_solved_bark_and_clear_the_whole_frond(self):
        domain = shapely.box(-4, -4, 4, 4)

        def ground(xy):
            return 0.13 * xy[:, 0] - 0.08 * xy[:, 1]

        stem = rooted_stem(guinean_plan(2), domain, ground, np.zeros(3),
                           0.8, 1.0, oak=False, seed=711, buttresses=True)
        templates = tuple(africanum.rosette(i) for i in range(africanum.VARIANTS))
        rosettes = list(bole_rosettes(stem, domain, ground, templates, 117))
        self.assertTrue(rosettes)
        bark = TriangleContacts(stem["vertices"][stem["faces"]])
        for rosette in rosettes:
            direction = rosette.outward
            rows, _, contact, _ = bark.first_hits(
                [rosette.anchor + 4 * direction], -direction, reach=4.1,
            )
            np.testing.assert_array_equal(rows, [0])
            np.testing.assert_allclose(contact[0], rosette.anchor, atol=8e-8)
            fronds, _ = rosette.parts[africanum.LAMINA]
            self.assertGreater(((fronds - rosette.anchor) @ direction).max(), 0.25)
        restricted = shapely.union_all([
            shapely.Point(fern.anchor[:2]).buffer(0.10) for fern in rosettes
        ])
        self.assertEqual(list(bole_rosettes(stem, restricted, ground, templates, 117)), [])

    def test_guinean_saplings_root_on_the_finished_floor_and_clear_the_path(self):
        source = SimpleNamespace(lon=0., lat=0., metres=np.full(2, 111_000.))
        domain = shapely.box(-10, -10, 10, 10).difference(shapely.box(-1, -10, 1, 10))

        def height(xy):
            return 0.2 * xy[:, 0] + 0.15 * xy[:, 1]

        vertices, quads = lattice([-8, 0, 8], [-8, 0, 8], height)
        mesh = (vertices, terrain_triangles(quads))
        candidates = np.array([[-4., 0.], [5., 3.], [-1.05, 4.], [3.2, -4.], [-5., 5.], [9., 0.]])
        marks = np.tile([0.2, 0.5, 0.01], (len(candidates), 1))
        adult = np.array([[3., -4.]])
        with patch(
            "outshine.vegetation.guinean_forest.tile_sites", return_value=[(candidates, marks)],
        ):
            batches = list(sapling_batches(
                mesh, source, domain, np.array([0., 0., 1.7]), 1702,
                lambda xy: xy[:, 1] != 5., mature=adult,
            ))
        self.assertEqual(len(batches), 1)
        _, _, products, poses = batches[0]
        np.testing.assert_array_equal(poses[:, :2], candidates[:2])
        np.testing.assert_allclose(poses[:, 2], height(candidates[:2]) - 0.025)
        self.assertTrue(all(np.isfinite(v).all() for v, _ in products.values()))

    def test_guinean_saplings_keep_individual_leaves_along_the_camera_path(self):
        source = SimpleNamespace(lon=0., lat=0., metres=np.full(2, 111_000.))
        domain = shapely.box(-8, -8, 65, 12)
        vertices, quads = lattice([-8, 65], [-8, 12], lambda xy: np.zeros(len(xy)))
        view_path = np.array([[0., 0., 1.7], [53., 0., 2.7]])
        candidates = np.array([[26., 4.], [54., 4.]])
        marks = np.tile([0.2, 0.5, 0.01], (len(candidates), 1))
        with patch(
            "outshine.vegetation.guinean_forest.tile_sites", return_value=[(candidates, marks)],
        ) as sites:
            batches = list(sapling_batches(
                (vertices, terrain_triangles(quads)), source, domain, view_path, 1702,
                lambda xy: np.ones(len(xy), dtype=bool), mature=np.empty((0, 2)),
            ))
        self.assertTrue(shapely.covers(sites.call_args.kwargs["footprint"], shapely.points(candidates)).all())
        [(_, detail, _, poses)] = batches
        self.assertEqual(detail, 0)
        np.testing.assert_array_equal(poses[:, :2], candidates)

    def test_guinean_canopy_crowns_cover_their_stand_width(self):
        form = 2
        width = CROWN_WIDTHS_M[form]
        spacing = 0.25
        axis = np.arange(-width, width, spacing)
        xy = np.stack(np.meshgrid(axis, axis), axis=-1).reshape(-1, 2)
        local = geometry(guinean_plan(form), 32, has_stem=False, species=GUINEAN_TREE)
        for name, mesh in (
            ("grouped", local["foliage"]),
            ("regional", broadleaf_crown(GUINEAN_TREE, form)),
        ):
            with self.subTest(name=name):
                vertices, _ = mesh
                self.assertGreater(np.ptp(vertices, axis=0)[:2].min(), 0.85 * width)
                top = indexed_surface_elevations(mesh)(xy)
                covered_area = np.count_nonzero(np.isfinite(top)) * spacing**2
                self.assertGreater(covered_area, 0.28 * width**2)

    def test_climbers_follow_rendered_bark_and_respect_the_path(self):
        plan = guinean_plan(2)
        forest = shapely.box(-5, -5, 5, 5)
        host = rooted_stem(
            plan,
            forest,
            lambda xy: 0.15 * xy[:, 0],
            np.array([0, 0, -0.08]),
            0.0,
            1.0,
            oak=False,
            buttresses=True,
        )
        rings = host["rings"]
        bearings = np.array([0.4, 0.7]) * 2 * np.pi / rings.shape[1]
        points, _ = bole_contact(rings, np.array([1.7, 1.3]), bearings)
        first, second = host["vertices"][host["faces"][2 * rings.shape[1] :][:2]]
        np.testing.assert_allclose(points[0], [0.3, 0.3, 0.4] @ first)
        np.testing.assert_allclose(points[1], [0.3, 0.3, 0.4] @ second)
        meshes = MeshBuffers()
        climbing_bole(meshes, rings, forest, 46)
        for name in ("shrub wood", "woodland low leaves"):
            vertices, faces = meshes[name]
            self.assertGreater(len(faces), 0)
            self.assertTrue(np.isfinite(vertices).all())
        blocked = MeshBuffers()
        climbing_bole(blocked, rings, shapely.box(0.9, 0.9, 5, 5), 46)
        self.assertFalse(blocked)

    def test_full_chestnut_detail_tracks_the_small_leaflet_width(self):
        widths = (2, 1.99, 1, 0.5, 0.3, 0.29)
        self.assertEqual(
            [foliage_step(width, compound=True) for width in widths],
            [1, 4, 4, 4, 16, 32],
        )
        self.assertEqual(
            [foliage_step(width, compound=False) for width in widths],
            [1, 1, 1, 4, 16, 32],
        )

    def test_chestnut_leaflets_share_the_end_of_the_stalk(self):
        for variant, blade in enumerate(chestnut_blades()):
            with self.subTest(variant=variant):
                leaf = chestnut_leaf(blade, variant, 3)
                points = leaf["vertices"]
                hubs = np.count_nonzero(np.linalg.norm(points, axis=1) < 1e-10)
                self.assertEqual(hubs, 5 if variant % 3 == 0 else 7)
                self.assertAlmostEqual(points[:, 1].min(), -0.11)
                self.assertGreater(points[:, 1].max(), 0.14)

    def test_chestnut_render_levels_preserve_compound_leaf_area(self):
        plan = avenue_plan(0)
        areas, triangle_counts = [], []
        for step in (1, 4, 16, 32):
            meshes = geometry(plan, step, has_stem=False, species="chestnut")
            vertices, faces = map(np.asarray, meshes["foliage"])
            areas.append(leaf_area_centre(vertices, faces)[0])
            triangle_counts.append(len(faces))
        np.testing.assert_allclose(areas[1:], areas[0], rtol=0.025)
        self.assertLess(triangle_counts[-1], triangle_counts[0] / 8)

    def test_polylepis_compound_foliage_preserves_area_and_crown_in_distance(self):
        plan = stand_plan(reticulata.SPECIES, 0)
        detailed = geometry(plan, 1, has_stem=False, species=reticulata.SPECIES)
        grouped = geometry(plan, 16, has_stem=False, species=reticulata.SPECIES)
        regional, _ = crown_template(reticulata.SPECIES, 0)
        near = tuple(map(np.asarray, detailed[reticulata.FOLIAGE]))
        area = leaf_area_centre(*near)[0]
        for mesh in (grouped[reticulata.FOLIAGE], regional):
            points, faces = map(np.asarray, mesh)
            np.testing.assert_allclose(leaf_area_centre(points, faces)[0], area, rtol=0.035)
            self.assertGreater(points[:, 2].max(), 0.94 * near[0][:, 2].max())
            self.assertLess(len(faces), len(near[1]) / 16)
        first_fork = plan.axis((0,))
        self.assertLess(first_fork.origin[2], 0.26 * plan.axis(()).length)
        self.assertGreater(plan.radii((0,))[0], 0.042)

    def test_conifer_selection_follows_climate_at_absolute_root_height(self):
        xy = np.column_stack((np.arange(4), np.zeros(4)))
        source = SimpleNamespace(
            lat=47.25, lon=10.1, metres=np.array([75000., 111000.]), datum=1400,
            features=[("landcover", shapely.box(-1, -1, 5, 1),
                       {"class": "wood", "leaf_type": "broadleaved"})],
        )
        heights = np.array([-310., -15., -15., 265.])
        rank = np.array([0.2, 0.2, 0.8, 0.8])
        climate = SimpleNamespace(
            annual_balance=np.ones(4),
            warmest_temperature=np.array([23., 15., 15., 9.]),
        )
        with patch("outshine.vegetation.montane_trees.climate_normals") as normals:
            sample = normals.return_value.sample
            sample.return_value = climate
            for source.lat, source.lon in ((47.25, 10.1), (-40., -71.)):
                np.testing.assert_array_equal(
                    conifer_sites(source, xy, heights, rank), [False, True, False, True],
                )
                np.testing.assert_array_equal(
                    sample.call_args.kwargs["elevation_m"], heights + source.datum,
                )

    def test_distant_spruce_skips_the_unrepresented_side_shoots(self):
        plant = abies.spruce_plan(0)
        with patch.object(PlantPlan, "tables", side_effect=AssertionError("complete plant")):
            parts = geometry(plant, 32, has_stem=True, species=abies.SPECIES)
        self.assertIn(abies.BARK, parts)
        self.assertIn(abies.FOLIAGE, parts)
        self.assertEqual(max(map(len, plant.wood._axes)), 2)

    def test_spruce_keeps_a_conical_crown_in_the_grouped_representation(self):
        for form in (0, 1):
            with self.subTest(form=form):
                plant = abies.spruce_plan(form)
                close, near_faces = abies.foliage_mesh(plant, 1)
                coarse, far_faces = abies.foliage_mesh(plant, 32)
                self.assertLess(len(far_faces), len(near_faces) / 8)
                self.assertGreater(coarse[:, 2].max(), 0.93 * close[:, 2].max())
                height = plant.wood.axis(()).length
                lower = coarse[:, 2] < 0.5 * height
                upper = coarse[:, 2] > 0.8 * height
                reach = np.linalg.norm(coarse[:, :2], axis=1)
                self.assertLess(reach[upper].max(), 0.6 * reach[lower].max())

    def test_leaf_roll_keeps_the_seeded_blades_on_their_midribs(self):
        count = 512
        height = np.repeat((2.0, 8.0), count // 2)
        rows = {
            "leaf_origins": np.column_stack((np.zeros((count, 2)), height)),
            "leaf_frames": np.tile(np.eye(3), (count, 1, 1)),
        }
        beech = crown_leaf_frames(rows, 12, oak=False)
        oak = crown_leaf_frames(rows, 12, oak=True)
        np.testing.assert_array_equal(oak, crown_leaf_frames(rows, 12, oak=True))
        np.testing.assert_array_equal(oak[:, :, 1], rows["leaf_frames"][:, :, 1])
        np.testing.assert_allclose(np.linalg.det(oak), 1)
        beech_tilt, oak_tilt = (np.arccos(r[:, 2, 2]) for r in (beech, oak))
        self.assertGreater(oak_tilt.mean(), beech_tilt.mean())
        self.assertGreater(oak_tilt[count // 2 :].mean(), oak_tilt[: count // 2].mean())

    def test_middle_canopy_samples_both_sides_of_an_alternating_shoot(self):
        rows = {
            "leaf_axis_ids": np.zeros(64, dtype=int),
            "leaf_variants": np.zeros(64, dtype=int),
            "leaf_origins": np.zeros((64, 3)),
        }
        leaves, _, _ = represented_leaves(rows, np.ones(1), 4)
        np.testing.assert_array_equal(leaves // 4, np.arange(16))
        self.assertEqual(set(leaves % 2), {0, 1})

    def test_distant_canopy_preserves_leaf_area_with_fewer_representatives(self):
        plan = stand_plan("oak", 0)
        rows = plan.tables(sum(plan.axis_counts), sum(plan.leaf_counts))
        areas = np.array([blade.area() for blade in plan.blades])
        variants = rows["leaf_variants"]
        frames = crown_leaf_frames(rows, plan.seed, oak=True)
        _, middle = grouped_blades(
            rows, plan.blades, frames, areas, 16, parent_levels=0
        )
        vertices, far = grouped_blades(
            rows, plan.blades, frames, areas, 32, parent_levels=1
        )
        self.assertLess(len(far), len(middle))
        corners = vertices[far]
        area = (
            0.5
            * np.linalg.norm(
                np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]),
                axis=1,
            ).sum()
        )
        self.assertAlmostEqual(float(area), float(areas[variants].sum()))

    def test_leaf_orientation_scores_visit_each_valid_slot_once_and_keep_first_tie(self):
        from outshine.vegetation import woodland_leaves

        # Two equal candidates per half, one incomplete shoot and empty normal classes.
        points = np.zeros((6, 3))
        points[:, 0] = [-1, -1, 1, 1, 2, 2]
        indices = np.array([[1, 0, 3, 2], [5, 4, 5, 5]])
        valid = np.array([[True] * 4, [True, True, False, False]])
        normals = np.tile([0., 0., 1.], (6, 1))
        normals[4:] = [0., 1., 0.]
        for split in (False, True):
            with patch.object(
                woodland_leaves, "_orientation_scores", wraps=woodland_leaves._orientation_scores,
            ) as score:
                groups = list(cluster_leaves(points, np.ones(6), normals, indices, valid, split_normals=split))
            self.assertEqual(sum(len(call.args[0]) for call in score.call_args_list), valid.sum())
            chosen, area, centres = map(np.concatenate, zip(*groups, strict=True))
            np.testing.assert_array_equal(np.sort(chosen), [1, 3, 5])
            np.testing.assert_array_equal(area, np.full(3, 2.))
            np.testing.assert_array_equal(centres, points[chosen])

    def test_grouped_leaves_preserve_area_and_separated_shoot_positions(self):
        blade = stand_plan("oak", 0).blades[0]
        count = 9
        x = np.array([-0.37, -0.35, -0.33, -0.31, 0.31, 0.33, 0.35, 0.37, 0.8])
        origins = np.column_stack((x, np.zeros((count, 2))))
        rows = {
            "leaf_axis_ids": np.zeros(count, dtype=int),
            "leaf_variants": np.zeros(count, dtype=int),
            "leaf_origins": origins,
        }
        frames = np.tile(np.eye(3), (count, 1, 1))
        area = blade.area()
        vertices, faces = grouped_blades(
            rows, (blade,), frames, np.array([area]), 8, parent_levels=0
        )
        self.assertEqual(len(faces), 6)
        corners = vertices[faces]
        triangle_areas = 0.5 * np.linalg.norm(
            np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]),
            axis=1,
        )
        self.assertAlmostEqual(float(triangle_areas.sum()), count * area)
        areas = triangle_areas.reshape(-1, 2)
        centres = np.sum(
            areas[..., None] * corners.mean(axis=1).reshape(-1, 2, 3), axis=1
        )
        centres /= areas.sum(axis=1)[:, None]
        _, _, offset = blade_kite(blade)
        np.testing.assert_allclose(
            np.sort(centres[:, 0]), np.array([-0.34, 0.34, 0.8]) + offset[0]
        )

    def test_roots_follow_the_rendered_soil_across_a_grass_boundary(self):
        vertices = [[0, 0, 0], [2, 0, 1], [2, 2, 2], [0, 2, 1], [0, 0, -2]]
        surface = woodland_surface(
            {
                "ground": (vertices, [[0, 1, 2], [0, 4, 1]]),
                "grass": (vertices, [[0, 2, 3], [2, 1, 0]]),
                "water": ([[0, 0, 3], [2, 0, 3], [2, 2, 3]], [[0, 1, 2]]),
            }
        )
        np.testing.assert_array_equal(surface.mesh.vertices, np.asarray(vertices)[[0, 3, 1, 2]])
        np.testing.assert_array_equal(surface.mesh.triangles, [[0, 2, 3], [0, 3, 1]])
        z = surface.sample([[1.5, 0.5], [1, 1], [0.5, 1.5]]).points_enu_m[:, 2]
        np.testing.assert_allclose(z, 1.0)

    def test_revised_stands_keep_the_authored_leaf_area(self):
        for species in ("oak", "beech"):
            data = files("outshine.vegetation").joinpath(
                "data", f"stand-{species}.json"
            )
            base = PlantPlan.from_recipe(json.loads(data.read_text()))
            for form in (0, 1):
                with self.subTest(species=species, form=form):
                    area = stand_plan(species, form).summary()["leaf_area_m2"]
                    self.assertGreaterEqual(area, 0.95 * base.summary()["leaf_area_m2"])

    def test_low_forks_have_a_substantial_rising_leader(self):
        for low, high in (
            (avenue_plan(0), avenue_plan(1)),
            (stand_plan("oak", 0), stand_plan("oak", 1)),
            (stand_plan("beech", 0), stand_plan("beech", 1)),
        ):
            with self.subTest(seed=low.seed):
                stem, limb = low.axis(()), low.axis((0,))
                base, tip = low.radii(())
                parent_radius = base + limb.parent_parameter * (tip - base)
                end, *_ = arc_frame(limb.length, limb.bend, 0, 1)
                self.assertLess(limb.origin[2], 0.27 * stem.length)
                self.assertGreater(limb.frame[2, 1], 0.64)
                self.assertGreater((limb.frame @ end)[2], 0.30 * stem.length)
                self.assertGreater(low.radii((0,))[0], 0.80 * parent_radius)
                self.assertGreater(high.axis((0,)).origin[2], limb.origin[2] + 1)

    def test_flared_stem_follows_a_slope_without_entering_the_path(self):
        recipe = files("outshine.vegetation").joinpath("data", "stand-oak.json")
        plan = PlantPlan.from_recipe(json.loads(recipe.read_text()))
        source = SimpleNamespace(height=lambda xy: 0.18 * xy[:, 0] - 0.21 * xy[:, 1])
        terrain, _ = terrain_grid(source, 8)
        domain = shapely.box(-4, -4, 0.9, 4)
        position = np.array([0.0, 0.0, -0.08])
        height = partial(terrain_height, terrain)
        stem = rooted_stem(plan, domain, height, position, 0.62, 1.6, oak=True)

        vertices, faces = stem["vertices"], stem["faces"]
        collar = vertices[faces[faces[:, 0] == len(vertices) - 2, 1]]
        ground = terrain_height(terrain, collar[:, :2])
        self.assertTrue(domain.covers(shapely.Polygon(collar[:, :2])))
        np.testing.assert_allclose(collar[:, 2] - ground, -0.08, atol=1e-12)
        self.assertGreater(np.linalg.norm(collar[:, :2], axis=1).max(), 0.5)

        edges = np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
        _, counts = np.unique(edges, axis=0, return_counts=True)
        np.testing.assert_array_equal(counts, 2)

    def test_borneo_buttresses_reach_higher_and_follow_the_solved_ground(self):
        plan = stand_plan(BORNEO_TREE, 3)
        height = lambda xy: 0.14 * xy[:, 0] - 0.18 * xy[:, 1]
        domain = shapely.box(-4, -4, 1.0, 4)
        position = np.array([0, 0, -0.08])
        stem = rooted_stem(
            plan, domain, height, position, 0.41, 1.55, oak=False, buttresses=True,
        )
        vertices, faces = stem["vertices"], stem["faces"]
        collar = vertices[faces[faces[:, 0] == len(vertices) - 2, 1]]
        self.assertTrue(domain.covers(shapely.Polygon(collar[:, :2])))
        np.testing.assert_allclose(collar[:, 2] - height(collar[:, :2]), -0.08, atol=1e-12)
        self.assertGreater(np.linalg.norm(collar[:, :2], axis=1).max(), 1.0)
        for buttresses in (True, False):
            t, _, _, _, _, flare = stem_profile(
                plan, 1.55, oak=False, grounded=True, seed=plan.seed,
                buttresses=buttresses,
            )
            above = (t * plan.axis(()).length * 1.55) >= 1.0
            if buttresses:
                self.assertGreater(flare[above].max(), 0.25)
            else:
                self.assertLess(flare[above].max(), 0.05)

    def test_lateral_roots_keep_ground_contact_and_stay_out_of_the_path(self):
        plan = stand_plan("beech", 1)
        domain = shapely.box(-4, -4, 0.85, 4)
        position = np.array([0, 0, -0.08])
        scale = 1.6
        radius = plan.radii(())[0] * scale

        def height(xy):
            return 0.16 * xy[:, 0] - 0.18 * xy[:, 1]

        stem = rooted_stem(
            plan, domain, height, position, 0.56, scale, oak=False, seed=17
        )
        roots = tuple(lateral_roots(stem, position[:2], radius, domain, height, 0, 1))
        self.assertGreater(len(roots), 0)
        for vertices, faces in roots:
            foot = shapely.convex_hull(shapely.MultiPoint(vertices[:, :2]))
            self.assertTrue(domain.covers(foot))
            clearance = vertices[:, 2] - height(vertices[:, :2])
            self.assertGreater(clearance.max(), 0.08)
            self.assertLess(clearance.min(), -0.01)
            tip = np.unique(faces[faces[:, 0] == len(vertices) - 1])
            self.assertLess(clearance[tip].max(), 0)
            edges = np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
            _, counts = np.unique(edges, axis=0, return_counts=True)
            np.testing.assert_array_equal(counts, 2)
        self.assertEqual(
            list(lateral_roots(
                stem, position[:2], radius, domain, height, ROOTED_STEM_REACH_M, 1,
            )),
            [],
        )

    def test_slender_adult_hinoki_retains_grounded_lateral_roots(self):
        plan = obtusa.plan(2).wood
        domain = shapely.box(-2, -2, 0.25, 2)
        position = np.array([0, 0, -0.08])

        def height(xy):
            return -0.14 * xy[:, 0] + 0.18 * xy[:, 1]

        stem = rooted_stem(plan, domain, height, position, 0.0, 1.0, oak=False, seed=17)
        arguments = stem, position[:2], plan.radii(())[0], domain, height, 0, 1
        self.assertEqual(list(lateral_roots(*arguments)), [])
        roots = list(lateral_roots(*arguments, minimum_radius_m=0.085))
        self.assertTrue(roots)
        for vertices, faces in roots:
            self.assertTrue(domain.covers(shapely.MultiPoint(vertices[:, :2])))
            clearance = vertices[:, 2] - height(vertices[:, :2])
            self.assertGreater(clearance.max(), 0.01)
            tip = np.unique(faces[faces[:, 0] == len(vertices) - 1])
            self.assertLess(clearance[tip].max(), 0.0)

    def test_broadleaf_forks_share_one_closed_shell_and_retain_root_shape(self):
        from manifold3d import Error, Manifold, Mesh64

        for species, plan in (
            ("oak", stand_plan("oak", 0)),
            ("beech", stand_plan("beech", 0)),
            ("chestnut", avenue_plan(0)),
            ("chestnut", avenue_plan(1)),
            (reticulata.SPECIES, stand_plan(reticulata.SPECIES, 0)),
        ):
            with self.subTest(species=species, seed=plan.seed):
                oak = species == "oak"

                def height(xy):
                    return 0.50 * (xy[:, 0] - 5) + 0.20 * xy[:, 1]

                position = np.array([5.0, 0.0, -0.08])
                angle, scale = 0.69, 1.3
                stem = rooted_stem(
                    plan,
                    shapely.box(3, -3, 8, 3),
                    height,
                    position,
                    angle,
                    scale,
                    oak=oak,
                    seed=7291,
                )
                limbs = tuple(scaffold_parts(plan, 4, species))
                vertices, faces = joined_wood(
                    stem, limbs, position, angle, scale, plan.radii(())[0]
                )
                shell = Manifold(Mesh64(vertices.copy(), faces.copy()))
                self.assertEqual(shell.status(), Error.NoError)
                self.assertEqual(len(shell.decompose()), 1)
                root = stem["vertices"][
                    stem["vertices"][:, 2] - height(stem["vertices"][:, :2]) < 0
                ]
                self.assertGreater(len(root), 48)
                np.testing.assert_allclose(
                    cKDTree(vertices).query(root)[0], 0, atol=1e-10
                )

    def test_near_and_instanced_stems_enclose_the_same_first_branch(self):
        position = np.array([1.0, -2.0, -0.08])
        for species in ("oak", "beech", "chestnut"):
            for form in (0, 1):
                with self.subTest(species=species, form=form):
                    plan = (
                        avenue_plan(form)
                        if species == "chestnut"
                        else stand_plan(species, form)
                    )
                    oak = species == "oak"
                    rooted = rooted_stem(
                        plan,
                        shapely.box(-5, -5, 5, 5),
                        lambda xy: np.zeros(len(xy)),
                        position,
                        0,
                        1,
                        oak=oak,
                        seed=9217,
                    )
                    instance = template_stem(plan, oak=oak)
                    near, template = rooted["vertices"] - position, instance["vertices"]
                    stem, branch = plan.axis(()), plan.axis((0,))
                    _, direction, lateral, normal = arc_frame(
                        stem.length, stem.bend, 0, branch.parent_parameter
                    )
                    tangent = stem.frame @ direction
                    section_frame = stem.frame @ np.column_stack((lateral, normal))
                    radius, _ = plan.radii((0,))
                    for vertices, mesh in ((near, rooted), (template, instance)):
                        drift = lean_tree(plan, vertices, oak=oak) - vertices
                        from_union = vertices - drift - branch.origin
                        axial = from_union @ tangent
                        edges = mesh["faces"][:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
                        left, right = edges[
                            (axial[edges[:, 0]] * axial[edges[:, 1]]) < 0
                        ].T
                        weight = axial[left] / (axial[left] - axial[right])
                        cut = from_union[left] + weight[:, None] * (
                            from_union[right] - from_union[left]
                        )
                        cut = np.vstack((cut, from_union[abs(axial) < 1e-8]))
                        points = np.unique(np.round(cut @ section_frame, 8), axis=0)
                        angles = np.arctan2(points[:, 1], points[:, 0])
                        surface = shapely.Polygon(points[np.argsort(angles)])
                        self.assertTrue(surface.contains(shapely.Point(0, 0)))
                        self.assertGreater(
                            surface.boundary.distance(shapely.Point(0, 0)), radius
                        )
                    np.testing.assert_allclose(near[-1], template[-1], atol=1e-12)

    def test_roots_form_low_separate_ridges(self):
        for species in ("oak", "beech"):
            with self.subTest(species=species):
                plan = stand_plan(species, 0)
                radius, _ = plan.radii(())
                t, _, _, _, _, flare = stem_profile(
                    plan, 1, oak=species == "oak", grounded=True, seed=9217
                )
                high = t * plan.axis(()).length >= radius
                self.assertGreater(flare[0].max(), radius)
                self.assertLess(np.mean(flare[0] > 0.5 * radius), 0.30)
                self.assertLess(flare[high].max(), 0.30 * radius)

    def test_root_ridge_keeps_ground_contact_on_a_steep_grade(self):
        def height(points):
            return 0.8 * (points[:, 0] + 0.2 * points[:, 1])

        stem = rooted_stem(
            stand_plan("oak", 1),
            shapely.box(-3, -3, 1, 3),
            height,
            np.array([0, 0, -0.08]),
            15,
            1.1,
            oak=True,
            seed=30,
        )
        vertices, faces = stem["vertices"], stem["faces"]
        collar = vertices[faces[faces[:, 0] == len(vertices) - 2, 1]]
        np.testing.assert_allclose(collar[:, 2], height(collar[:, :2]) - 0.08)

    def test_stem_shortens_its_flare_when_root_rings_fold_on_steep_ground(self):
        def height(points):
            return 1.7 * (points[:, 0] + 0.164 * points[:, 1])

        position = np.array([0.0, 0.0, -0.08])
        plan = stand_plan("beech", 0)
        domain = shapely.box(-3, -3, 3, 3)
        flat = rooted_stem(
            plan,
            domain,
            lambda points: np.zeros(len(points)),
            position,
            6.02724,
            1.84,
            oak=False,
            seed=4120012605,
        )
        steep = rooted_stem(
            plan,
            domain,
            height,
            position,
            6.02724,
            1.84,
            oak=False,
            seed=4120012605,
        )
        vertices, faces = steep["vertices"], steep["faces"]
        base = faces[faces[:, 0] == len(vertices) - 2, 1]
        collar = vertices[base]
        np.testing.assert_allclose(collar[:, 2], height(collar[:, :2]) - 0.08)
        flat_reach = np.linalg.norm(flat["vertices"][base, :2], axis=1).max()
        self.assertLess(np.linalg.norm(collar[:, :2], axis=1).max(), flat_reach)

    def test_grounding_stays_watertight_across_a_shallow_surface_step(self):
        def height(points):
            x, y = points.T
            step = (x > 0.07) & (y > -0.404) & (y < -0.31)
            return 0.20 * x - 0.37 * y + 0.06 * step

        domain = shapely.box(-0.5, -0.5, 0.5, 0.5)
        stem = rooted_stem(
            stand_plan("oak", 0),
            domain,
            height,
            np.array([0.0, 0.0, -0.08]),
            5.562873572283974,
            1.5566229421025048,
            oak=True,
            seed=3802587206,
        )
        vertices, faces = stem["vertices"], stem["faces"]
        collar = vertices[faces[faces[:, 0] == len(vertices) - 2, 1]]
        np.testing.assert_allclose(collar[:, 2], height(collar[:, :2]) - 0.08)
        edges = np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
        np.testing.assert_array_equal(np.unique(edges, axis=0, return_counts=True)[1], 2)

    def test_steep_cut_collar_keeps_its_ground_contact_and_joins_the_upper_stem(self):
        def height(points):
            return points @ [0.93, -5.35]

        plan = stand_plan("beech", 1)
        scale = 1.6367244090229605
        position = np.array([0.0, 0.0, -0.08])
        domain = shapely.box(-0.50, -0.50, 0.50, 0.50)
        rotation = 1.6139950597191932
        seed = 1103270977
        rooted = rooted_stem(
            plan, domain, height, position, rotation, scale, oak=False, seed=seed
        )
        level = rooted_stem(
            plan, domain, lambda points: np.zeros(len(points)),
            position, rotation, scale, oak=False, seed=seed,
        )
        vertices, faces = rooted["vertices"], rooted["faces"]
        collar = vertices[faces[faces[:, 0] == len(vertices) - 2, 1]]
        np.testing.assert_allclose(collar[:, 2], height(collar[:, :2]) - 0.08)
        high = level["vertices"][:, 2] > 7
        np.testing.assert_allclose(vertices[high], level["vertices"][high])
