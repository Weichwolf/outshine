import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.mangroves import (
    BARK,
    MANGROVE_FORMS,
    mangrove_crown,
    mangrove_forms,
    mangrove_geometry,
    mangrove_margin,
    mangrove_roots,
    mangrove_sites,
)
from outshine.vegetation.plants._mangrove import GENERIC_FORMS
from outshine.vegetation.plants.avicennia import alba, marina
from outshine.vegetation.plants.rhizophora import apiculata


class MangroveTest(unittest.TestCase):
    def test_grass_margin_blends_across_the_atlas_edge(self):
        source = SimpleNamespace(lon=-82, lat=27, metres=np.array([99_000, 111_132]))
        atlas = SimpleNamespace(
            land_cells=lambda latitude, longitude: (
                np.where(longitude >= source.lon, 95, 30),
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
            land_cells=lambda latitude, longitude: (
                np.where((longitude - source.lon) * source.metres[0] < 25, 95, 10),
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
