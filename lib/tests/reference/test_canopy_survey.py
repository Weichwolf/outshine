import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from affine import Affine
from outshine.sources.lidar_canopy import first_return_canopy
from outshine.sources.raster_elevation import RasterSamples
from outshine.vegetation.canopy_survey import CanopySurvey, surveyed_regrowth
from outshine.vegetation.plants.pinus import jeffreyi
from outshine.vegetation.plants.pseudotsuga import menziesii
from outshine.vegetation.plants.sideroxylon import spinosum
from outshine.vegetation.sparse_canopy import (
    STEPS,
    WIDTH_STEPS,
    SparseSites,
    procedural_sparse_sites,
    regional_sparse_crowns,
    sparse_profiles,
    sparse_tree_variant,
    sparse_trees,
    sparse_woodland_optics,
    survey_replaces_tree,
)
from pyproj import Transformer
from rasterio.crs import CRS
from shapely.geometry import LineString, MultiPoint, box


class CanopySurveyTest(unittest.TestCase):
    def setUp(self):
        self.grid = Affine(1, 0, 1746000, 0, -1, 5427500)
        self.crs = CRS.from_epsg(2193)
        rows, columns = np.indices((64, 64))
        self.ground = (90 + 0.15 * rows + 0.08 * columns).astype("f4")
        self.surface = self.ground.copy()
        self.surface[10:54, 10:54] += 5.0
        self.surface[31:35, 28:32] += 8.5
        self.surface[22:25, 22:25] = np.nan
        self.recipe = {"url": "https://example.org/canopy.tiff", "sha256": "1" * 64}
        self.pins = {self.recipe["url"]: self.recipe["sha256"]}

    def test_lidar_first_returns_need_repeat_support_above_the_solved_grade(self):
        rows, columns = np.indices((48, 48))
        ground = np.where(columns < 37, 90.0, 90.0 + 1.5 * (columns - 36))
        ground[45:, :2] = np.nan
        control = np.column_stack((
            rows.ravel() + 0.5, columns.ravel() + 0.5,
            ground.ravel() + 0.09, np.full(ground.size, 2), np.ones(ground.size),
        ))
        patch = (rows >= 8) & (rows < 34) & (columns >= 9)
        canopy = control[patch.ravel()].copy()
        canopy[:, 2:] += np.array([3.0, -1.0, 0])
        high_noise = np.array([[4.5, 4.5, 99.0, 7, 1], [6.5, 8.5, 93.5, 1, 1]])
        second_returns = canopy.copy()
        second_returns[:, 2] += 3.0
        second_returns[:, 4] = 2
        points = np.vstack((control, np.repeat(canopy, 3, axis=0), second_returns, high_noise))
        heights = first_return_canopy(ground, self.grid, points, (1.2, 10.8))
        self.assertEqual(heights[18, 20], 3.0)
        self.assertEqual(heights[4, 4], 0.0)
        self.assertEqual(heights[6, 8], 0.0)
        self.assertEqual(heights[18, 45], 0.0)
        self.assertTrue(np.isnan(heights[47, 0]))
        points[:, 2] += 0.40
        with self.assertRaisesRegex(ValueError, "pinned ground"):
            first_return_canopy(ground, self.grid, points, (1.2, 10.8))

    def test_samples_canopy_above_ground_and_preserves_invalid_and_tall_cells(self):
        with patch(
            "outshine.sources.raster_elevation.pinned_raster_window",
            side_effect=[
                (self.ground, self.grid, self.crs),
                (self.surface, self.grid, self.crs),
            ],
        ):
            ground = RasterSamples({}, None)
            survey = CanopySurvey(ground, self.recipe, None, pins=self.pins)

        cols = np.array([34.5, 30.5, 23.5, 2.5, -5.5])
        rows = np.array([30.5, 33.5, 23.5, 3.5, 23.5])
        project = Transformer.from_crs(self.crs, 4326, always_xy=True)
        lon, lat = project.transform(*(self.grid * (cols, rows)))
        source = SimpleNamespace(lon=lon[0], lat=lat[0], metres=np.full(2, 100_000))
        xy = (np.c_[lon, lat] - [source.lon, source.lat]) * source.metres
        support, height = survey.sample(source, xy)
        self.assertGreater(support[0], 0.75)
        np.testing.assert_allclose(height[:2], 5.0, atol=1e-5)
        np.testing.assert_array_equal(support[[1, 2, 4]], 0)
        self.assertLess(support[3], 0.01)

    def test_source_requires_its_pin_and_an_aligned_grid(self):
        with patch(
            "outshine.sources.raster_elevation.pinned_raster_window",
            side_effect=[
                (self.ground, self.grid, self.crs),
                (self.surface, self.grid * Affine.translation(1, 0), self.crs),
            ],
        ):
            ground = RasterSamples({}, None)
            with self.assertRaisesRegex(ValueError, "capture source pins"):
                CanopySurvey(ground, self.recipe, None, pins={})
            with self.assertRaisesRegex(ValueError, "same grid"):
                CanopySurvey(ground, self.recipe, None, pins=self.pins)

    def test_observed_openings_override_inferred_trees_inside_the_survey_domain(self):
        surface = self.ground.copy()
        surface[8:26, 20:36] += 3
        surface[30:50, 10:26] += 15
        surface[30:50, 30:45] = np.nan
        recipe = self.recipe | {"height_band_m": (0.7, 7.5), "smoothing_m": 2.2}
        with patch(
            "outshine.sources.raster_elevation.pinned_raster_window",
            side_effect=[(values, self.grid, self.crs) for values in (self.ground, surface, surface)],
        ):
            ground = RasterSamples({}, None)
            default = CanopySurvey(ground, recipe, None, pins=self.pins)
            surveyed = CanopySurvey(
                ground, recipe | {"preserve_openings": True}, None, pins=self.pins,
            )
        # Bare earth, shrubs, mature crown, missing, raster edge, outside the habitat.
        cols = np.array([12.5, 28.5, 17.5, 37.5, 0.5, 55.5])
        rows = np.array([16.5, 16.5, 39.5, 39.5, 25.5, 20.5])
        projection = Transformer.from_crs(self.crs, 4326, always_xy=True)
        lon, lat = projection.transform(*(self.grid * (cols, rows)))
        source = SimpleNamespace(lon=lon[0], lat=lat[0], metres=np.full(2, 100_000))
        xy = (np.c_[lon, lat] - [source.lon, source.lat]) * source.metres
        domain = box(xy[:-1, 0].min() - 3, -55, xy[-1, 0] - 3, 55)
        np.testing.assert_array_equal(
            survey_replaces_tree(default, source, domain, xy),
            [False, True, False, False, False, False],
        )
        np.testing.assert_array_equal(
            survey_replaces_tree(surveyed, source, domain, xy),
            [True, True, False, False, False, False],
        )

    def test_direct_canopy_height_uses_its_own_grid_and_window(self):
        height_map = np.full((64, 64), 4.0, dtype="f4")
        height_map[30:33, 30:33] = 0
        height_map[37:40, 29:32] = np.nan
        recipe = self.recipe | {"minimum_return_m": 1.1}
        with patch(
            "outshine.sources.raster_elevation.pinned_raster_window",
            return_value=(height_map, self.grid, self.crs),
        ):
            survey = CanopySurvey(None, recipe, None, pins=self.pins)

        columns, rows = np.array(([22.5, 31.5, 30.5, 74.5], [22.5, 31.5, 38.5, 22.5]))
        project = Transformer.from_crs(self.crs, 4326, always_xy=True)
        lon, lat = project.transform(*(self.grid * (columns, rows)))
        source = SimpleNamespace(lon=lon[0], lat=lat[0], metres=np.full(2, 100_000))
        xy = (np.c_[lon, lat] - [source.lon, source.lat]) * source.metres
        confidence, estimated = survey.sample(source, xy)
        self.assertGreater(confidence[0], 0.9)
        self.assertAlmostEqual(estimated[0], 4.0)
        np.testing.assert_array_equal(confidence[1:], 0)
        self.assertTrue(survey.planting_domain(source, None).contains(box(-1, -1, 1, 1)))

    def test_sparse_canopy_keeps_open_ground_and_splits_joined_crowns(self):
        rows, columns = np.indices((64, 64))
        height_map = np.zeros((64, 64), dtype="f4")
        height_map[(rows - 24) ** 2 + (columns - 16) ** 2 <= 36] = 5
        height_map[(rows - 24) ** 2 + (columns - 28) ** 2 <= 36] = 7
        height_map[(rows - 46) ** 2 + (columns - 45) ** 2 <= 16] = 4
        height_map[8:12, :3] = 8
        height_map[4, 9] = 6
        height_map[34:39, 34:40] = 2
        recipe = self.recipe | {
            "minimum_return_m": 2,
            "height_band_m": [2.5, 10],
            "sparse_tree_taxon": spinosum.TAXON_ID,
        }
        with patch(
            "outshine.sources.raster_elevation.pinned_raster_window",
            return_value=(height_map, self.grid, self.crs),
        ):
            survey = CanopySurvey(None, recipe, None, pins=self.pins)
        np.testing.assert_allclose(survey.crowns[:, :3], [(24, 16, 5), (24, 28, 7), (46, 45, 4)])
        np.testing.assert_allclose(survey.crowns[:, 3], 2 * np.sqrt(np.array([113, 112, 49]) / np.pi))

    def test_sparse_woodland_is_seeded_in_world_space_and_respects_use_clearance(self):
        class Ground:
            def sample_with_zoom(self, lat, lon, *, allow_missing):
                return np.full(lat.shape, 200.0), None

        def normals(lat, lon, month):
            return SimpleNamespace(annual_balance=np.full(lat.shape, 0.2),
                                   warmest_temperature=np.full(lat.shape, 26.0))

        metres = np.array([94_775.0, 111_132.0])
        origin = np.array([-9.5, 31.0])
        domain = box(-20, -95, 20, 95)
        shift = np.array([57., -26.])
        clips = []
        for centre in (np.zeros(2), shift):
            lon, lat = origin + centre / metres
            source = SimpleNamespace(lon=lon, lat=lat, metres=metres)
            with patch("outshine.vegetation.sparse_canopy.SITE_REACH_M", 490.0):
                [sites] = procedural_sparse_sites(
                    source, Ground(), SimpleNamespace(sample=normals), 87, sparse_profiles(source),
                    shapely.transform(domain, lambda xy, offset=centre: xy - offset),
                )
            self.assertEqual(sites.taxon, spinosum.TAXON_ID)
            xy = sites.xy + centre
            inside = (np.abs(xy) < 260).all(axis=1)
            self.assertGreater(inside.sum(), 100)
            self.assertFalse(shapely.dwithin(domain, shapely.points(xy[inside]), sites.marks[inside, 3] / 2 + 0.7).any())
            clips.append(np.column_stack((xy[inside], sites.marks[inside])))
        np.testing.assert_allclose(*clips, atol=1e-8, rtol=0)

    def test_regional_sparse_crowns_follow_fitted_soil(self):
        xy = np.array([(260, 65), (273, 76), (286, 87), (315, 95), (342, 97)])
        corners = np.array([(250, 30), (330, 30), (330, 110), (250, 110)])
        ground = np.c_[corners, 1 + 0.1 * corners[:, 0]]
        products = [
            ("regional soil", ground, np.array([[0, 1, 2, 3]])),
            ("regional water", ground + (75, 0, 0), np.array([[0, 1, 2, 3]])),
        ]
        crowns = np.c_[np.arange(len(xy)), np.zeros(len(xy)), np.full(len(xy), 5), np.full(len(xy), 9)]
        groups = list(regional_sparse_crowns(
            spinosum.TAXON_ID, xy, crowns, products, 900, (0, 0, 0),
        ))
        poses = np.concatenate([placements for _, placements in groups])
        poses = poses[np.argsort(poses[:, 0])]
        np.testing.assert_array_equal(poses[:, :2], xy[:4])
        np.testing.assert_allclose(poses[:, 2], 1 + 0.1 * poses[:, 0] - 0.026)
        for (taxon, group), _ in groups:
            self.assertEqual(set(sparse_tree_variant(taxon, group)), {spinosum.BARK, spinosum.LEAVES})

    def test_sparse_canopy_hands_over_to_cover_at_the_site_query_edge(self):
        def heights(lat, lon, *, allow_missing):
            return np.full(lat.shape, 200.0), None

        def normals(lat, lon, month):
            return SimpleNamespace(
                annual_balance=np.full(lat.shape, 0.2), warmest_temperature=np.full(lat.shape, 26.0),
            )

        source = SimpleNamespace(lon=-9.5, lat=31.0, datum=200, metres=np.array([94_775., 111_132.]))
        xy = np.column_stack(([400., 2050., 2400., 2650.], np.zeros(4)))
        with patch("outshine.vegetation.sparse_canopy.earth_pattern", return_value=0.63):
            optics = sparse_woodland_optics(
                source, SimpleNamespace(sample_with_zoom=heights), SimpleNamespace(sample=normals),
                87, sparse_profiles(source), np.array([0., 0., 400.]), 9000, 250, xy,
            )
        near, transition, edge, far = optics[:, 4]
        self.assertEqual(near, 0)
        self.assertGreater(transition, 0)
        self.assertLess(transition, edge)
        self.assertAlmostEqual(edge, far)
        self.assertTrue((optics[:, :4] <= optics[:, 4:]).all())

    def test_sparse_pine_preserves_planned_height_and_both_surface_types(self):
        xy = np.array([[300.0, 60.0]])
        ground = np.array([[270, 30, 2], [330, 30, 2], [330, 100, 2], [270, 100, 2]])
        products = [("regional soil", ground, np.array([[0, 1, 2, 3]]))]
        for focal in (780, 260):
            with self.subTest(focal=focal):
                [((taxon, group), poses)] = regional_sparse_crowns(
                    jeffreyi.TAXON_ID, xy, np.array([[112.0, 77.0, 18.0, 10.0]]),
                    products, focal, (0, 0, 0),
                )
                meshes = sparse_tree_variant(taxon, group)
                self.assertEqual(set(meshes), {jeffreyi.BARK, jeffreyi.LEAVES})
                height = max(points[:, 2].max() for points, _ in meshes.values())
                self.assertAlmostEqual(poses[0, 4] * height, 18.0)
                self.assertAlmostEqual(poses[0, 2], 2 - 0.026)
                leaves, faces = meshes[jeffreyi.LEAVES]
                foliage = MultiPoint(leaves[:, :2]).convex_hull
                diameter = 2 * poses[0, 4] * np.sqrt(foliage.area / np.pi)
                self.assertLess(abs(diameter - 10), 1.2)
                if focal == 260:
                    self.assertLessEqual(len(faces), 120)
                    bark = meshes[jeffreyi.BARK][0]
                    lower_bole = bark[bark[:, 2] < 0.2 * height, :2]
                    self.assertLess(np.linalg.norm(lower_bole, axis=1).max(), 0.1 * height)

    def test_sparse_pine_uses_the_same_crown_detail_along_a_local_and_regional_view_path(self):
        xy = np.array([[230., 60.]])
        marks = np.array([[112., 77., 18., 10.]])
        ground = np.array([[200, 30, 0], [250, 30, 0], [250, 100, 0], [200, 100, 0]])
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        eye = np.array([130., 60., 3.])
        path = np.array([eye, [199., 60., 10.]])
        sites = SparseSites(jeffreyi.TAXON_ID, xy, marks)

        def batches(view, focal, stations=None):
            [(_, local_group, _, near)] = sparse_trees(
                sites, {"ground": (ground, faces)}, view, 250, None, None,
                focal=focal, view_path=stations,
            )
            [((_, regional_group), far)] = regional_sparse_crowns(
                sites.taxon, xy, marks, [("regional soil", ground, faces)], focal, view,
                view_path=stations,
            )
            self.assertEqual(local_group, regional_group)
            np.testing.assert_allclose(near, far)
            return STEPS[(local_group // len(WIDTH_STEPS)) % len(STEPS)], near

        ordinary, anchors = batches(eye, 707)
        telephoto, zoomed = batches(eye, 1800)
        aerial, lifted = batches(np.array([130., 60., 400.]), 707)
        start, start_anchors = batches(eye, 707, stations=path)
        end, end_anchors = batches(path[-1], 707, stations=path)
        self.assertLess(telephoto, ordinary)
        self.assertGreater(aerial, ordinary)
        self.assertLess(start, ordinary)
        self.assertEqual(start, end)
        for same in (zoomed, lifted, start_anchors, end_anchors):
            np.testing.assert_allclose(anchors, same)
        self.assertEqual(jeffreyi.plan(0).patterns[2].group_size, 3)

    def test_lidar_refinement_adds_coverage_only_within_its_feathered_footprint(self):
        to_geographic = Transformer.from_crs(self.crs, 4326, always_xy=True)
        west, south = to_geographic.transform(*(self.grid * (12, 52)))
        east, north = to_geographic.transform(*(self.grid * (52, 12)))
        recipe = self.recipe | {
            "url": "https://example.org/point-cloud",
            "habitat_lon_lat": list(box(west, south, east, north).exterior.coords),
        }
        with patch(
            "outshine.sources.raster_elevation.pinned_raster_window",
            side_effect=[
                (np.full((64, 64), 4.0, dtype="f4"), self.grid, self.crs),
                (np.zeros((64, 64), dtype="f4"), self.grid, self.crs),
            ],
        ):
            detail = CanopySurvey(None, recipe, None, pins=None)
            survey = CanopySurvey(None, self.recipe, None, pins=self.pins, refinement=detail)
        lon, lat = to_geographic.transform(*(self.grid * (
            np.array([8, 13, 32]), np.array([32, 32, 32]),
        )))
        source = SimpleNamespace(lon=lon[-1], lat=lat[-1], metres=np.full(2, 100_000))
        xy = (np.c_[lon, lat] - [source.lon, source.lat]) * source.metres
        confidence, height = survey.sample(source, xy)
        self.assertEqual(confidence[0], 0)
        self.assertGreater(confidence[1], 0.1)
        self.assertLess(confidence[1], 0.45)
        self.assertGreater(confidence[2], 0.9)
        np.testing.assert_allclose(height[1:], 4)
        self.assertEqual(len(survey.receipts), 2)

    def test_low_scrub_survey_respects_bare_returns_within_a_covered_patch(self):
        surface = self.ground + 1.45
        surface[29:32, 29:32] = self.ground[29:32, 29:32]
        to_geographic = Transformer.from_crs(self.crs, 4326, always_xy=True)
        west, south = to_geographic.transform(*(self.grid * (8, 56)))
        east, north = to_geographic.transform(*(self.grid * (56, 8)))
        recipe = self.recipe | {
            "height_band_m": [0.9, 13],
            "minimum_return_m": 0.65,
            "habitat_lon_lat": list(box(west, south, east, north).exterior.coords),
            "growth_form": "scrub",
            "conifer_regrowth": {
                "taxon_id": menziesii.TAXON_ID,
                "transition_m": [2.6, 4.7],
            },
        }
        with patch(
            "outshine.sources.raster_elevation.pinned_raster_window",
            side_effect=[(grid, self.grid, self.crs) for grid in (self.ground, surface)],
        ):
            survey = CanopySurvey(RasterSamples({}, None), recipe, None, pins=self.pins)

        columns, rows = np.array(([25.5, 30.5], [30.5, 30.5]))
        lon, lat = to_geographic.transform(*(self.grid * (columns, rows)))
        source = SimpleNamespace(lon=lon[0], lat=lat[0], metres=np.full(2, 100_000))
        xy = (np.c_[lon, lat] - [source.lon, source.lat]) * source.metres
        support, height = survey.sample(source, xy)
        self.assertGreater(support[0], 0.75)
        self.assertEqual(support[1], 0)
        self.assertAlmostEqual(height[0], 1.45, places=4)
        self.assertTrue(survey.planting_domain(source, None).contains(box(-1, -1, 1, 1)))
        self.assertTrue(survey.scrub)
        self.assertEqual(survey.conifer, (menziesii.TAXON_ID, 2.6, 4.7))

    def test_regrowth_uses_solved_ground_and_leaves_the_route_clear(self):
        def plane(west, south, east, north):
            xy = np.array([[west, south], [east, south], [east, north], [west, north]])
            return np.column_stack((xy, 2 + 0.2 * xy[:, 0])), [[0, 1, 2], [0, 2, 3]]

        domain = box(-25, -24, 23, 24)
        source = SimpleNamespace(lon=0, lat=0, metres=np.full(2, 100_000))
        surfaces = {
            "forest floor": plane(*domain.bounds),
            "sidewalk": plane(-25, -0.8, 23, 0.8),
        }
        survey = SimpleNamespace(
            corners=np.array([[-25, -24], [23, 24]]) / source.metres,
            sample=lambda source, xy: (np.ones(len(xy)), np.full(len(xy), 4.8)),
            scrub=False,
            direct_height=False,
            conifer=None,
            sparse_tree=None,
        )
        positions = np.array([[0, 0], [4, 10], [4.8, 10]])
        marks = np.array([[0.0, 0.2, 0.1], [0.2, 0.2, 0.1], [0.7, 0.2, 0.1]])
        with patch(
            "outshine.vegetation.canopy_survey.tile_sites",
            return_value=[(positions, marks)],
        ):
            ((_, _, meshes, anchors),) = surveyed_regrowth(
                survey,
                source,
                domain.union(LineString([(0, 28), (4, 28)])),
                None,
                surfaces,
                np.zeros(2),
                2083,
            )
        np.testing.assert_allclose(anchors[:, :3], [[4, 10, 2.774]])
        height = max(vertices[:, 2].max() for vertices, _ in meshes.values())
        self.assertGreater(height * anchors[0, 4], 5.4)
        self.assertLess(height * anchors[0, 4], 6.2)

        # Both cohorts share the same route, spacing and support constraints.
        survey.conifer = (menziesii.TAXON_ID, 2.6, 4.7)
        survey.sample = lambda source, xy: (np.ones(len(xy)), np.array([6.0, 1.8, 6.0, 6.0]))
        positions = np.vstack((positions, [4, 13]))
        marks = np.vstack((marks, [0.8, 0.2, 0.1]))
        with patch("outshine.vegetation.canopy_survey.tile_sites", return_value=[(positions, marks)]):
            shrub, conifer = surveyed_regrowth(
                survey, source, domain, None, surfaces, np.zeros(2), 2083,
            )
        self.assertIn("shrub wood", shrub[2])
        self.assertIn(f"{menziesii.SPECIES} foliage", conifer[2])
        np.testing.assert_allclose(shrub[3][:, :3], [[4, 10, 2.774]])
        np.testing.assert_allclose(conifer[3][:, :3], [[4, 13, 2.774]])

        survey.conifer = None
        survey.scrub = True
        survey.sample = lambda source, xy: (np.ones(len(xy)), np.full(len(xy), 4.8))
        with patch(
            "outshine.vegetation.canopy_survey.tile_sites",
            return_value=[(np.array([[4., 15.]]), marks[:1])],
        ):
            (wide,) = surveyed_regrowth(
                survey, source, domain, None, surfaces, np.zeros(2), 2083, focal_pixels=720,
            )
            (telephoto,) = surveyed_regrowth(
                survey, source, domain, None, surfaces, np.zeros(2), 2083, focal_pixels=3300,
            )
        self.assertEqual(telephoto[1], wide[1] - 1)
        np.testing.assert_array_equal(telephoto[3], wide[3])
