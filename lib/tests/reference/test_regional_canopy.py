import json
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.geodesy import local_metric, metres_at
from outshine.vegetation import NeedledPlant
from outshine.vegetation.coastal_conifer import vertical_height
from outshine.vegetation.forest_inventory import (
    CONIFER_RECIPES,
    SCANFI_RECIPES,
    ForestInventory,
    ForestStructure,
)
from outshine.vegetation.guinean_forest import BARK as GUINEAN_BARK
from outshine.vegetation.guinean_forest import GUINEAN_TREE
from outshine.vegetation.plant_sites import site_rank
from outshine.vegetation.plants.abies import kawakamii
from outshine.vegetation.plants.chamaecyparis import obtusa
from outshine.vegetation.plants.juniperus.virginiana import REDCEDAR, redcedar_plan
from outshine.vegetation.plants.nothofagus import nitida
from outshine.vegetation.plants.picea import abies, engelmannii, mariana
from outshine.vegetation.plants.pinus import banksiana, jeffreyi, sylvestris
from outshine.vegetation.plants.populus import tremuloides
from outshine.vegetation.plants.pseudotsuga import menziesii
from outshine.vegetation.plants.thuja import plicata
from outshine.vegetation.plants.tsuga import heterophylla, sieboldii
from outshine.vegetation.regional_canopy import (
    CROWN_HEIGHT_M,
    WOODLAND_WIDTH_M,
    CrownView,
    StandRows,
    broadleaf_crown,
    compact_woodland_crown,
    crown_batches,
    crown_template,
    hull_mesh,
    rooted_crowns,
    woodland_visibility,
)
from outshine.vegetation.sparse_canopy import WIDTH_STEPS, _width_variant
from outshine.vegetation.woodland import (
    COARSE_LEAF_STEP,
    DISTANT_LEAF_STEP,
    curved_branch_segments,
    geometry,
    scaffold_parts,
    stand_plan,
    tree_batches,
)
from outshine.vegetation.woodland_placement import habitat
from outshine.vegetation.woodland_sites import DenseCanopy, mature_stand, woodland_sites
from outshine.vegetation.woodland_stem import lean_tree, scaffold_mesh, stem_profile
from outshine.world.regional import stand_sources
from PIL import Image, ImageDraw


def projected_pixels(mesh, heading, elevation, samples_per_m=32):
    vertices, faces = map(np.asarray, mesh)
    yaw, pitch = np.deg2rad([heading, elevation])
    side = np.array([np.cos(yaw), -np.sin(yaw), 0])
    up = np.array(
        [-np.sin(yaw) * np.sin(pitch), -np.cos(yaw) * np.sin(pitch), np.cos(pitch)]
    )
    pixels = np.floor(samples_per_m * (vertices @ np.column_stack((side, up)))).astype(int)
    pixels -= pixels.min(axis=0)
    mask = Image.new("1", tuple(pixels.max(axis=0) + 1))
    draw = ImageDraw.Draw(mask)
    for triangle in pixels[faces].tolist():
        draw.polygon([tuple(point) for point in triangle], fill=1)
    return np.count_nonzero(mask)


class RegionalCanopyTest(unittest.TestCase):
    def test_spruce_probe_reuses_spray_vertices_and_preserves_projected_cover(self):
        for form in (0, 1):
            anchors = np.array([[0., 0., 0., 0., 1.]])
            _, meshes, _ = next(crown_batches([((abies.SPECIES, form, 32), anchors)]))
            vertices, faces = meshes[abies.FOLIAGE]
            reduced = abies.probe_spray_faces(vertices, faces)
            self.assertLess(len(reduced), len(faces) / 4)
            self.assertTrue(np.all((0 <= reduced) & (reduced < len(vertices))))
            for heading, pitch in ((0, 0), (47, 10), (114, 10), (0, 33), (0, 90)):
                full = projected_pixels((vertices, faces), heading, pitch, 96)
                coarse = projected_pixels((vertices, reduced), heading, pitch, 96)
                with self.subTest(form=form, heading=heading, pitch=pitch):
                    self.assertAlmostEqual(coarse / full, 1., delta=0.15)
            reordered = faces[::-1]
            self.assertIs(abies.probe_spray_faces(vertices, reordered), reordered)

    def test_regional_light_views_share_only_matching_forms_and_leaf_area(self):
        anchors = np.array([[0., 0., 0., 0., 1.]])
        keys = [("oak", 0, 128), ("oak", 0, 1024), ("oak", 1, 128), ("beech", 0, 128)]
        batches = list(crown_batches((key, anchors) for key in keys))
        families = [mesh.probe_family for _, mesh, _ in batches]
        self.assertEqual(families[0], families[1])
        self.assertEqual(len(set(families)), 3)
        self.assertEqual([mesh.probe_step for _, mesh, _ in batches], [128, 1024, 128, 128])
        _, seasonal, _ = next(crown_batches([(keys[0], anchors)], deciduous_leaf_area=0.5))
        self.assertNotIn(seasonal.probe_family, families)

    def test_tile_rows_preserve_order_and_own_shared_edges_once(self):
        xy = np.array([[0, 0], [-1, 0], [0, -1], [0, 0], [-1, -1], [1, 1]], dtype=float)
        marks = np.arange(18).reshape(6, 3)
        rows = StandRows(xy, marks)
        for bounds, members in (
            ((0, 0, 1, 1), [0, 3]),
            ((-1, 0, 0, 1), [1]),
            ((-1, -1, 0, 0), [4]),
            ((0, -1, 1, 0), [2]),
            ((1, 0, 2, 1), []),
            ((-1, -1, 1, 1), [0, 1, 2, 3, 4]),
        ):
            points, selected = rows.select(bounds)
            np.testing.assert_array_equal(points, xy[members])
            np.testing.assert_array_equal(selected, marks[members])

    @patch("outshine.vegetation.woodland_sites.tile_sites", return_value=())
    def test_primary_branches_fit_between_facades_and_rail_corridors(self, _sites):
        extent = shapely.box(0, -40, 400, 40)
        source = SimpleNamespace(
            lat=48.6,
            lon=8.2,
            datum=100,
            metres=np.array([73_000, 111_000]),
            features=(),
            metric_features=lambda *_: (),
            height=lambda xy: np.zeros(len(xy)),
        )
        xy = np.array([[211, -15], [213.6, -5], [213.6, 5], [219, 15], [224, 18]])
        marks = np.array([[0.8, 0.25, scale] for scale in (1, 1, 1.5, 1.5, 1)])
        batches = tree_batches(
            source,
            250,
            12,
            760,
            extent,
            riverside=(xy, marks),
            crown_obstacles=(shapely.box(200, -20, 210, 20), shapely.box(225, -40, 229, 40)),
        )
        roots = [
            root[:2]
            for species, _, _, rows in batches
            if species == "beech"
            for root in rows
        ]
        np.testing.assert_allclose(sorted(roots, key=lambda row: row[1]), xy[[1, 3]])

    def test_broadleaf_handoff_keeps_the_same_projected_leaf_geometry(self):
        extent = shapely.box(0, -40, 400, 40)
        features = (("landcover", extent, {"class": "wood"}),)
        source = SimpleNamespace(
            lat=48.6, lon=8.2, datum=100, metres=np.array([73_000, 111_000]),
            features=features, metric_features=lambda *_: features,
            height=lambda xy: np.zeros(len(xy)),
        )
        xy = np.array([[247., -10.], [247., 10.], [253., -10.], [253., 10.]])
        marks = np.array([[0.20, 0.26, 1.6], [0.65, 0.513, 1.3]] * 2)
        stand = xy, marks
        terrain = [(np.array([[250, -40, 0], [400, -40, 0], [400, 40, 0], [250, 40, 0]]),
                    [[0, 1, 2, 3]])]
        for altitude in (65., 263., 1000.):
            with self.subTest(altitude=altitude), patch(
                "outshine.vegetation.woodland_sites.tile_sites", return_value=(),
            ):
                local = {
                    species: (step, mesh["foliage"], roots)
                    for species, step, mesh, roots in tree_batches(
                        source, 250, 12, 760, extent, eye_z=altitude,
                        mature=stand, deciduous_leaf_area=0.5,
                    )
                }
                regional = list(rooted_crowns(
                    source, {}, {}, terrain, 760, 12, stand, (250, -40, 400, 40),
                    distant_woodland=True,
                    crown_view=CrownView(np.array([0., 0., altitude]), source.height),
                ))
                self.assertEqual(set(local), {"oak", "beech"})
                self.assertEqual(len(regional), 2)
                for key, anchors in regional:
                    species, _, group = key
                    local_group, local_foliage, local_anchors = local[species]
                    self.assertEqual(group, local_group)
                    np.testing.assert_allclose(anchors[:, 3:], local_anchors[:, 3:], atol=1e-6)
                    _, mesh, _ = next(crown_batches([(key, anchors)], deciduous_leaf_area=0.5))
                    for a, b in zip(local_foliage, mesh["foliage"], strict=True):
                        np.testing.assert_array_equal(a, b)

    def test_crown_anchors_and_templates_stay_fixed_during_an_approach(self):
        source = SimpleNamespace(lat=0.0, lon=0.0, datum=0.0, metres=metres_at(0.0))
        xy = np.array([[2200., 0.], [3500., 0.]])
        marks = np.tile([0.25, 0.4, 1.0], (len(xy), 1))
        vertices = np.array([[1900., -30., 0.], [3800., -30., 0.], [2800., 500., 0.]])
        floor = [(vertices, np.array([[0, 1, 2]]))]

        def crowns(east):
            view = CrownView(np.array([east, 0., 7.]), lambda xy: np.zeros(len(xy)))
            return dict(rooted_crowns(
                source, None, {}, floor, 880, 41, (xy, marks), (0, -50, 4000, 50),
                distant_woodland=True, crown_view=view,
            ))

        far = crowns(0.)
        near = crowns(1300.)

        key = ("oak", 1, "compact")
        self.assertEqual(far.keys(), {key})
        self.assertEqual(near.keys(), {key})
        np.testing.assert_array_equal(far[key][:, :2], xy[:1])
        np.testing.assert_array_equal(near[key][:, :2], xy)
        np.testing.assert_array_equal(near[key][:1], far[key])

    def test_dormant_regional_crowns_keep_anchors_and_evergreen_meshes(self):
        anchors = np.array([[1000, -340, 12, 1.3, 1.15]])
        sites = [(("oak", 1, "compact"), anchors), ((abies.SPECIES, 1), anchors)]
        dormant, spruce = list(crown_batches(sites, deciduous_leaf_area=0))
        partial, _ = list(crown_batches(sites, deciduous_leaf_area=0.5))
        full, spruce_control = list(crown_batches(sites))
        self.assertEqual(set(dormant[1]), {"oak bark"})
        self.assertIn("foliage", partial[1])
        self.assertIn("foliage", full[1])
        np.testing.assert_array_equal(dormant[2], full[2])
        for bare, foliated in zip(dormant[1]["oak bark"], partial[1]["oak bark"], strict=True):
            np.testing.assert_array_equal(bare, foliated)
        for name in spruce[1]:
            for bare, foliated in zip(spruce[1][name], spruce_control[1][name], strict=True):
                np.testing.assert_array_equal(bare, foliated)

    def test_scanfi_conifers_use_observed_height_and_share_lod_optics(self):
        source = SimpleNamespace(lon=-95., lat=51., metres=np.array([70000, 111000]))
        shape = (192, 192)
        window = ((0.0004, 0., -95.04, 0., -0.0003, 51.03),
                  np.full(shape, 8.), np.full(shape, 50.))
        species = (banksiana, mariana)
        stands = [
            ({"scanfi_species": recipe.SPECIES, "camera_years": [2024, 2025]},
             shapely.box(west, 50.998, west + 0.002, 51.002))
            for recipe, west in zip(species, (-95.002, -95.), strict=True)
        ]
        pine, footprint = stands[0]
        stands[0] = (pine, footprint.union(shapely.box(-94.998, 51.001, -94.996, 51.003)))
        atlas = SimpleNamespace(
            species=SimpleNamespace(records={recipe.TAXON_ID: {} for recipe in species}),
            geology_indices={}, forest_stands=lambda extent: iter(stands),
            forest_structure=lambda extent, year: window,
        )
        self.assertIsNone(ForestInventory.from_atlas(
            atlas, source, 250, utc=datetime(2020, 7, 15, tzinfo=UTC),
        ))
        inventory = ForestInventory.from_atlas(
            atlas, source, 250, utc=datetime(2024, 7, 15, tzinfo=UTC),
        )
        selected, scale = inventory.classify(
            np.array([[-45., 0.], [45., 0.], [220., 0.], [220., 200.]]),
            np.full((4, 3), (0.41, 0.32, 1.1)), True,
        )
        self.assertEqual(list(selected), [banksiana.SPECIES, mariana.SPECIES, "", banksiana.SPECIES])
        self.assertAlmostEqual(scale[0] * banksiana.HEIGHTS_M[1], scale[1] * mariana.HEIGHTS_M[1])
        recruitment = inventory.dense_canopy.recruitment_fraction(
            np.array([[-45., 0.], [45., 0.], [220., 0.]]),
        )
        self.assertGreater(recruitment[:2].min(), 0.5)
        self.assertEqual(recruitment[2], 0)
        anchor = np.array([[0, 0, 0, 0, 1]])
        for recipe in species:
            self.assertLessEqual(len(crown_template(recipe.SPECIES, 1)[0][1]), 120)
            self.assertLess(len(compact_woodland_crown(recipe.SPECIES, 1)[1]), 120)
            for key in ((recipe.SPECIES, 1), (recipe.SPECIES, 1, "compact")):
                self.assertIn(recipe.CROWN, next(crown_batches([(key, anchor)]))[1])

    def test_scanfi_crown_lods_keep_projected_foliage(self):
        for recipe in (banksiana, mariana):
            plant = recipe.plan(1)
            vertices, faces = recipe.foliage_mesh(plant, 4)
            nearby = lean_tree(plant.wood, vertices, oak=False), faces
            regional = crown_template(recipe.SPECIES, 1)[0]
            compact = compact_woodland_crown(recipe.SPECIES, 1)
            for elevation in (0, 20, 55, 90):
                for bearing in (15, 55, 100, 160):
                    with self.subTest(species=recipe.SPECIES, elevation=elevation, bearing=bearing):
                        areas = [
                            projected_pixels(mesh, bearing, elevation, samples_per_m=24)
                            for mesh in (nearby, regional, compact)
                        ]
                        for area in areas[1:]:
                            self.assertGreater(area / areas[0], 0.78)
                            self.assertLess(area / areas[0], 1.25)

    def test_mapped_taiwan_fir_keeps_its_layered_crown_and_filtered_material(self):
        source = SimpleNamespace(lat=24.17, lon=121.28, metres=np.array([102000, 111000]))
        inventory = ForestInventory(
            [({"taiwan_formation": 1}, shapely.box(121.27, 24.16, 121.29, 24.18))], source,
        )
        species, sizes = inventory.classify(
            np.array([[0, 0], [2000, 0]]), np.array([[0.1, 0.5, 1.425]] * 2), True,
        )
        np.testing.assert_array_equal(species, [kawakamii.SPECIES, ""])
        np.testing.assert_allclose(sizes, [np.mean(kawakamii.ADULT_SCALE), 1.425])

        detail = crown_template(kawakamii.SPECIES, 1)[0]
        compact = compact_woodland_crown(kawakamii.SPECIES, 1)
        self.assertLess(len(compact[1]), len(detail[1]))
        for azimuth, elevation in ((0, 15), (35, 15), (110, 30), (0, 90)):
            with self.subTest(azimuth=azimuth, elevation=elevation):
                ratio = projected_pixels(compact, azimuth, elevation) / projected_pixels(
                    detail, azimuth, elevation,
                )
                self.assertTrue(0.8 < ratio < 1.25, ratio)
        anchor = np.array([[0, 0, 0, 0, 1]])
        keys = [(kawakamii.SPECIES, 1), (kawakamii.SPECIES, 1, "compact")]
        for _, meshes, _ in crown_batches((key, anchor) for key in keys):
            self.assertIn(kawakamii.CROWN, meshes)

    def test_spruce_recruitment_responds_to_observed_cover_and_keeps_shared_anchors(self):
        source = SimpleNamespace(lat=48.6, lon=8.2, metres=np.array([73000, 111000]))
        grid = (0.0001, 0, 8.1968, 0, -0.0001, 48.6032)
        cover = np.full((64, 64), 75.0)
        cover[:, :32] = 25
        structure = ForestStructure(grid, np.full_like(cover, 23.0), cover)
        inventory = ForestInventory(
            [({"dlr_tree_species": 1}, shapely.box(8.19, 48.59, 8.21, 48.61))],
            source, structure=structure,
        )
        dense = inventory.dense_canopy
        extra = np.array([[-80, 0], [100, 0]])
        open_fraction, closed_fraction, outside = inventory.spruce_recruitment(
            np.vstack((extra, [260, 0])),
        )
        self.assertEqual(open_fraction, 0)
        self.assertGreater(closed_fraction, 0)
        self.assertEqual(outside, 0)

        domain = shapely.box(-200, -60, 200, 60).difference(shapely.box(70, -10, 80, 10))
        regular = np.array([[0, 20]])
        marks = np.array([[0.33, 0.125, 0.61]])
        with patch(
            "outshine.vegetation.woodland_sites.tile_sites",
            side_effect=([(regular, marks.copy())], [(extra, np.tile(marks, (2, 1)))], []),
        ) as sample:
            stand = mature_stand(source, domain, 220, 12, [], dense_canopy=dense)
            positions, _, canopy = woodland_sites(
                source, domain, np.zeros(2), 140, 12, mature=stand, dense_canopy=dense,
            )
        self.assertTrue(sample.call_args_list[1].kwargs["footprint"].equals(domain))
        np.testing.assert_array_equal(positions, [regular[0], extra[1]])
        self.assertTrue(canopy.all())

    def test_a_dated_roof_height_sets_adult_conifer_size(self):
        source = SimpleNamespace(lat=48.6, lon=8.2, metres=np.array([73000, 111000]))
        grid = (0.0001, 0, 8.1968, 0, -0.0001, 48.6032)
        height = np.full((64, 64), 26.0)
        cover = np.full((64, 64), 54.0)
        cover[:, :12] = 0
        structure = ForestStructure(grid, height, cover)
        inventory = ForestInventory(
            [({"dlr_tree_species": 1}, shapely.box(8.19, 48.59, 8.21, 48.61))],
            source, structure=structure,
        )
        xy = np.array([[0, 0], [5, 0], [-204, 0], [290, 0]])
        marks = np.tile([0.2, 0.5, 1.425], (4, 1))
        species, scale = inventory.classify(xy, marks, [True, False, True, True])
        np.testing.assert_array_equal(species, [abies.SPECIES] * 4)
        np.testing.assert_allclose(scale, [0.93 * 26 / abies.HEIGHTS_M[1], 1.425, 1.425, 1.425])

    def test_offset_view_resolves_nearby_regional_spruce_on_the_same_roots(self):
        source = SimpleNamespace(
            metres=metres_at(48), lat=48, lon=8, datum=1000, features=(),
            metric_features=lambda *_: (),
        )
        xy = np.array([[350., 0.], [410., 0.], [630., 0.]])
        marks = np.tile([0.15, 0.2, 1.0], (3, 1))
        ground = [(np.array([[300, -5, 3], [640, -5, 3], [640, 5, 3], [300, 5, 3]]),
                   np.array([[0, 1, 2, 3]]))]

        def observe(eye):
            view = CrownView(np.array(eye), lambda xy: np.full(len(xy), 3.0))
            with patch("outshine.vegetation.regional_canopy.conifer_sites",
                       return_value=np.ones(3, dtype=bool)):
                return dict(rooted_crowns(
                    source, {}, {}, ground, 720, 12, (xy, marks), (300, -5, 640, 5),
                    distant_woodland=True, crown_view=view,
                ))

        near = observe((335, 0, 5))
        distant = observe((335, 0, 300))
        species = abies.SPECIES
        self.assertEqual(set(distant), {(species, 1)})
        np.testing.assert_array_equal(near[species, 1, 16], distant[species, 1][:1])
        np.testing.assert_array_equal(near[species, 1, 32], distant[species, 1][1:2])
        np.testing.assert_array_equal(near[species, 1], distant[species, 1][2:])
        for _, meshes, positions in crown_batches(near.items()):
            if positions[0, 0] < 630:
                self.assertIn(abies.BARK, meshes)
                self.assertIn(abies.FOLIAGE, meshes)
                self.assertNotIn(abies.CROWN, meshes)
            else:
                self.assertIn(abies.CROWN, meshes)

    def test_distant_norway_spruce_retains_whorls_and_varies_the_crown(self):
        anchors = np.array([[0, 0, 0, 0.1, 1], [20, 0, 0, 2.0, 1], [40, 0, 0, 5.6, 1]])
        batches = list(crown_batches([((abies.SPECIES, 1, "compact"), anchors)]))
        np.testing.assert_array_equal(np.concatenate([row[2] for row in batches]), anchors)
        for variant, (_, surfaces, _) in enumerate(batches):
            self.assertEqual(tuple(surfaces), (abies.CROWN,))
            crown = surfaces[abies.CROWN]
            vertices, faces = crown
            self.assertLessEqual(len(faces), 72)
            envelope = hull_mesh(vertices)
            expanded = abies.regional_crown(variant, False)
            self.assertLessEqual(len(expanded[1]), 144)
            for heading, pitch in ((0, 10), (47, 10), (114, 10), (0, 33), (0, 90)):
                compact_area = projected_pixels(crown, heading, pitch)
                detailed_area = projected_pixels(expanded, heading, pitch)
                self.assertGreater(compact_area, 0.85 * detailed_area)
                self.assertLess(compact_area, 1.15 * detailed_area)
                self.assertLess(compact_area, 0.88 * projected_pixels(envelope, heading, pitch))
        areas = [projected_pixels(row[1][abies.CROWN], 15, 10) for row in batches]
        self.assertEqual(len(set(areas)), 3)

    @patch("outshine.vegetation.montane_trees.climate_normals")
    def test_distant_woodland_keeps_visible_crowns_on_the_same_rooted_support(self, normals):
        normals.return_value.sample.return_value = SimpleNamespace(
            annual_balance=1.0, warmest_temperature=22.0,
        )
        source = SimpleNamespace(
            metres=np.array([73_000, 111_000]), lat=48.60, lon=8.20, datum=1100, features=(),
            metric_features=lambda *args: (),
        )
        xy = np.array([[350, 1], [1100, 1], [2300, 1], [2315, 1], [7000, 1]], dtype=float)
        marks = np.tile((0.1, 0.25, 1.5), (len(xy), 1))
        marks[1, 2] = 0.64
        terrain = [
            (np.array([[x - 5, -5, 3], [x + 5, -5, 3], [x + 5, 5, 3], [x - 5, 5, 3]]),
             np.array([[0, 1, 2, 3]]))
            for x in (350, 1100, 2300, 7000)
        ]
        arguments = (source, {}, {}, terrain, 760, 12, (xy, marks), (0, -10, 8000, 10))
        near = list(rooted_crowns(*arguments))
        near_and_far = list(rooted_crowns(*arguments, distant_woodland=True))
        [compact, detailed] = near_and_far
        self.assertEqual(compact[0], ("oak", 0, "compact"))
        np.testing.assert_allclose(compact[1][0, :3], (2300, 1, 2.9))
        self.assertEqual(detailed[0], near[0][0])
        np.testing.assert_array_equal(detailed[1], near[0][1])
        _, meshes, _ = next(crown_batches([compact]))
        self.assertEqual(tuple(meshes), ("foliage",))
        self.assertLessEqual(len(meshes["foliage"][1]), 24)

    def test_woodland_retention_matches_the_share_given_to_the_renderer(self):
        latitude = 48.6
        source = SimpleNamespace(
            lat=latitude, lon=8.2, metres=metres_at(latitude), datum=100,
            features=(), metric_features=lambda *_: (),
        )
        low, high = np.array([[2950., -700.], [3420., 700.]])
        rng = np.random.default_rng(7392)
        xy = rng.uniform(low, high, (24_000, 2))
        marks = np.column_stack((rng.random((len(xy), 2)), np.full(len(xy), 1.2)))
        terrain = [(np.array([[2950, -700, 3], [3420, -700, 3],
                              [3420, 700, 3], [2950, 700, 3]]), np.array([[0, 1, 2, 3]]))]
        focal = 760
        expected = woodland_visibility(WOODLAND_WIDTH_M * marks[:, 2], np.linalg.norm(xy, axis=1), focal)
        crowns = rooted_crowns(source, {}, {}, terrain, focal, 12, (xy, marks), (low, high), distant_woodland=True)
        retained = sum(len(anchors) for _, anchors in crowns)
        self.assertAlmostEqual(retained / len(xy), expected.mean(), delta=0.012)

    def test_tree_retention_rank_is_stable_across_the_date_line(self):
        lat = np.array([73.604, 73.602, 73.599, 73.601])
        lon = np.array([179.996, -179.997, -179.995, 179.992])
        ranks = []
        for frame_lat, frame_lon in ((73.60, 179.99), (73.61, -179.99)):
            metres = metres_at(frame_lat)
            source = SimpleNamespace(lat=frame_lat, lon=frame_lon, metres=metres)
            xy = local_metric(lon, lat, (frame_lon, frame_lat), metres)
            ranks.append(site_rank(source, xy, 12))
        np.testing.assert_array_equal(ranks[0], ranks[1])
        self.assertEqual(len(np.unique(ranks[0])), len(lat))

    def test_rocky_mountain_stands_keep_their_anchors_across_aspen_leaf_drop(self):
        source = SimpleNamespace(
            lat=39.0, lon=-107.0, datum=2900, metres=np.array([86_000, 111_000]),
            metric_features=lambda *_: (),
        )
        bounds = (0, 0, 100, 40)
        origin = np.array([source.lon, source.lat])
        records = tuple(
            ({"landfire_evt": code}, shapely.transform(area, lambda xy: origin + xy / source.metres))
            for code, area in (
                (7011, shapely.box(0, 0, 50, 40)),
                (7055, shapely.box(50, 0, 100, 40)),
            )
        )
        xy = np.array([[30.0, 20.0], [80.0, 20.0]])
        marks = np.array([[0.37, 0.45, 1.4], [0.78, 0.21, 1.5]])
        terrain = [(np.array([[0, 0, 0], [100, 0, 0], [100, 40, 0], [0, 40, 0]]), [[0, 1, 2, 3]])]
        batches = []
        for month, day in ((7, 21), (9, 25), (11, 10)):
            inventory = ForestInventory(records, source, utc=datetime(2014, month, day, tzinfo=UTC))
            crowns = rooted_crowns(source, {}, {}, terrain, 700, 12, (xy, marks), bounds, inventory=inventory)
            batches.append(list(crown_batches(crowns)))
        for season in batches[1:]:
            for (_, _, summer), (_, _, subsequent) in zip(batches[0], season, strict=True):
                np.testing.assert_array_equal(summer, subsequent)
        season_parts = [
            next(parts for name, parts, _ in batch if tremuloides.SPECIES in name)
            for batch in batches
        ]
        self.assertIn(tremuloides.CROWN_FOLIAGE[0], season_parts[0])
        self.assertTrue(set(tremuloides.CROWN_FOLIAGE[2:]) & season_parts[1].keys())
        self.assertEqual(set(season_parts[2]), {tremuloides.BARK})
        for batch in batches:
            spruce = next(parts for name, parts, _ in batch if engelmannii.SPECIES in name)
            self.assertIn(engelmannii.LEAVES, spruce)

    def test_aspen_regional_foliage_keeps_the_local_autumn_projection(self):
        from outshine.vegetation.regional_canopy import aspen_crown

        season = 3
        foliage = tremuloides.SEASON_FOLIAGE[season]
        local = geometry(
            tremuloides.plan(1), DISTANT_LEAF_STEP, has_stem=False,
            species=tremuloides.SPECIES, season=season,
        )[foliage]
        coarse = aspen_crown(1, season)[foliage]
        for heading, pitch in ((0, 0), (45, 15), (90, 0), (0, 90)):
            ratio = projected_pixels(coarse, heading, pitch) / projected_pixels(local, heading, pitch)
            self.assertGreater(ratio, 0.85)
            self.assertLess(ratio, 1.18)

    def test_stand_sources_retain_open_waterway_axes(self):
        receipt = {"kind": "vector", "tile": (14, 999, 999), "url": "tile"}
        axis = shapely.LineString(((0, -5), (0, 5)))
        feature = ("waterway", axis, {"class": "stream"})

        def metric_features(_, layers, data):
            if "waterway" in layers:
                yield data["waterway"]

        source = SimpleNamespace(receipts=(receipt,), metric_features=metric_features)
        transport = SimpleNamespace(receipts=(), nearby={"tile": {"waterway": feature}})
        bounds = np.array([[-10, 10], [10, -10]])
        with patch("outshine.world.regional.tile_rect", return_value=bounds):
            inputs = stand_sources(source, transport, 30)
        self.assertEqual(inputs.features, [feature])

    def test_fuji_adult_boles_span_the_plot_diameters_at_the_same_height(self):
        for recipe, limits_cm in ((obtusa, (14, 34)), (sieboldii, (18, 36))):
            for height in np.linspace(*recipe.CANOPY_RANGE_M, 3):
                diameters = []
                for form in (2, 1, 3):
                    plant = recipe.plan(form)
                    scale = height / vertical_height(recipe.plan(1))
                    self.assertAlmostEqual(vertical_height(plant) * scale, height)
                    with self.subTest(species=recipe.SPECIES, form=form, height=height):
                        stations, _, _, _, sections, flare = stem_profile(
                            plant.wood, scale, oak=False, grounded=True, seed=13,
                        )
                        sample = 1.38 / (plant.wood.axis(()).length * scale)
                        radii = [np.interp(sample, stations, r) for r in (sections + flare).T]
                        diameter = 2 * np.sqrt(np.mean(np.square(radii)))
                        self.assertGreaterEqual(round(diameter * 100), limits_cm[0])
                        self.assertLessEqual(round(diameter * 100), limits_cm[1])
                        diameters.append(diameter)
                self.assertTrue(np.all(np.diff(diameters) > 0.025))

    def test_fuji_girth_forms_match_between_woodland_and_regional_batches(self):
        extent = shapely.box(0, 0, 100, 40)
        features = (("landcover", extent, {"class": "wood"}),)
        source = SimpleNamespace(
            lat=35.48, lon=138.65, datum=1000, metres=np.array([90_600, 111_000]),
            features=features, metric_features=lambda *_: features,
            height=lambda xy: np.zeros(len(xy)),
        )
        positions = np.array([[x, y] for y in (10, 22) for x in (42, 51, 60)], dtype=float)
        rotations = (np.array([11, 90, 213]) + [0.10, 0.43, 0.87]) / 256
        marks = np.column_stack((np.repeat([0.05, 0.85], 3), np.tile(rotations, 2), np.full(6, 1.4)))
        stand = positions, marks
        inventory = ForestInventory((), source, fuji_lava=extent)
        with (
            patch("outshine.vegetation.woodland_sites.tile_sites", return_value=()),
            patch("outshine.vegetation.woodland.geometry", side_effect=lambda plant, *a, **k: plant),
        ):
            near = {
                (species, *row[:2]): plant.wood.radii(())[0]
                for species, _, plant, placements in tree_batches(
                    source, 100, 12, 700, extent, mature=stand, inventory=inventory,
                )
                for row in placements
            }
        terrain = [(np.array([[0, 0, 0], [100, 0, 0], [100, 40, 0], [0, 40, 0]]), [[0, 1, 2, 3]])]
        regional = {
            (species, *row[:2]): CONIFER_RECIPES[species].plan(form).wood.radii(())[0]
            for (species, form), placements in rooted_crowns(
                source, {}, {}, terrain, 700, 12, stand, extent.bounds, inventory=inventory,
            )
            for row in placements
        }
        expected = {
            (recipe.SPECIES, x, y): recipe.plan(form).wood.radii(())[0]
            for recipe, y in ((obtusa, 10), (sieboldii, 22))
            for x, form in zip((42, 51, 60), (2, 1, 3), strict=True)
        }
        self.assertEqual(near, expected)
        self.assertEqual(regional, expected)

    def test_western_hemlock_lower_limbs_and_sprays_sweep_down(self):
        def pitch(axis, stations):
            tangent = axis.sample(stations)[1] @ axis.frame[2]
            return np.rad2deg(np.arcsin(tangent))

        for form in (0, 1):
            with self.subTest(form=form):
                wood = heterophylla.plan(form).wood
                limbs = wood.children(())
                third = len(limbs) // 3
                lower, upper = limbs[:third], limbs[-third:]

                collar, outer = np.array([
                    pitch(wood.axis(path), [0, 0.65]) for path in lower
                ]).T
                self.assertGreater(np.ptp(collar), 20)
                self.assertTrue(np.all(outer < collar - 15))
                self.assertLess(np.median(outer), -15)
                self.assertGreater(
                    np.median([pitch(wood.axis(path), 0.25) for path in upper]), 0
                )
                spray_tips = [
                    pitch(wood.axis(twig), 1)
                    for limb in lower for twig in wood.children(limb)
                ]
                self.assertLess(np.median(spray_tips), -25)

    def test_young_hemlock_live_crown_narrows_toward_its_base(self):
        wood = heterophylla.plan(0).wood
        limbs = [wood.axis(path) for path in wood.children(())]
        lower, middle, _ = np.array_split(limbs, 3)
        self.assertLess(
            np.median([axis.length for axis in lower]),
            0.75 * np.median([axis.length for axis in middle]),
        )
        inner_pitches = [
            np.rad2deg(np.arcsin(axis.sample(0.25)[1] @ axis.frame[2]))
            for axis in lower
        ]
        self.assertLess(np.median(inner_pitches), -23)
        middle_pitches = [
            np.rad2deg(np.arcsin(axis.sample(0.65)[1] @ axis.frame[2]))
            for axis in middle
        ]
        self.assertLess(np.median(middle_pitches), -28)
        for limb in (*lower, *middle):
            tangents = limb.sample([0.0, 0.25, 0.75, 1.0])[1] @ limb.frame.T
            turns = np.arccos(np.clip(
                [tangents[0] @ tangents[1], tangents[2] @ tangents[3]], -1, 1
            ))
            self.assertGreater(turns[1], 1.5 * turns[0])
        for limb in middle:
            sprays = [wood.axis(path) for path in wood.children(limb.path)]
            self.assertLess(sprays[0].parent_parameter, 0.13)
            self.assertGreater(sprays[len(sprays) // 2].length, sprays[0].length)

    def test_young_hemlock_laterals_descend_through_the_outer_spray(self):
        wood = heterophylla.plan(0).wood
        laterals = [
            wood.axis(path) for limb in wood.children(()) for path in wood.children(limb)
        ]
        outer_pitch = [
            np.rad2deg(np.arcsin(axis.sample(0.65)[1] @ axis.frame[2])) for axis in laterals
        ]
        self.assertLess(np.percentile(outer_pitch, 90), -15)
        self.assertLess(max(axis.length for axis in laterals), 0.40)
        shoots = [wood.axis(path) for axis in laterals for path in wood.children(axis.path)]
        shoot_pitch = [
            np.rad2deg(np.arcsin(axis.sample(0.65)[1] @ axis.frame[2])) for axis in shoots
        ]
        self.assertLess(np.percentile(shoot_pitch, 90), -10)

    def test_young_hemlock_laterals_alternate_and_vary_in_length(self):
        plant = heterophylla.plan(0)
        restored = NeedledPlant.from_recipe(json.loads(json.dumps(plant.recipe())))
        self.assertEqual(plant.identity, restored.identity)
        wood = restored.wood
        for limb_path in wood.children(()):
            limb = wood.axis(limb_path)
            laterals = [wood.axis(path) for path in wood.children(limb_path)]
            across = np.array([axis.frame[:, 1] @ limb.frame[:, 0] for axis in laterals])
            np.testing.assert_array_less(0, across * (-1) ** np.arange(len(laterals)))
            self.assertLess(laterals[6].length, 0.8 * laterals[7].length)
            self.assertLess(laterals[-1].length, 0.6 * laterals[5].length)
            for lateral in laterals:
                shoots = [wood.axis(path) for path in wood.children(lateral.path)]
                self.assertGreater(shoots[2].length, 1.2 * shoots[0].length)

    def test_hemlock_uses_individual_needles_at_resolvable_distances(self):
        plant = heterophylla.plan(0)
        for distance, step in ((2, 1), (8, 4), (20, 16), (65, 32)):
            self.assertEqual(heterophylla.foliage_step(plant, 1, distance, 1.7, 707), step)
        mature = heterophylla.plan(1)
        self.assertGreater(heterophylla.foliage_step(mature, 1, 2, 1.7, 707), 1)

        vertices, faces = heterophylla.foliage_mesh(plant, 1)
        ribbons = vertices.reshape(-1, 4, 3)
        length = np.linalg.norm(ribbons[:, 2] - ribbons[:, 0], axis=1)
        width = np.linalg.norm(ribbons[:, 1] - ribbons[:, 3], axis=1)
        self.assertTrue(np.all((0.009 <= length) & (length < 0.021)))
        self.assertTrue(np.all((0.00095 <= width) & (width <= 0.00165)))
        self.assertLessEqual(len(faces), 160_000)

    def test_hemlock_sprays_keep_projected_cover_at_local_detail_changes(self):
        for form in (0, 1):
            plant = heterophylla.plan(form)
            fine, medium, coarse = [heterophylla.foliage_mesh(plant, step) for step in (1, 4, 16)]
            for heading, pitch in ((0, 0), (45, 15), (0, 90)):
                for nearer, farther, scale in ((fine, medium, 192), (medium, coarse, 70)):
                    with self.subTest(form=form, heading=heading, pitch=pitch, pixels_per_m=scale):
                        near = projected_pixels(nearer, heading, pitch, samples_per_m=scale)
                        far = projected_pixels(farther, heading, pitch, samples_per_m=scale)
                        self.assertGreater(far, 0.77 * near)
                        self.assertLess(far, 1.12 * near)

    def test_mature_regional_conifers_preserve_open_crown_projection(self):
        for species, recipe in CONIFER_RECIPES.items():
            plant = recipe.plan(1)
            foliage = recipe.CROWN if species in SCANFI_RECIPES else f"{species} foliage"
            local = geometry(
                plant, DISTANT_LEAF_STEP, has_stem=False, species=species
            )[foliage]
            regional, _ = crown_template(species, 1)
            self.assertLessEqual(len(regional[1]), 120)
            for heading in (0, 45, 90, 135):
                for pitch in (0, 15, 90):
                    with self.subTest(species=species, heading=heading, pitch=pitch):
                        cover = projected_pixels(regional, heading, pitch)
                        reference = projected_pixels(local, heading, pitch)
                        self.assertGreater(cover, 0.70 * reference)
                        self.assertLess(cover, 1.36 * reference)

    def test_jeffrey_pines_keep_projected_cover_at_local_detail_changes(self):
        width_index = np.argmin(abs(WIDTH_STEPS - 1))
        steps = (2, 4, 16, 32)
        for form in range(jeffreyi.FORM_COUNT):
            foliage = [
                _width_variant(jeffreyi.TAXON_ID, form, step, width_index)[jeffreyi.LEAVES]
                for step in steps
            ]
            for heading, pitch in ((0, 0), (45, 15), (0, 90)):
                counts = [projected_pixels(mesh, heading, pitch, samples_per_m=45) for mesh in foliage]
                for near, far in pairwise(counts):
                    with self.subTest(form=form, heading=heading, pitch=pitch, near=near):
                        self.assertGreater(far, 0.83 * near)
                        self.assertLess(far, 1.19 * near)

    def test_jeffrey_pines_keep_projected_cover_at_the_regional_detail_change(self):
        width_index = np.argmin(abs(WIDTH_STEPS - 1))
        for form in range(jeffreyi.FORM_COUNT):
            adjacent, compact = (
                _width_variant(jeffreyi.TAXON_ID, form, step, width_index)[jeffreyi.LEAVES]
                for step in (128, 512)
            )
            for heading in (0, 45, 90, 135):
                for pitch in (0, 15, 45, 90):
                    with self.subTest(form=form, heading=heading, pitch=pitch):
                        cover = projected_pixels(compact, heading, pitch)
                        reference = projected_pixels(adjacent, heading, pitch)
                        self.assertGreater(cover, 0.8 * reference)
                        self.assertLess(cover, 1.25 * reference)

    def test_japanese_hemlock_ribbons_keep_the_physical_leaf_dimensions(self):
        for form in (0, 1):
            plant = sieboldii.plan(form)
            vertices, _ = sieboldii.foliage_mesh(plant, 1)
            ribbons = vertices.reshape(-1, 4, 3)
            # Use the in-plane length, independent of the downward tip bend.
            length = np.linalg.norm(ribbons[:, 2] - ribbons[:, 0], axis=1) / np.sqrt(1.01)
            width = np.linalg.norm(ribbons[:, 1] - ribbons[:, 3], axis=1)
            self.assertGreater(len(ribbons), 0)
            self.assertTrue(np.all((0.007 <= length) & (length < 0.015)))
            self.assertTrue(np.all((0.0017 <= width) & (width <= 0.00245)))

    def test_fuji_sprays_keep_projected_cover_at_local_detail_changes(self):
        for recipe in (obtusa, sieboldii):
            for form in (0, 1):
                plant = recipe.plan(form)
                fine, coarse = (recipe.foliage_mesh(plant, step) for step in (4, 16))
                for heading, pitch in ((0, 0), (45, 15), (90, 0), (0, 90)):
                    with self.subTest(species=recipe.SPECIES, form=form, pitch=pitch, heading=heading):
                        near = projected_pixels(fine, heading, pitch, samples_per_m=70)
                        far = projected_pixels(coarse, heading, pitch, samples_per_m=70)
                        self.assertGreater(far, 0.73 * near)
                        self.assertLess(far, 1.13 * near)

    def test_young_douglas_fir_has_a_short_lower_whorl(self):
        wood = menziesii.plan(0).wood
        limbs = wood.children(())
        lengths = np.array([wood.axis(path).length for path in limbs])
        whorl_size = wood.levels[1].whorl_size
        longest = lengths.argmax()
        self.assertGreater(wood.axis(limbs[longest]).origin[2], wood.axis(limbs[0]).origin[2])
        self.assertLess(lengths[:whorl_size].max(), 0.55 * lengths.max())
        self.assertLess(lengths[-whorl_size:].max(), 0.55 * lengths.max())

    def test_douglas_fir_lower_limbs_bow_and_upper_limbs_ascend(self):
        for form in (0, 1):
            with self.subTest(form=form):
                wood = menziesii.plan(form).wood
                size = wood.levels[1].whorl_size
                limbs = wood.children(())
                pitches = []
                for path in limbs:
                    axis = wood.axis(path)
                    _, tangents, _, _ = axis.sample([0, 0.15, 1 / 3, 1])
                    pitches.append(np.rad2deg(np.arcsin(tangents @ axis.frame[2])))
                pitches = np.asarray(pitches)
                lower, upper = pitches[: 2 * size], pitches[-2 * size :]
                self.assertGreater(np.ptp(lower[:, 0]), 15)
                # Keep the thick inner wood sloping even on the flattest low limb.
                self.assertLess(lower[:, 1].max(), -10)
                self.assertTrue(np.all(lower[:, 2] < lower[:, 0] - 8))
                self.assertTrue(np.all(lower[:, -1] > lower[:, 2] + 20))
                self.assertGreater(np.ptp(lower[:, -1]), 20)
                self.assertGreater(np.median(upper[:, -1]), 0)

    def test_western_redcedar_lower_limbs_droop_then_turn_up(self):
        for form in (0, 1):
            with self.subTest(form=form):
                wood = plicata.plan(form).wood
                pitches = []
                for path in wood.children(())[:8]:
                    axis = wood.axis(path)
                    _, tangents, _, _ = axis.sample([0, 0.4, 1])
                    pitches.append(np.rad2deg(np.arcsin(tangents @ axis.frame[2])))
                collar, inner, tip = np.asarray(pitches).T
                self.assertTrue(np.all(inner < collar - 4))
                self.assertTrue(np.all(tip > inner + 15))
                self.assertGreater(np.median(tip), 0)
                if form == 1:
                    self.assertLess(np.median(inner), -30)

    def test_western_redcedar_varies_limb_reach_within_a_crown(self):
        for form in (0, 1):
            wood = plicata.plan(form).wood
            limbs = wood.children(())
            lower, middle, upper = np.array_split(
                [wood.axis(path).length for path in limbs], 3
            )
            self.assertGreater(np.std(lower) / np.mean(lower), 0.18)
            self.assertLess(np.median(lower), np.median(middle))
            self.assertLess(np.median(upper), np.median(middle))

    def test_western_redcedar_grows_laterals_along_the_inner_limb(self):
        wood = plicata.plan(1).wood
        for limb in wood.children(()):
            twigs = [wood.axis(path) for path in wood.children(limb)]
            self.assertLess(twigs[0].parent_parameter, 0.16)
            self.assertGreater(twigs[len(twigs) // 2].length, twigs[0].length)
            self.assertGreater(twigs[len(twigs) // 2].length, twigs[-1].length)

    def test_grouped_scaffolds_match_individual_bowed_limbs_in_path_order(self):
        wood = replace(menziesii.plan(0).wood)
        expected = replace(menziesii.plan(0).wood)
        sizes = set()
        parts = scaffold_parts(wood, 4, menziesii.SPECIES)
        for path, (vertices, faces) in zip(expected.children(()), parts, strict=True):
            axis = expected.axis(path)
            radii = expected.radii(path)
            count = curved_branch_segments(axis.length, axis.bend, radii[1], 9, 4, tip_bend=axis.tip_bend)
            sizes.add(count)
            single = scaffold_mesh(axis.length, axis.bend, *radii, count, 10, tip_bend=axis.tip_bend)
            points = single["vertices"] @ axis.frame.T + axis.origin
            np.testing.assert_array_equal(vertices, lean_tree(expected, points, oak=False))
            np.testing.assert_array_equal(faces, single["faces"])
        self.assertGreater(len(sizes), 1)

    def test_coastal_limb_forks_survive_middle_distance(self):
        for recipe in (menziesii, plicata):
            with self.subTest(species=recipe.SPECIES):
                plant = recipe.plan(0)
                species = recipe.SPECIES
                bark = f"{species} bark"
                stem_faces = [
                    sum(len(faces) for _, faces in scaffold_parts(plant.wood, step, species))
                    for step in (COARSE_LEAF_STEP, DISTANT_LEAF_STEP)
                ]
                counts = [
                    len(geometry(plant, step, has_stem=False, species=species)[bark][1])
                    for step in (COARSE_LEAF_STEP, DISTANT_LEAF_STEP)
                ]
                self.assertGreater(counts[0], stem_faces[0])
                self.assertEqual(counts[1], stem_faces[1])

    def test_regional_conifer_limb_mesh_follows_the_axis_at_twig_attachments(self):
        for recipe in CONIFER_RECIPES.values():
            for form in (0, 1):
                wood = recipe.plan(form).wood
                for step, sides, tolerance in ((4, 10, 0.0012), (16, 5, 0.0032)):
                    with self.subTest(species=recipe.SPECIES, form=form, step=step):
                        parts = scaffold_parts(wood, step, recipe.SPECIES)
                        for path, (vertices, _) in zip(wood.children(()), parts, strict=True):
                            axis = wood.axis(path)
                            stations = [
                                wood.axis(twig).parent_parameter for twig in wood.children(path)
                            ]
                            rings = vertices[:-2].reshape(-1, sides, 3).mean(axis=1)
                            parameters = np.linspace(0, 1, len(rings))
                            chord = np.stack([
                                np.interp(stations, parameters, channel) for channel in rings.T
                            ], axis=1)
                            centre = axis.sample(stations)[0] @ axis.frame.T + axis.origin
                            centre = lean_tree(wood, centre, oak=False)
                            gap = np.linalg.norm(chord - centre, axis=1).max()
                            self.assertLess(gap, max(tolerance, 0.6 * wood.radii(path)[1]))

    def test_douglas_fir_bowed_wood_and_side_shoots_share_the_replayed_axis(self):
        plant = menziesii.plan(0)
        replay = NeedledPlant.from_recipe(json.loads(json.dumps(plant.recipe())))
        self.assertEqual(plant.identity, replay.identity)
        wood = replay.wood
        limb = wood.axis((0,))
        centres, tangent, _, _ = limb.sample(np.linspace(0, 1, 1001))
        length = np.linalg.norm(np.diff(centres, axis=0), axis=1).sum()
        self.assertAlmostEqual(length, limb.length, places=6)
        for segments, sides in ((9, 10), (3, 5)):
            mesh = scaffold_mesh(
                limb.length, limb.bend, *wood.radii(limb.path), segments, sides,
                tip_bend=limb.tip_bend,
            )
            np.testing.assert_allclose(mesh["vertices"][-2:], centres[[0, -1]], atol=1e-12)
            np.testing.assert_allclose(mesh["normals"][-1], tangent[-1], atol=1e-12)
        for path in wood.children(limb.path):
            twig = wood.axis(path)
            point = limb.sample(twig.parent_parameter)[0]
            np.testing.assert_allclose(twig.origin, limb.origin + limb.frame @ point)

    def test_douglas_fir_keeps_individual_needles_in_the_middle_distance(self):
        plant = menziesii.plan(0)
        for distance, step in ((4, 1), (10, 4), (24, 16), (90, 32)):
            self.assertEqual(menziesii.foliage_step(plant, 1, distance, 1.7, 707), step)
        mature = menziesii.plan(1)
        self.assertEqual(menziesii.foliage_step(mature, 1, 4, 1.7, 707), 16)

        fine, medium = [menziesii.needle_ribbons(plant, stride=stride) for stride in (1, 2)]
        for mesh, max_width in ((fine, 0.0015), (medium, 0.006)):
            ribbons = mesh[0].reshape(-1, 4, 3)
            lengths = np.linalg.norm(ribbons[:, 2] - ribbons[:, 0], axis=1)
            widths = np.linalg.norm(ribbons[:, 1] - ribbons[:, 3], axis=1)
            self.assertTrue(np.all((0.015 <= lengths) & (lengths <= 0.030)))
            self.assertTrue(np.all((0.0 < widths) & (widths <= max_width)))
        self.assertEqual(2 * len(medium[1]), len(fine[1]))

        fine_vertices, fine_faces = menziesii.foliage_mesh(plant, 1)
        middle_vertices, middle_faces = menziesii.foliage_mesh(plant, 4)
        np.testing.assert_array_equal(
            fine_vertices[len(fine[0]) :], middle_vertices[len(medium[0]) :]
        )
        np.testing.assert_array_equal(
            fine_faces[len(fine[1]) :] - len(fine[0]),
            middle_faces[len(medium[1]) :] - len(medium[0]),
        )

    def test_douglas_fir_keeps_projected_cover_at_local_detail_changes(self):
        for form in (0, 1):
            plant = menziesii.plan(form)
            fine, medium, coarse = [menziesii.foliage_mesh(plant, step) for step in (1, 4, 16)]
            for nearer, farther, density in ((fine, medium, 111), (medium, coarse, 43)):
                for heading, pitch in ((0, 0), (45, 15), (0, 90)):
                    with self.subTest(form=form, heading=heading, pitch=pitch, density=density):
                        ratio = projected_pixels(farther, heading, pitch, density) / projected_pixels(
                            nearer, heading, pitch, density
                        )
                        self.assertGreater(ratio, 0.95)
                        self.assertLess(ratio, 1.12)

    def test_redcedar_regional_crown_keeps_age_form_and_low_foliage(self):
        proportions = []
        for form in (0, 1):
            plant = redcedar_plan(form)
            local_mesh = geometry(
                plant, DISTANT_LEAF_STEP, has_stem=True, species=REDCEDAR
            )[f"{REDCEDAR} foliage"]
            local = np.asarray(local_mesh[0])
            [(name, meshes, _)] = crown_batches(
                [((REDCEDAR, form), np.array([[0, 0, 0, 0, 1]]))]
            )
            crown, faces = meshes[f"{REDCEDAR} crown"]
            self.assertIn(REDCEDAR, name)
            np.testing.assert_allclose(
                (crown[:, 2].min(), crown[:, 2].max()),
                (local[:, 2].min(), local[:, 2].max()),
                atol=1e-8,
            )
            self.assertLess(crown[:, 2].min(), 0.18 * crown[:, 2].max())
            self.assertLessEqual(len(faces), 24)
            for heading in (0, 45, 90, 135):
                for pitch in (0, 15, 90):
                    coverage = projected_pixels((crown, faces), heading, pitch)
                    reference = projected_pixels(local_mesh, heading, pitch)
                    self.assertGreater(coverage, 0.82 * reference)
                    self.assertLess(coverage, 1.18 * reference)
            proportions.append(np.ptp(local[:, 0]) / np.ptp(local[:, 2]))
        self.assertLess(*proportions)

    def test_regional_broadleaves_keep_projected_cover_at_a_shallow_angle(self):
        for species in ("oak", "beech"):
            for form in (0, 1):
                with self.subTest(species=species, form=form):
                    local = geometry(
                        stand_plan(species, form),
                        DISTANT_LEAF_STEP,
                        has_stem=False,
                        species=species,
                    )["foliage"]
                    coarse = broadleaf_crown(species, form)
                    for elevation in (0, 15):
                        headings = (0, 45, 90, 135)
                        cover = sum(
                            projected_pixels(coarse, h, elevation) for h in headings
                        )
                        reference = sum(
                            projected_pixels(local, h, elevation) for h in headings
                        )
                        self.assertGreater(cover, 0.86 * reference)
                    self.assertLess(
                        projected_pixels(coarse, 0, 90),
                        1.18 * projected_pixels(local, 0, 90),
                    )

    def test_mature_scots_pine_keeps_open_cover_at_the_regional_distance(self):
        species = sylvestris.SPECIES
        local = geometry(
            sylvestris.pine_plan(1), DISTANT_LEAF_STEP, has_stem=False, species=species,
        )[f"{species} foliage"]
        anchor = np.array([[0, 0, 0, 0, 1]])
        [(_, meshes, _), (_, distant, _)] = crown_batches([
            ((species, 1), anchor), ((species, 1, "compact"), anchor),
        ])
        crown = meshes[sylvestris.CROWN]
        compact = distant[sylvestris.CROWN]
        envelope = hull_mesh(compact[0])
        self.assertLessEqual(len(crown[1]), 64)
        self.assertLessEqual(len(compact[1]), 32)
        for heading in (0, 45, 90, 135):
            for pitch in (0, 15, 90):
                with self.subTest(heading=heading, pitch=pitch):
                    regional_area = projected_pixels(crown, heading, pitch)
                    ratio = regional_area / projected_pixels(
                        local, heading, pitch,
                    )
                    self.assertGreater(ratio, 0.73)
                    self.assertLess(ratio, 1.35)
                    compact_area = projected_pixels(compact, heading, pitch)
                    self.assertGreater(compact_area, 0.78 * regional_area)
                    self.assertLess(compact_area, 1.26 * regional_area)
                    self.assertLess(compact_area, 0.85 * projected_pixels(envelope, heading, pitch))

    def test_scots_pine_silhouette_survives_local_detail_changes(self):
        for form in range(len(sylvestris.HEIGHTS_M)):
            plant = sylvestris.pine_plan(form)
            meshes = [sylvestris.foliage_mesh(plant, step) for step in (1, 4, 16, 32)]
            for heading, pitch in ((0, 0), (45, 15), (0, 90)):
                with self.subTest(form=form, heading=heading, pitch=pitch):
                    areas = np.array([
                        projected_pixels(mesh, heading, pitch, samples_per_m=192)
                        for mesh in meshes
                    ])
                    change = areas[1:] / areas[:-1]
                    self.assertTrue(np.all((change > 0.80) & (change < 1.22)), change)

    def test_scots_pine_detail_uses_crown_distance_in_three_dimensions(self):
        self.assertEqual(sylvestris.foliage_step(1, 1, 4, 12, 700), 1)
        self.assertEqual(sylvestris.foliage_step(1, 1, 4, 0, 700), 4)
        self.assertEqual(sylvestris.foliage_step(1, 1, 4, 41, 700), 16)
        self.assertEqual(sylvestris.foliage_step(1, 1, 80, 12, 700), 32)

    def test_norway_spruce_keeps_projected_cover_between_local_levels(self):
        for form in range(len(abies.HEIGHTS_M)):
            plant = abies.spruce_plan(form)
            meshes = [abies.foliage_mesh(plant, step) for step in (1, 4, 16, 32)]
            for heading, pitch in ((0, 0), (45, 15), (0, 90)):
                with self.subTest(form=form, heading=heading, pitch=pitch):
                    areas = np.array([
                        projected_pixels(mesh, heading, pitch, samples_per_m=192)
                        for mesh in meshes
                    ])
                    change = areas[1:] / areas[:-1]
                    self.assertTrue(np.all((change > 0.82) & (change < 1.15)), change)

    def test_scots_pine_bark_transition_is_relative_to_each_bole(self):
        for form, length in enumerate(sylvestris.HEIGHTS_M):
            with self.subTest(form=form):
                local = geometry(
                    sylvestris.pine_plan(form), DISTANT_LEAF_STEP, has_stem=True,
                    species=sylvestris.SPECIES,
                )
                [(_, regional, _)] = crown_batches([
                    ((sylvestris.SPECIES, form), np.array([[0, 0, 0, 0, 1]])),
                ])
                for meshes in (local, regional):
                    vertices, _ = meshes[sylvestris.BARK]
                    weights = meshes.surface_blends[sylvestris.BARK]
                    self.assertEqual(len(weights), len(vertices))
                    self.assertEqual(weights.min(), 0)
                    self.assertEqual(weights.max(), 1)
                    moved = np.asarray(vertices) * 1.7 + [23, -11, 610]
                    np.testing.assert_allclose(sylvestris.bark_transition(
                        moved, length, base_z=610, scale=1.7,
                    ), weights, atol=1e-6)

    def test_coihue_regional_crowns_keep_projected_evergreen_cover(self):
        for form in range(len(nitida.HEIGHTS_M)):
            with self.subTest(form=form):
                local = geometry(
                    nitida.plan(form),
                    DISTANT_LEAF_STEP,
                    has_stem=False,
                    species=nitida.SPECIES,
                )[nitida.FOLIAGE]
                coarse = broadleaf_crown(nitida.SPECIES, form)
                for elevation in (0, 15, 90):
                    headings = (0, 45, 90, 135)
                    cover = sum(
                        projected_pixels(coarse, h, elevation) for h in headings
                    )
                    reference = sum(
                        projected_pixels(local, h, elevation) for h in headings
                    )
                    self.assertGreater(cover, 0.9 * reference)
                    self.assertLess(cover, 1.1 * reference)
                np.testing.assert_allclose(
                    np.ptp(coarse[0], axis=0),
                    np.ptp(local[0], axis=0),
                    rtol=0.06,
                )

    def test_coihue_requires_typed_stand_and_native_occurrence(self):
        def observed_cells(lat, lon):
            return np.arange(len(lon)), None

        def observation_mask(indices, units):
            self.assertEqual(
                units,
                (
                    "CONAF-R14:0402011205",
                    "CONAF-R14:0402021205",
                    "CONAF-R14:0402031205",
                ),
            )
            return np.isin(indices, (0, 2, 3))

        def native_mask(lat, lon, taxon):
            self.assertEqual(taxon, nitida.TAXON_ID)
            return lon != 2

        cover = SimpleNamespace(
            coordinates=lambda positions: positions.T,
            atlas=SimpleNamespace(
                observed_cells=observed_cells,
                observation_mask=observation_mask,
                native_mask=native_mask,
            ),
        )
        xy = np.column_stack((np.arange(4), np.zeros(4)))
        np.testing.assert_array_equal(
            nitida.stand_evidence(cover, xy, np.array([0.01, 0.01, 0.01, 0.049])),
            (True, False, False, False),
        )

    def test_dense_canopy_preserves_regional_anchors_and_clips_recruitment_to_woodland(self):
        domain = shapely.box(0, 0, 80, 60).difference(shapely.box(0, 8, 80, 12))
        footprint = shapely.box(0, 0, 40, 60)
        dense = DenseCanopy(footprint, additional_candidates_m2=0.073, spacing_m=2.13)
        source = SimpleNamespace(lat=35.48, lon=138.65, metres=np.array([90_600, 111_000]))
        regular = np.array([[10, 20], [60, 20], [62.3, 20]])
        extra = np.array([[12.3, 20], [18, 20]])
        marks = np.tile([0.33, 0.13, 0.61], (len(regular), 1))
        with patch(
            "outshine.vegetation.woodland_sites.tile_sites",
            side_effect=([(regular, marks.copy())], [(extra, marks[:2].copy())], []),
        ) as sample:
            stand = mature_stand(source, domain, 85, 12, [], dense_canopy=dense)
            positions, local_marks, canopy = woodland_sites(
                source, domain, np.zeros(2), 85, 12, mature=stand, dense_canopy=dense,
            )
        requested = sample.call_args_list[1].kwargs
        self.assertTrue(requested["footprint"].equals(domain.intersection(footprint)))
        self.assertEqual(requested["density"], dense.additional_candidates_m2)
        np.testing.assert_array_equal(positions, stand[0])
        np.testing.assert_array_equal(local_marks, stand[1])
        self.assertTrue(canopy.all())
        self.assertEqual(len(positions), 4)
        np.testing.assert_array_equal(positions[positions[:, 0] < 40], np.vstack((regular[:1], extra)))

    @patch("outshine.vegetation.montane_trees.climate_normals")
    def test_woodland_distances_share_mature_placements_and_respect_buildings(self, normals):
        # A warm stand and a cool stand occupy the two support windows.
        def sample(latitude, longitude, *, elevation_m):
            return SimpleNamespace(
                annual_balance=1.0,
                warmest_temperature=np.where(elevation_m > 305, 10.0, 22.0),
            )

        normals.return_value.sample.side_effect = sample
        features = (
            ("landcover", shapely.box(0, 0, 44, 20), {"class": "wood"}),
            ("building", shapely.box(15, 7, 17, 9), {}),
        )
        source = SimpleNamespace(
            lat=48,
            lon=16,
            datum=300,
            metres=np.array([74_000, 111_000]),
            features=features,
            metric_features=lambda *_: features,
        )
        sites = np.array([[8, 7], [16, 8], [25, 8], [32, 7], [12, 12]])
        marks = np.tile((0.4, 0.17, 0.5), (len(sites), 1))
        marks[-1, 0] = 0.62
        xy = np.array(
            [[0, 0], [18, 0], [18, 20], [0, 20], [28, 0], [42, 0], [42, 20], [28, 20]]
        )
        z = 0.2 * xy[:, 0] - 0.12 * xy[:, 1] + 2
        forest = [
            (np.c_[xy, z], np.array([[0, 1, 2, 3]])),
            (np.c_[xy, z].tolist(), [[4, 5, 6], [4, 6, 7]]),
        ]

        domain = habitat(source)
        with patch(
            "outshine.vegetation.woodland_sites.tile_sites",
            side_effect=([(sites, marks)], []),
        ):
            stand = mature_stand(source, domain, 100, 12, [])
            near, near_marks, near_canopy = woodland_sites(
                source, domain, np.zeros(2), 18, 12, mature=stand
            )
        receipt = {"tile": (14, 8900, 5700)}
        products = [
            *rooted_crowns(source, receipt, {}, forest, 700, 12, stand, (0, 0, 18, 20)),
            *rooted_crowns(
                source, receipt, {}, forest, 700, 12, stand, (18, 0, 44, 20)
            ),
        ]

        np.testing.assert_array_equal(near, sites[[0, 4]])
        self.assertTrue(near_canopy.all())
        self.assertEqual(
            [kind for kind, _ in products], [("oak", 1), ("beech", 0), ("spruce", 1)]
        )
        np.testing.assert_allclose(
            np.vstack([p for _, p in products[:2]])[:, 3:],
            near_marks[:, 1:] * (2 * np.pi, 1),
        )
        for expected_root, (_, placement) in zip(
            sites[[0, 4, 3]], products, strict=True
        ):
            x, y = expected_root
            np.testing.assert_allclose(
                placement[0, :3], (x, y, 0.2 * x - 0.12 * y + 1.9)
            )
        for _, meshes, _ in crown_batches(products):
            conifer = abies.CROWN in meshes
            vertices, _ = meshes[abies.BARK if conifer else "shrub wood"]
            self.assertAlmostEqual(vertices[:, 2].min(), 0, delta=0.04 if conifer else 0)
            self.assertGreater(vertices[:, 2].max(), 6.9)
            canopy, faces = meshes[abies.CROWN if conifer else "foliage"]
            self.assertGreater(canopy[:, 2].max(), vertices[:, 2].max())
            self.assertLessEqual(canopy[:, 2].max(), CROWN_HEIGHT_M)
            self.assertLessEqual(len(faces), 144 if conifer else 160)
        mixed = list(
            rooted_crowns(
                source,
                receipt,
                {},
                forest,
                700,
                12,
                stand,
                (0, 0, 18, 20),
                redcedar=lambda xy, rank: xy[:, 0] < 10,
            )
        )
        self.assertEqual([kind for kind, _ in mixed], [("beech", 0), (REDCEDAR, 1)])
        np.testing.assert_array_equal(mixed[-1][1], products[0][1])
        tropical = list(
            rooted_crowns(
                source,
                receipt,
                {},
                forest,
                700,
                12,
                stand,
                (0, 0, 18, 20),
                borneo=lambda xy: xy[:, 0] < 10,
            )
        )
        self.assertEqual(
            [kind for kind, _ in tropical], [("borneo broadleaf", 2), ("beech", 0)]
        )
        np.testing.assert_allclose(tropical[0][1], products[0][1])
        _, meshes, _ = next(crown_batches(tropical))
        trunk = meshes["borneo broadleaf bark"][0]
        crown = meshes["foliage"][0]
        self.assertGreater(trunk[:, 2].max(), 21)
        self.assertLess(crown[:, 2].min(), trunk[:, 2].max())
        self.assertGreater(crown[:, 2].max(), trunk[:, 2].max())
        guinean = list(
            rooted_crowns(
                source,
                receipt,
                {},
                forest,
                700,
                12,
                stand,
                (0, 0, 18, 20),
                guinean=lambda xy: xy[:, 0] < 10,
            )
        )
        self.assertEqual(
            [kind for kind, _ in guinean], [(GUINEAN_TREE, 2), ("beech", 0)]
        )
        np.testing.assert_array_equal(guinean[0][1], products[0][1])
        _, meshes, _ = next(crown_batches(guinean))
        self.assertGreater(meshes[GUINEAN_BARK][0][:, 2].max(), 20)
        self.assertGreater(np.ptp(meshes["foliage"][0][:, 1]), 8.0)
        chilean = list(
            rooted_crowns(
                source,
                receipt,
                {},
                forest,
                700,
                12,
                stand,
                (0, 0, 18, 20),
                coihue=lambda xy, rank: xy[:, 0] < 10,
            )
        )
        selected = [
            (kind, placement)
            for kind, placement in chilean
            if kind[0] == nitida.SPECIES
        ]
        [(kind, placement)] = selected
        form = int(nitida.cohort(near_marks[0, 0], near_canopy[0]))
        self.assertEqual(kind, (nitida.SPECIES, form))
        np.testing.assert_allclose(placement[:, :4], products[0][1][:, :4])
        self.assertAlmostEqual(placement[0, 4], nitida.site_scale(near_marks[0, 2]))
        _, meshes, _ = next(crown_batches(selected))
        self.assertEqual(set(meshes), {nitida.BARK, nitida.FOLIAGE})
