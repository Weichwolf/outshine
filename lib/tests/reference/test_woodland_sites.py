import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.plant_sites import tile_sites
from outshine.vegetation.woodland import habitat
from outshine.vegetation.woodland_prior import (
    atlas_woodland,
    boreal_conifers,
    unmapped_woodland,
)
from outshine.vegetation.woodland_sites import (
    spaced_sites,
    stem_spacing,
    woodland_sites,
)
from shapely.affinity import translate


class WoodlandSitesTest(unittest.TestCase):
    def test_dense_site_query_keeps_mapped_woodland_within_the_tile_budget(self):
        source = SimpleNamespace(
            lon=0.01095,
            lat=-0.01095,
            metres=np.array([111319.49, 111132.0]),
            receipts=({"kind": "vector", "tile": (14, 8192, 8192)},),
        )
        wood = shapely.box(-31, -29, 45, 41)
        options = {"density": 0.20, "cell_size": 16}
        selected = list(
            tile_sites(source, np.zeros(2), 3400, 1729, footprint=wood, **options)
        )
        reference = list(tile_sites(source, np.zeros(2), 85, 1729, **options))
        candidates = np.concatenate([np.column_stack(pair) for pair in reference])
        expected = candidates[shapely.contains_xy(wood, *candidates[:, :2].T)]
        actual = np.concatenate([np.column_stack(pair) for pair in selected])
        self.assertGreater(len(actual), 500)
        np.testing.assert_array_equal(
            actual[np.argsort(actual[:, 0])], expected[np.argsort(expected[:, 0])]
        )

    def test_atlas_woodland_preserves_gaps_across_overlapping_windows(self):
        metres = np.full(2, 120_000.0)

        def land_cells(lat, lon):
            east, north = lon * metres[0], lat * metres[1]
            stand = (abs(east) < 50) & (abs(north) < 50)
            isolated = (abs(east - 75) < 2) & (abs(north - 5) < 2)
            gap = (abs(east - 15) < 2) & (abs(north - 15) < 2)
            return np.where((stand | isolated) & ~gap, 10, 0), None

        tiles = ((-0.02, -0.02, 0, 0.02), (0, -0.02, 0.02, 0.02))

        def evidence_windows(bounds, field):
            self.assertEqual(field, "worldcover")
            return (
                tile
                for tile in tiles
                if shapely.box(*bounds).intersects(shapely.box(*tile))
            )

        atlas = SimpleNamespace(
            land_cells=land_cells, evidence_windows=evidence_windows
        )
        source = SimpleNamespace(lon=0, lat=0, metres=metres)
        first = atlas_woodland(atlas, source, 80)
        self.assertTrue(first.contains(shapely.Point(-15, 5)))
        self.assertFalse(first.covers(shapely.Point(15, 15)))
        self.assertFalse(first.covers(shapely.Point(75, 5)))
        shifted = SimpleNamespace(lon=17.5 / metres[0], lat=0, metres=metres)
        second = translate(atlas_woodland(atlas, shifted, 42), xoff=17.5)
        common = shapely.box(-20, -35, 50, 35)
        self.assertLess(
            first.symmetric_difference(second).intersection(common).area, 1e-8
        )

    def test_atlas_woodland_respects_mapped_cover_water_and_full_road_width(self):
        grass, rock, settlement, water, building = [
            shapely.box(east - 2, 8, east + 2, 12) for east in range(-20, 21, 10)
        ]
        features = [
            ("landcover", shapely.box(-35, -35, -29, -29), {"class": "wood"}),
            ("landcover", grass, {"class": "grass"}),
            ("landcover", rock, {"class": "rock"}),
            ("landuse", settlement, {"class": "residential"}),
            ("building", building, {}),
            (
                "transportation",
                shapely.LineString([(-30, 0), (30, 0)]),
                {"class": "trunk"},
            ),
        ]
        prior = unmapped_woodland(shapely.box(-30, -30, 30, 30), features, (water,))
        source = SimpleNamespace(features=features)
        stems = habitat(source, woodland_prior=prior)
        self.assertTrue(stems.contains(shapely.Point(0, -7)))
        self.assertFalse(stems.covers(shapely.Point(0, -3.9)))
        for reserved in (grass, rock, settlement, water, building):
            self.assertEqual(stems.intersection(reserved).area, 0)

    def test_tree_cells_without_nearby_mapped_woodland_do_not_create_a_stand(self):
        candidates = shapely.box(-30, -30, 30, 30)
        isolated = ("landcover", shapely.box(95, 0, 105, 10), {"class": "wood"})
        self.assertTrue(unmapped_woodland(candidates, (isolated,)).is_empty)

    def test_boreal_canopy_stands_require_native_conifers_and_keep_mapped_gaps(self):
        source = SimpleNamespace(lon=0, lat=0, metres=np.full(2, 120_000.0))

        def land_cells(lat, lon):
            north, east = np.broadcast_arrays(lat * 120_000, lon * 120_000)
            cover = np.where((abs(east) < 70) & (abs(north) < 50), 10, 30)
            return cover, np.where(east < 20, 11, 12)

        def native_mask(lat, lon, taxon):
            return np.broadcast_to(taxon.endswith("380126"), np.broadcast(lat, lon).shape)

        atlas = SimpleNamespace(
            manifest={"ecoregions": {"11": ["Taiga", 6], "12": ["Temperate forest", 5]}},
            land_cells=land_cells,
            evidence_windows=lambda bounds, field: ((-0.02, -0.02, 0.02, 0.02),),
            native_mask=native_mask,
        )
        woodland = atlas_woodland(atlas, source, 70)
        boreal = atlas_woodland(atlas, source, 70, boreal=True)
        clearing = shapely.box(-14, 4, -6, 11)
        water = shapely.box(-45, -12, -35, 12)
        features = (
            ("landcover", clearing, {"class": "grass"}),
            ("water", water, {}),
        )
        inferred = unmapped_woodland(woodland, features, boreal=boreal)
        self.assertTrue(inferred.covers(shapely.Point(-25, 5)))
        self.assertFalse(inferred.covers(shapely.Point(40, 5)))
        self.assertEqual(inferred.intersection(clearing.union(water)).area, 0)
        pine, spruce = boreal_conifers(
            atlas, source, boreal, np.array([[-25, 5], [40, 5]]), np.array([0.9, 0.1]),
        )
        np.testing.assert_array_equal(pine, [True, False])
        self.assertFalse(spruce.any())
        atlas.native_mask = lambda lat, lon, taxon: np.zeros(np.broadcast(lat, lon).shape, bool)
        self.assertTrue(atlas_woodland(atlas, source, 70, boreal=True).is_empty)

    def test_inventory_fills_a_vector_gap_and_keeps_route_and_surface_reservations(
        self,
    ):
        confirmed = shapely.box(-30, -30, 30, 30)
        unconfirmed = shapely.box(30, -30, 80, 30)
        grass, water, building, wet_contact = [
            shapely.box(x - 2, 8, x + 2, 12) for x in (-18, -6, 6, 18)
        ]
        route = shapely.LineString([(-30, 0), (30, 0)])
        features = [
            ("landcover", grass, {"class": "grass"}),
            ("water", water, {}),
            ("building", building, {}),
            ("transportation", route, {"class": "trunk"}),
        ]
        prior = unmapped_woodland(
            unconfirmed, features, (wet_contact,), observed=confirmed
        )
        for reserved in (grass, water, building, wet_contact, unconfirmed):
            self.assertEqual(prior.intersection(reserved).area, 0)
        self.assertTrue(prior.contains(shapely.Point(0, -7)))
        stems = habitat(SimpleNamespace(features=features), woodland_prior=prior)
        self.assertFalse(stems.covers(shapely.Point(0, -3.9)))

    def test_atlas_tree_cells_join_across_the_dateline(self):
        def land_cells(lat, lon):
            self.assertTrue((abs(lon) <= 180).all())
            return np.full(np.broadcast(lat, lon).shape, 10), None

        def evidence_windows(bounds, _):
            extent = shapely.box(*bounds)
            for west in (179.98, -180):
                tile = (west, 0, west + 0.02, 0.02)
                if extent.intersection(shapely.box(*tile)).area > 0:
                    yield tile

        atlas = SimpleNamespace(
            land_cells=land_cells, evidence_windows=evidence_windows
        )
        source = SimpleNamespace(lon=179.9999, lat=0.01, metres=np.full(2, 120_000.0))
        woodland = atlas_woodland(atlas, source, 35)
        self.assertTrue(woodland.covers(shapely.box(-30, -30, 30, 30)))

    def test_spacing_is_independent_of_candidate_order(self):
        xy = np.array([[0, 0], [0, 1], [6, 1], [6, 2], [9, 8]], dtype=float)
        ranks = np.array([0.2, 0.8, 0.3, 0.3, 0.1])
        keep = spaced_sites(xy, ranks, 2.9)
        np.testing.assert_array_equal(keep, [True, False, True, False, True])
        np.testing.assert_array_equal(
            spaced_sites(xy[::-1], ranks[::-1], 2.9)[::-1], keep
        )

    def test_mixed_spacing_honours_larger_exclusion_in_either_rank_order(self):
        xy = np.array([[0, 0], [1.7, 0], [3.7, 0]], dtype=float)
        spacing = np.array([2.3, 1.4, 1.4])
        np.testing.assert_array_equal(
            spaced_sites(xy, np.array([0.8, 0.3, 0.5]), spacing), [False, True, True]
        )
        np.testing.assert_array_equal(
            spaced_sites(xy, np.array([0.2, 0.3, 0.5]), spacing), [True, False, True]
        )

    def test_mapped_polylepis_interior_supports_a_closer_spacing(self):
        source = SimpleNamespace(
            lon=-79.22, lat=-2.78, metres=np.array([111190.0, 111132.0])
        )
        mapped = shapely.box(0, 0, 20, 20)
        xy = np.array([[0.3, 10], [10, 10], [18, 10]])
        spacing = stem_spacing(source, xy, mapped, 2083, lambda sites: sites[:, 0] < 15)
        self.assertGreater(spacing[0], 2.1)
        self.assertLess(spacing[1], 1.65)
        self.assertEqual(spacing[2], 2.9)

    def test_local_polylepis_edge_keeps_stems_already_selected_by_the_region(self):
        source = SimpleNamespace(
            lon=-79.22, lat=-2.78, metres=np.array([111190.0, 111132.0])
        )
        local = shapely.box(-10, -0.2, 10, 10)
        mature = (np.array([[-0.7, 0.0], [0.7, 0.0]]), np.ones((2, 3)))
        with patch("outshine.vegetation.woodland_sites.tile_sites", return_value=[]):
            xy, _, canopy = woodland_sites(
                source,
                local,
                np.zeros(2),
                9,
                2083,
                mature=mature,
                polylepis=lambda positions: np.ones(len(positions), dtype=bool),
            )
        np.testing.assert_array_equal(xy, mature[0])
        np.testing.assert_array_equal(canopy, [True, True])

    def test_crop_keeps_neighbour_competition_and_the_walking_reservation(self):
        xy = np.array([[0, 0], [4, 0], [9, 0], [11, 0], [18, 0], [8, 8]], dtype=float)
        marks = np.zeros((len(xy), 3))
        domain = shapely.box(-30, -30, 30, 30).difference(shapely.box(3, -1, 5, 1))
        source = SimpleNamespace(lon=0, lat=0, metres=np.ones(2))

        def collect(_, centre, radius, seed, **settings):
            inside = np.linalg.norm(xy - centre, axis=1) < radius
            yield xy[inside], marks[inside]

        def field(_, positions, seed, *, scale):
            return (
                (30 - positions[:, 0]) / 30
                if seed == 0xA91B
                else np.full(len(positions), 0.5)
            )

        with (
            patch("outshine.vegetation.woodland_sites.tile_sites", side_effect=collect),
            patch(
                "outshine.vegetation.woodland_sites.patch_density", side_effect=field
            ),
        ):
            full, _, canopy = woodland_sites(source, domain, np.zeros(2), 20, 0)
            inner, _, inner_canopy = woodland_sites(source, domain, np.zeros(2), 10, 0)

        np.testing.assert_array_equal(full, [[0, 0], [11, 0], [18, 0], [8, 8]])
        np.testing.assert_array_equal(inner, [[0, 0], [8, 8]])
        np.testing.assert_array_equal(canopy[[0, 3]], inner_canopy)
