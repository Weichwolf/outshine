import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.mangroves import (
    BARK,
    MANGROVE_FORMS,
    mangrove_batches,
    mangrove_crown,
    mangrove_forms,
    mangrove_geometry,
    mangrove_margin,
    mangrove_reach,
    mangrove_roots,
    mangrove_sites,
    stilt_thicket_footprint,
)
from outshine.vegetation.plants._mangrove import GENERIC_FORMS, root_guides
from outshine.vegetation.plants.avicennia import alba, marina
from outshine.vegetation.plants.rhizophora import apiculata, mucronata


class MangroveTest(unittest.TestCase):
    def test_grass_margin_blends_across_the_atlas_edge(self):
        source = SimpleNamespace(lon=-82, lat=27, metres=np.array([99_000, 111_132]))
        atlas = SimpleNamespace(
            mangrove_cells=lambda latitude, longitude: (
                longitude >= source.lon,
                np.full(len(latitude), 612),
            )
        )
        points = np.column_stack(([-6, -1, 1, 6], [0, 0, 0, 0]))
        np.testing.assert_allclose(
            mangrove_margin(atlas, source, points), (0, 0.16, 0.84, 1)
        )

    def test_stands_follow_atlas_cover_and_reserve_routes_and_open_water(self):
        source = SimpleNamespace(lon=-82, lat=27, metres=np.array([99_000, 111_132]))
        atlas = SimpleNamespace(
            species=SimpleNamespace(records={}),
            mangrove_cells=lambda latitude, longitude: (
                (longitude - source.lon) * source.metres[0] < 25,
                np.full(len(latitude), 612),
            )
        )
        xy = np.array([[-34, 1], [-21, 1], [0, 1], [6, 1], [15, 1], [31, 1]])
        marks = np.tile([0.30, 0.36, 0.16], (len(xy), 1))
        features = (
            ("water", shapely.box(-50, -20, -31, 20), {"class": "ocean"}),
            (
                "transportation",
                shapely.LineString(((0, -20), (0, 20))),
                {"class": "path"},
            ),
            (
                "landcover",
                shapely.box(9, -12, 20, 12),
                {"class": "grass", "subclass": "recreation_ground"},
            ),
        )
        with patch(
            "outshine.vegetation.mangroves.tile_sites",
            side_effect=lambda *args, **kwargs: iter([(xy, marks)]),
        ):
            positions, forms = mangrove_sites(atlas, source, features, 50, 81, ())
        np.testing.assert_array_equal(positions, xy[[1, 3, 4]])
        self.assertEqual(int(forms[0, 0]), 0)

    def test_a_mapped_indopacific_cell_selects_native_forms_or_generic_fallback(self):
        source = SimpleNamespace(lon=110.4, lat=1.7, metres=np.array([111_000, 111_132]))
        taxa = ({apiculata.TAXON_ID}, {alba.TAXON_ID}, {marina.TAXON_ID}, set(), set())
        atlas = SimpleNamespace(
            native_mask=lambda lat, lon, taxon: np.array([taxon in choices for choices in taxa]),
        )
        xy = np.array([[0, n] for n in range(len(taxa))], dtype=float)
        marks = np.column_stack(([0.01, 0.38, 0.72, 0.45, 0.65], [0.2, 0.8, 0.2, 0.8, 0.2], np.full(5, 0.16)))
        forms = mangrove_forms(atlas, source, xy, marks, np.full(len(xy), 322), np.ones(len(xy)))
        self.assertEqual(
            tuple(MANGROVE_FORMS[index] for index in forms),
            (apiculata.FORMS[0], alba.FORMS[1], marina.FORMS[0], GENERIC_FORMS[1], GENERIC_FORMS[2]),
        )

    def test_open_channels_and_water_observations_reserve_mangrove_roots(self):
        source = SimpleNamespace(lon=-82, lat=27, metres=np.array([99_000, 111_132]))
        atlas = SimpleNamespace(
            species=SimpleNamespace(records={}),
            mangrove_cells=lambda lat, lon: (
                np.ones(len(lat), dtype=bool), np.full(len(lat), 612),
            ),
        )
        xy = np.array([[0, 0], [6, 0], [14, 0], [25, 0], [35, 0]], dtype=float)
        marks = np.tile([0.07, 0.2, 0.2], (len(xy), 1))
        features = (
            ("waterway", shapely.LineString(((0, -10), (0, 10))), {"class": "stream"}),
            (
                "waterway", shapely.LineString(((25, -10), (25, 10))),
                {"class": "stream", "covered": "yes"},
            ),
        )
        fitted = SimpleNamespace(footprint=shapely.box(12, -2, 16, 2))
        observed = shapely.box(33, -2, 37, 2)
        with patch(
            "outshine.vegetation.mangroves.tile_sites", return_value=iter([(xy, marks)]),
        ):
            points, _ = mangrove_sites(
                atlas, source, features, 40, 81, (), fitted_water=(fitted,),
                observed_water=(observed,),
            )
        np.testing.assert_array_equal(points, xy[[1, 3]])

    def test_mangrove_detail_accounts_for_airborne_camera_height(self):
        ground = {
            "ground": (
                np.array([[-10, -10, 0], [10, -10, 0], [10, 10, 0], [-10, 10, 0]]),
                np.array([[0, 1, 2], [0, 2, 3]]),
            ),
        }
        sites = (np.zeros((1, 2)), np.array([[0.0, 0.17, 1.0]]))
        aerial = list(mangrove_batches(ground, sites, np.zeros(2), 50, eye_z=100))
        standing = list(mangrove_batches(ground, sites, np.zeros(2), 50, eye_z=1.7))
        self.assertEqual(len(aerial), 1)
        self.assertIs(aerial[0][2], mangrove_crown(0))
        self.assertIs(standing[0][2], mangrove_geometry(0, True)[0])
        self.assertEqual(standing[1][0], "mangrove roots")
        np.testing.assert_array_equal(aerial[0][3], standing[0][3])

    def test_roots_ground_on_the_solved_surface_and_skip_unsupported_feet(self):
        pose = np.array([[0, 0, 0.07, 0.63, 0.92]])

        def surface(xy):
            height = 0.09 + xy @ [0.09, -0.12]
            return np.where(xy[:, 0] >= 0, height, -np.inf)

        red, _ = mangrove_roots(1, pose, surface)[BARK[0]]
        feet = np.asarray(red).reshape(-1, 38, 3)[:, -1]
        self.assertTrue(0 < len(feet) < 9)
        np.testing.assert_allclose(feet[:, 2], surface(feet[:, :2]) - 0.045)
        black, _ = mangrove_roots(2, pose, surface)[BARK[1]]
        pegs = np.asarray(black).reshape(-1, 26, 3)
        self.assertTrue(0 < len(pegs) < 27)
        np.testing.assert_allclose(pegs[:, -2, 2], surface(pegs[:, -2, :2]) - 0.045)
        self.assertTrue((pegs[:, -1, 2] > pegs[:, -2, 2]).all())

    def test_loop_root_cohort_uses_native_range_and_shares_the_sunda_stand(self):
        source = SimpleNamespace(lon=39.4, lat=-6.2, metres=np.array([111_000, 111_132]))
        native = {
            apiculata.TAXON_ID: [False, True, True],
            mucronata.TAXON_ID: [True, True, False],
            marina.TAXON_ID: [True, True, True],
        }
        atlas = SimpleNamespace(
            native_mask=lambda lat, lon, taxon: np.array(native.get(taxon, [False] * 3)),
        )
        marks = np.array([[0.60, 0.2, 0.16], [0.60, 0.2, 0.16], [0.99, 0.2, 0.16]])
        forms = mangrove_forms(atlas, source, np.zeros((3, 2)), marks, np.zeros(3), np.zeros(3))
        self.assertEqual(
            tuple(MANGROVE_FORMS[index] for index in forms),
            (mucronata.FORMS[0], apiculata.FORMS[0], marina.FORMS[0]),
        )

    def test_stilt_recruitment_uses_coherent_mapped_cover_and_native_ranges(self):
        source = SimpleNamespace(lon=0, lat=0, metres=np.array([111_319, 111_132]))

        def mangrove_cells(lat, lon):
            lat, lon = np.broadcast_arrays(lat, lon)
            mapped = (lon >= 0) & (lon < 0.001) & (abs(lat) < 0.001)
            return mapped, np.zeros_like(mapped, dtype=int)

        def native_mask(lat, lon, taxon):
            lat, lon = np.broadcast_arrays(lat, lon)
            return lat >= 0 if taxon == mucronata.TAXON_ID else lon >= 0.0005

        atlas = SimpleNamespace(
            species=SimpleNamespace(records={mucronata.TAXON_ID: None}),
            mangrove_cells=mangrove_cells,
            native_mask=native_mask,
            evidence_windows=lambda bounds, field: (bounds,),
        )
        footprint = stilt_thicket_footprint(atlas, source, 150)
        self.assertTrue(footprint.contains(shapely.Point(35, 25)))
        self.assertFalse(footprint.intersects(shapely.MultiPoint([(-35, 25), (85, 25), (35, -25)])))

    def test_loop_roots_fork_to_distinct_supported_contacts_and_reserve_their_reach(self):
        form = mucronata.FORMS[1]
        index = MANGROVE_FORMS.index(form)
        pose = np.array([[0, 0, 0.07, 0, 1]])
        guide, tips, _ = root_guides(form)

        def slope(xy):
            return 0.08 + xy @ [0.03, -0.06]

        points, _ = mangrove_roots(index, pose, slope)[form.bark]
        tubes = np.asarray(points).reshape(-1, 38, 3)
        count = len(guide)
        self.assertGreater(len(tubes), count)
        feet = tubes[:, -1]
        np.testing.assert_allclose(feet[:count, :2], tips)
        np.testing.assert_allclose(feet[:, 2], slope(feet[:, :2]) - 0.045)
        self.assertEqual(len(np.unique(feet[:, :2], axis=0)), len(feet))
        self.assertLessEqual(np.linalg.norm(tubes[:, :, :2], axis=2).max(), mangrove_reach(index))

        def unsupported_parent(xy):
            return np.where(np.linalg.norm(xy - tips[0], axis=1) < 0.001, -np.inf, slope(xy))

        remaining, _ = mangrove_roots(index, pose, unsupported_parent)[form.bark]
        self.assertEqual(len(remaining), len(points) - 2 * 38)

    def test_distant_crown_keeps_the_medium_canopy_envelope(self):
        for form, recipe in enumerate(MANGROVE_FORMS):
            with self.subTest(form=form):
                leaves = recipe.foliage
                medium, _ = mangrove_geometry(form, False)
                proxy = mangrove_crown(form)
                points, faces = proxy[leaves]
                self.assertLess(len(faces), 220)
                for extreme in (np.min, np.max):
                    np.testing.assert_allclose(
                        extreme(points, axis=0), extreme(medium[leaves][0], axis=0)
                    )
