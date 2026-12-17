import unittest
from datetime import UTC, datetime
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.polygons import mesh_footprint
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.terrain.native_tracks import native_tracks
from outshine.vegetation import borneo_understory, cerrado, paramo
from outshine.vegetation.atlantic_bog import (
    ATLANTIC_BLANKET_BOG,
    MOUNTAIN_BLANKET_BOG,
    AtlanticBlanketBog,
)
from outshine.vegetation.eurasian_steppe import (
    KAZAKH_STEPPE,
    SELENGE_ORKHON_FOREST_STEPPE,
    STEPPE_ECOREGIONS,
    sward_fraction,
    track_turf_blend,
)
from outshine.vegetation.open_cover import (
    CERRADO_GRASS,
    FOREST_STEPPE_GRASS,
    PATAGONIAN,
    RegionalOpenCover,
    apply_track_regrowth,
    cerrado_turf,
    steppe_turf,
)
from outshine.vegetation.plant_sites import scatter_mesh
from outshine.vegetation.plants.blechnum import loxense
from outshine.vegetation.plants.cinnagrostis import intermedia
from shapely.geometry import LineString, box


def slope(lower, upper):
    xy = np.asarray(((lower, -8), (upper, -8), (upper, 8), (lower, 8)))
    return np.column_stack((xy, xy @ [0.12, 0.04])), np.array(((0, 1, 2), (0, 2, 3)))


class RegionalOpenCoverTest(unittest.TestCase):
    def test_fitted_water_controls_growth_at_exposed_and_flooded_stations(self):
        source = SimpleNamespace(
            lon=0., lat=0., metres=np.full(2, 100_000.),
            features=[("water", box(0., 0., 5., 4.), {"class": "ocean"})],
        )
        atlas = SimpleNamespace(
            land_cells=lambda lat, _: (np.full(len(lat), 30), np.ones(len(lat))),
        )
        fitted = SimpleNamespace(footprint=box(2., 0., 8., 4.))
        cover = RegionalOpenCover(
            atlas, source, datetime(2026, 5, 14, tzinfo=UTC), water_plan=(fitted,),
        )
        land, _ = cover.land_cells(np.array([[1., 2.], [3., 2.], [6., 2.], [9., 2.]]))
        np.testing.assert_array_equal(land, [30, 0, 0, 30])

    def test_paramo_fern_uses_native_woodland_and_fitted_soil(self):
        source = SimpleNamespace(
            lon=0.0,
            lat=0.0,
            metres=np.full(2, 100_000.0),
            datum=3900.0,
            covered_height=lambda xy: np.zeros(len(xy)),
            features=[],
        )
        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (
                np.where(lon < -5e-5, 30, 10),
                np.full(len(lat), 593),
            ),
            native_mask=lambda lat, lon, taxon: (
                (lon < 6e-5) & (taxon == loxense.TAXON_ID)
            ),
        )
        exclusion = box(3.5, -1, 4.5, 1)
        cover = RegionalOpenCover(
            atlas, source, datetime(2026, 8, 12, tzinfo=UTC), exclusion=exclusion
        )
        points = np.column_stack(([-7, -4, 0, 2.5, 4, 7], np.zeros(6)))
        marks = np.zeros((len(points), 3))
        surfaces = {"forest floor": slope(-8, 8), "unpaved path": slope(-1, 1)}
        with patch.object(paramo, "tile_sites", return_value=[(points, marks)]):
            ((_, _, meshes, placement),) = paramo.woodland_ferns(
                cover, surfaces, np.zeros(2), 2083
            )
        self.assertEqual(set(meshes), {loxense.STOCK, loxense.RACHIS, loxense.STERILE})
        np.testing.assert_allclose(placement[:, 0], [-4, 2.5])
        np.testing.assert_allclose(
            placement[:, 2], placement[:, 0] * 0.12 - paramo.WOODLAND_FERN.burial_m
        )
        for mesh in meshes.values():
            vertices, _ = scatter_mesh(
                tuple(map(np.asarray, mesh)), placement[:, :3], placement[:, 3], placement[:, 4]
            )
            self.assertTrue((abs(vertices[:, 0]) > 1).all())
            self.assertTrue((vertices[:, 0] < 3.5).all())
        detailed, _ = loxense.crown(3, True)
        coarse, _ = loxense.crown(3, False)
        np.testing.assert_allclose(
            detailed[loxense.STOCK][0], coarse[loxense.STOCK][0]
        )
        self.assertGreater(
            len(detailed[loxense.STERILE][1]), len(coarse[loxense.STERILE][1])
        )
        self.assertIn(loxense.FERTILE, detailed)
        source.features = [("landcover", box(-12, -12, 12, 12), {"class": "wood"})]
        mapped_cover = RegionalOpenCover(
            atlas, source, datetime(2026, 8, 12, tzinfo=UTC)
        )
        interior_site = [(np.array([[4.8, 2.0]]), np.array([[0.0, 0.0, 0.2]]))]
        with (
            patch.object(paramo, "tile_sites", return_value=interior_site),
            patch.object(paramo, "patch_density", return_value=np.array([0.5])),
        ):
            for upper in (8.0, 5.6):
                floor = {"forest floor": slope(-8, upper)}
                self.assertFalse(
                    tuple(paramo.woodland_ferns(mapped_cover, floor, np.zeros(2), 2083))
                )

    def test_paramo_tussocks_follow_native_grass_and_leave_the_path_clear(self):
        source = SimpleNamespace(
            lon=0.0,
            lat=0.0,
            metres=np.full(2, 100_000.0),
            datum=3900.0,
            covered_height=lambda xy: np.where(xy[:, 0] < -6, 700.0, 0.0),
            features=[
                ("landcover", box(3, -1, 4, 1), {"class": "rock"}),
                ("water", box(4, -1, 5, 1), {}),
            ],
        )
        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (
                np.full(len(lat), 30),
                np.where(lon > 6e-5, 587, 593),
            ),
            native_mask=lambda lat, lon, taxon: (
                (lon < 5e-5) & (taxon == intermedia.TAXON_ID)
            ),
        )
        cover = RegionalOpenCover(atlas, source, datetime(2026, 8, 12, tzinfo=UTC))
        points = np.column_stack(([-7, -4, 0, 2.5, 3.5, 4.5, 5.5, 7], np.zeros(8)))
        marks = np.zeros((len(points), 3))
        np.testing.assert_array_equal(
            paramo.suitability(cover, points), [0, 1, 1, 1, 0, 0, 0, 0]
        )
        with patch.object(paramo, "tile_sites", return_value=iter([(points, marks)])):
            ((_, meshes, placements),) = paramo.tuft_instances(
                cover,
                {"ground": slope(-8, 8), "unpaved path": slope(-1, 1)},
                np.array([0.0, 0.0, 1.7]),
                2083,
            )
        self.assertEqual(set(meshes), {intermedia.GREEN_BLADES, intermedia.DRY_BLADES})
        np.testing.assert_allclose(placements[:, :3], [[-4, 0, -0.48], [2.5, 0, 0.30]])
        for mesh in meshes.values():
            vertices, _ = scatter_mesh(
                mesh, placements[:, :3], placements[:, 3], placements[:, 4]
            )
            self.assertTrue((abs(vertices[:, 0]) > 1.0).all())

    def test_paramo_soil_relief_preserves_the_fitted_path_contact(self):
        vertices, faces = slope(-4, 4)
        cover = SimpleNamespace(source=None, exclusion=shapely.Polygon())
        surfaces = {"ground": (vertices, faces), "unpaved path": slope(-1, 1)}
        with (
            patch.object(paramo, "organic_soil", side_effect=lambda _, xy: np.ones(len(xy))),
            patch.object(
                paramo, "soil_structure", side_effect=lambda _, xy, __: (1, 1),
            ),
        ):
            surface = paramo.ground_relief(cover, surfaces, np.zeros(2), 2083)
        points = np.array([[0.5, 0], [1.0, 0], [2.5, 0]])
        heights = indexed_surface_elevations(surface)(points)
        np.testing.assert_allclose(heights[:2], [0.06, 0.12], atol=1e-7)
        self.assertAlmostEqual(heights[2], 0.326)

    def test_cerrado_wetland_keeps_open_grass_and_respects_exclusions(self):
        source = SimpleNamespace(
            lon=0,
            lat=0,
            metres=np.array([100_000, 100_000]),
            features=[
                ("landcover", box(-1, -1, 9, 1), {"class": "wetland"}),
                ("landcover", box(3.5, -1, 4.5, 1), {"class": "rock"}),
                ("building", box(4.5, -1, 5.5, 1), {}),
                ("water", box(5.5, -1, 6.5, 1), {}),
            ],
        )
        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (
                np.array([30, 20, 90, 10, 30, 30, 30, 30, 80]),
                np.array([cerrado.CERRADO] * 7 + [0, cerrado.CERRADO]),
            )
        )
        cover = RegionalOpenCover(atlas, source, datetime(2026, 12, 27, tzinfo=UTC))
        sites = np.column_stack((np.arange(9), np.zeros(9)))
        np.testing.assert_array_equal(
            cover.classify(sites), [CERRADO_GRASS] * 3 + [0] * 6
        )

    def test_cerrado_sward_roots_between_tyres_and_respects_other_reservations(self):
        source = SimpleNamespace(
            lon=0.0,
            lat=0.0,
            metres=np.full(2, 111000.0),
            features=[("water", box(-7.5, -0.5, -6.5, 0.5), {})],
        )
        atlas = SimpleNamespace(
            contains_ecoregions=lambda bounds, regions: cerrado.CERRADO in regions,
            land_cells=lambda lat, lon: (
                np.where(lon < 2 / 111000, 90, 10),
                np.full(len(lat), cerrado.CERRADO),
            ),
        )
        cover = RegionalOpenCover(atlas, source, datetime(2026, 12, 27, tzinfo=UTC))
        tracks = native_tracks(
            [
                (
                    LineString([(0, -8), (0, 8)]),
                    {"class": "service", "surface": "unpaved"},
                )
            ],
            box(-1.7, -8, 1.7, 8),
        )

        surfaces = {
            "ground": slope(-8, 8),
            "unpaved road": slope(-1.7, 1.7),
            "unpaved path": slope(-6, -5),
        }
        points = np.column_stack(([-4, 0, 0.79, 1.55, 6, -5.5, -7], np.zeros(7)))
        marks = np.column_stack((np.zeros(7), np.full(7, 0.85), np.zeros(7)))
        with (
            patch(
                "outshine.vegetation.open_cover.tile_sites",
                return_value=[(points, marks)],
            ),
            patch("outshine.vegetation.open_cover.track_pressure", return_value=0),
            patch(
                "outshine.vegetation.open_cover.scatter_mesh", wraps=scatter_mesh
            ) as scatter,
        ):
            ((name, vertices, _),) = cerrado_turf(
                cover, surfaces, np.array([0, 0, 1.7]), 2083, tracks=tracks
            )
        self.assertEqual(name, cerrado.GREEN_BLADES)
        np.testing.assert_allclose(
            scatter.call_args.args[1],
            [[-4, 0, -0.486], [0, 0, -0.006], [1.55, 0, 0.18]],
        )
        forbidden = tracks.footprint.difference(tracks.plantable_ground())
        self.assertFalse(shapely.intersects_xy(forbidden, *vertices[:, :2].T).any())

    def test_blanket_peat_uses_open_habitat_and_respects_solved_water(self):
        source = SimpleNamespace(
            lon=-9.93,
            lat=53.55,
            metres=np.array([66_000, 111_000]),
            features=[
                ("landcover", box(-1, -1, 11, 1), {"class": "wetland"}),
                ("landcover", box(3.5, -1, 4.5, 1), {"class": "wood"}),
                ("building", box(5.5, -1, 6.5, 1), {}),
            ],
        )
        atlas = SimpleNamespace(
            geology_indices={ATLANTIC_BLANKET_BOG: 1, MOUNTAIN_BLANKET_BOG: 2},
            geology_cells=lambda lat, lon: np.where(
                lon < source.lon + 7 / 66_000, 1, 0
            ),
            geology_mask=lambda cells, units: cells > 0,
            land_cells=lambda lat, lon: (np.full(len(lat), 30), np.zeros(len(lat))),
        )
        cover = RegionalOpenCover(atlas, source, datetime(2026, 6, 2, tzinfo=UTC))
        pond = SimpleNamespace(footprint=box(1.5, -1, 2.1, 1))
        bog = AtlanticBlanketBog.from_scene(cover, (pond,))
        sites = np.column_stack((np.array([0, 2, 4, 6, 8]), np.zeros(5)))
        np.testing.assert_array_equal(
            bog.contains(sites), [True, False, False, False, False]
        )
        with patch(
            "outshine.vegetation.atlantic_bog.patch_density",
            return_value=np.full(2, 0.80),
        ):
            damp, grass, _ = bog.fields(np.array([[1.45, 0], [-6, 0]]), 2083)
        self.assertGreater(damp[0], damp[1])
        self.assertLess(grass[0], grass[1])

    def test_borneo_herbs_require_lowland_forest_and_clear_the_path(self):
        source = SimpleNamespace(
            lon=0, lat=0, metres=np.array([111319.49, 111132.0]), features=[]
        )
        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (
                np.where(lon > 4 / source.metres[0], 30, 10),
                np.where(lon < 0, 220, 219),
            )
        )
        cover = RegionalOpenCover(atlas, source, datetime(2014, 3, 21, tzinfo=UTC))
        path = box(-0.9, -8, 0.9, 8)
        forest = box(-8, -8, 8, 8).difference(path)
        xy = np.array([[-3, 0], [0, 0], [0.93, 0], [2, 0], [5, 0]])
        marks = np.zeros((len(xy), 3))
        with (
            patch.object(borneo_understory, "tile_sites", return_value=iter(((xy, marks),))),
            patch.object(borneo_understory, "patch_density", return_value=np.full(2, 0.75)),
        ):
            (name, vertices, faces), = borneo_understory.understory_batches(
                cover, slope(-8, 8), forest, np.array([0, 0, 1.7]), 2083
            )
        self.assertEqual(name, "borneo aroid")
        self.assertEqual(len(faces), len(borneo_understory.aroid()[1]))
        self.assertTrue(shapely.contains_xy(forest, *vertices[:, :2].T).all())

    def test_kazakh_grass_feathers_inside_the_mapped_cover_edge(self):
        source = SimpleNamespace(
            lon=0, lat=0, metres=np.array([120000, 120000]), features=[]
        )
        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (
                np.where(lon < 10 / source.metres[0], 30, 50),
                np.full(len(lat), KAZAKH_STEPPE),
            )
        )
        cover = RegionalOpenCover(atlas, source, datetime(2025, 6, 1, tzinfo=UTC))
        xy = np.array([[3.0, 5.0], [7.0, 5.0], [9.9, 5.0], [10.1, 5.0]])
        density = cover.steppe_density(xy, *cover.land_cells(xy), 2083)
        self.assertGreater(density[0], 0.5)
        self.assertGreater(density[1], density[2])
        self.assertLess(density[2], 0.001)
        self.assertEqual(density[3], 0)

    def test_footprint_clearance_ignores_roundoff_gaps_between_ground_triangles(self):
        left, left_faces = slope(-8, 0)
        right, right_faces = slope(2e-8, 8)
        ground = mesh_footprint(
            (np.vstack((left, right)), np.vstack((left_faces, right_faces + 4)))
        )
        point = shapely.Point(0, 0)
        self.assertTrue(ground.contains(point))
        self.assertEqual(ground.boundary.distance(point), 8)

    def test_steppe_regrows_between_and_along_wheel_tracks_on_the_solved_road(self):
        for region in STEPPE_ECOREGIONS:
            with self.subTest(ecoregion=region):
                self.assert_steppe_regrowth(region)

    def test_steppe_turf_patches_control_both_visible_cover_and_regrowth(self):
        points = np.column_stack((np.arange(6), np.zeros(6)))
        wear = np.array([-0.5, -0.5, -1.0, 0.65, 0.0])
        tracks = SimpleNamespace(
            footprint=box(-1, -1, 4.5, 1),
            vegetation_blend=lambda points, pressure: wear,
        )
        density = np.ones(len(points))
        with (
            patch(
                "outshine.vegetation.eurasian_steppe.patch_density",
                return_value=np.array([1.0, 0.0, 1.0]),
            ),
            patch(
                "outshine.vegetation.open_cover.track_pressure",
                return_value=np.full(len(wear), 0.5),
            ),
        ):
            cover = track_turf_blend(None, points[:5], 2083, wear)
            apply_track_regrowth(tracks, None, points, density, density > 0, 2083)
        np.testing.assert_array_equal(cover, [-1, 0, -1, 0.65, 0])
        np.testing.assert_array_equal(density, [0.75, 0, 0.75, 0, 0, 1])

    def assert_steppe_regrowth(self, region):
        source = SimpleNamespace(
            lon=105.899,
            lat=47.738,
            metres=np.array([74700, 111132]),
            features=[],
        )
        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (
                np.full(len(lat), 30),
                np.full(len(lat), region),
            )
        )
        cover = RegionalOpenCover(atlas, source, datetime(2026, 9, 6, tzinfo=UTC))
        tracks = native_tracks(
            [
                (
                    LineString([(0, -8), (0, 8)]),
                    {"class": "service", "surface": "unpaved"},
                )
            ],
            box(-1.7, -8, 1.7, 8),
        )

        surfaces = {"ground": slope(-8, 8), "unpaved road": slope(-1.7, 1.7)}
        points = np.array([
            [0, 0], [-0.79, 0], [0.79, 0], [-4, 0], [0, 7.8], [0, 3], [1.55, 0],
        ])
        groups = cover.groups(
            points, np.array([30, 40, 50, 80, 90, 60, 30]), np.full(len(points), region)
        )
        sparse_eligible = region != SELENGE_ORKHON_FOREST_STEPPE
        np.testing.assert_array_equal(
            groups > 0, [True, False, False, False, False, sparse_eligible, True]
        )
        marks = np.zeros((len(points), 3))
        for plant, base in ((cover.batches, 0), (partial(steppe_turf, cover), -0.006)):
            with (
                patch(
                    "outshine.vegetation.open_cover.tile_sites",
                    return_value=iter([(points, marks)]),
                ),
                patch(
                    "outshine.vegetation.open_cover.track_pressure",
                    side_effect=lambda source, xy, seed: np.where(xy[:, 1] == 3, 1, 0),
                ),
                patch(
                    "outshine.vegetation.open_cover.scatter_mesh", wraps=scatter_mesh
                ) as scatter,
            ):
                batches = list(
                    plant(surfaces, np.array([0, 0, 1.7]), 2083, tracks=tracks)
                )
            self.assertEqual([name for name, *_ in batches], ["steppe straw blades"])
            np.testing.assert_allclose(
                scatter.call_args.args[1],
                [[0, 0, base], [-4, 0, base - 0.48], [1.55, 0, base + 1.55 * 0.12]],
            )
            median_scale, verge_scale, shoulder_scale = scatter.call_args.args[3]
            self.assertLess(median_scale, verge_scale)
            self.assertLess(shoulder_scale, verge_scale)
            leaves = shapely.points(batches[0][1][:, :2])
            self.assertFalse(shapely.intersects(tracks.tyres.buffer(0.38), leaves).any())
        transect = [[0, 0], [0.47, 0], [0.79, 0], [1.7, 0]]
        faded = tracks.vegetation_blend(transect, np.zeros(4))
        np.testing.assert_array_equal(faded, [-1, -1, -1, -1])
        light = tracks.vegetation_blend(transect, np.full(4, 0.44))
        heavy = tracks.vegetation_blend(transect, np.ones(4))
        self.assertEqual(light[0], -1)
        self.assertEqual(heavy[0], 0)
        self.assertLess(light[1], -0.9)
        self.assertGreater(heavy[1], 0.4)
        self.assertAlmostEqual(light[2], 0)
        self.assertEqual(heavy[2], 1)
        self.assertEqual(light[3], -1)
        self.assertEqual(heavy[3], -1)
        moderate = tracks.vegetation_blend(
            [[0, 0], [0.79, 0], [1.38, 0]], np.full(3, 0.67)
        )
        self.assertLess(moderate[0], -0.9)
        self.assertGreater(moderate[1], 0.9)
        self.assertLess(moderate[2], -0.9)

    def test_steppe_requires_mapped_potential_community_and_open_observed_cover(self):
        source = SimpleNamespace(
            lon=-72.8,
            lat=-50.98,
            metres=np.array([70000, 111000]),
            features=[("water", box(1, -1, 3, 1), {})],
        )
        atlas = SimpleNamespace(
            community_indices={"CHL-2017:P70": 1},
            land_cells=lambda lat, lon: (
                np.array([60, 60, 60, 10]),
                np.full(len(lat), 561),
            ),
            community_mask=lambda lat, lon, codes: lon > -72.8001,
        )
        cover = RegionalOpenCover(atlas, source, datetime(2026, 12, 29, tzinfo=UTC))
        xy = np.array([[-14.0, 0.0], [2.0, 0.0], [4.0, 0.0], [6.0, 0.0]])
        np.testing.assert_array_equal(cover.classify(xy), [0, 0, PATAGONIAN, 0])

    def test_forest_steppe_grass_follows_observed_open_cover(self):
        source = SimpleNamespace(
            lon=102.714697, lat=48.73495, metres=np.array([73500, 111132]), features=[]
        )
        xy = np.zeros((5, 2))
        land = np.array([30, 20, 10, 60, 50])
        ecoregion = np.full(len(xy), SELENGE_ORKHON_FOREST_STEPPE)
        cover = RegionalOpenCover(None, source, datetime(2015, 7, 29, tzinfo=UTC))
        groups = cover.groups(xy, land, ecoregion)
        np.testing.assert_array_equal(
            groups, [FOREST_STEPPE_GRASS, FOREST_STEPPE_GRASS, 0, 0, 0]
        )
        density = cover.steppe_density(xy, land, ecoregion, 2083)
        self.assertGreater(density[0], density[1])
        np.testing.assert_array_equal(density[2:], 0)
        sward = sward_fraction(density, land, ecoregion)
        self.assertGreater(sward[0], 0.72)
        np.testing.assert_array_equal(sward[1:], density[1:])
        np.testing.assert_array_equal(
            sward_fraction(density, land, np.full(5, KAZAKH_STEPPE)), density
        )

    def test_tufts_root_on_the_grade_and_respect_reserved_and_mapped_areas(self):
        source = SimpleNamespace(
            lon=35.0,
            lat=-2.0,
            metres=np.array([111000, 111000]),
            features=[("building", box(5, -2, 7, 2), {})],
        )
        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (np.full(len(lat), 30), np.full(len(lat), 57))
        )
        cover = RegionalOpenCover(atlas, source, datetime(2026, 8, 12, tzinfo=UTC))
        ground = slope(-8, 0.7)
        grass = slope(0.7, 8)
        road = slope(-1, 1)
        points = np.array([[-4, 0], [0, 0], [4, 0], [6, 0]], dtype=float)
        marks = np.zeros((len(points), 3))
        with (
            patch(
                "outshine.vegetation.open_cover.tile_sites",
                return_value=iter([(points, marks)]),
            ),
            patch(
                "outshine.vegetation.open_cover.scatter_mesh", wraps=scatter_mesh
            ) as scatter,
        ):
            batches = list(
                cover.batches(
                    {"ground": ground, "grass": grass, "road": road},
                    np.array([0, 0, 1.7]),
                    2083,
                )
            )
        self.assertEqual([name for name, *_ in batches], ["savanna straw blades"])
        np.testing.assert_allclose(
            scatter.call_args.args[1], [[-4, 0, -0.48], [4, 0, 0.48]]
        )
        footprint = box(-8, -8, -1, 8).union(box(1, -8, 8, 8))
        self.assertTrue(
            shapely.covers(footprint, shapely.points(batches[0][1][:, :2])).all()
        )
