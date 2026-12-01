import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.materials.palette import GROUND_BLENDS
from outshine.rendering.snow import ground_snow
from outshine.vegetation import boreal_floor
from outshine.vegetation.boreal_floor import BorealFloor
from outshine.vegetation.bryophytes import BOREAL_MOSS_FLOOR, MOSS_MAT
from outshine.vegetation.plants.vaccinium import myrtillus, vitis_idaea


def grade(west, east):
    xy = np.array([[west, -45], [east, -45], [east, 45], [west, 45]])
    return np.c_[xy, 0.17 * xy[:, 0]], np.array([[0, 1, 2], [0, 2, 3]])


class BorealFloorTest(unittest.TestCase):
    def setUp(self):
        source = SimpleNamespace(lon=29.4, lat=66.2, metres=np.array([44_900, 111_132]))

        def native_mask(lat, lon, taxon):
            return lon < 0 if taxon == myrtillus.TAXON_ID else lon > 0

        self.cover = SimpleNamespace(
            source=source,
            atlas=SimpleNamespace(native_mask=native_mask),
            coordinates=lambda xy: xy.T,
            month=7,
        )
        self.floor = BorealFloor(
            self.cover, shapely.box(-32, -36, 28, 36),
            np.array([[-5, 0], [3, 0], [6, 0], [9, 0]]), seed=2083,
        )

    def test_regional_shrubs_use_native_species_and_fitted_surface_clearances(self):
        surfaces = {"forest floor": grade(-40, 40), "unpaved path": grade(-1, 1)}
        reserve = shapely.box(7, -4, 10, 4)
        xy = np.c_[[-7, -4, 0, 1.36, 4, 8, 34], np.zeros(7)]
        marks = np.tile([0.11, 0.42, 0.001], (len(xy), 1))
        with (
            patch.object(boreal_floor, "tile_sites", return_value=[(xy, marks)]),
            patch.object(self.floor, "moisture", side_effect=lambda xy: np.full(len(xy), 0.8)),
        ):
            rows = list(self.floor.shrub_sites(surfaces, np.zeros(2), reserve))
            self.assertEqual([row[0] for row in rows], [myrtillus, vitis_idaea])
            poses = np.concatenate([row[3] for row in rows])
            np.testing.assert_array_equal(poses[:, 0], [-7, -4, 4])
            np.testing.assert_allclose(poses[:, 2], 0.17 * poses[:, 0] - 0.017)
            moved = list(self.floor.shrub_sites(surfaces, np.array([0, 6]), reserve))
            for first, second in zip(rows, moved, strict=True):
                for left, right in zip(first[3:], second[3:], strict=True):
                    np.testing.assert_array_equal(left, right)
            self.cover.month = 1
            winter = list(self.floor.shrub_sites(surfaces, np.zeros(2), reserve))
            self.assertEqual([row[0] for row in winter], [vitis_idaea])
            self.assertFalse(list(self.floor.shrub_sites(
                surfaces, np.zeros(2), reserve, snow_depth_m=0.32,
            )))

    def test_moss_refinement_tracks_canopy_shelter_and_preserves_fallback(self):
        xy = np.array([[3, 0], [19, 0], [35, 0]])
        with patch.object(boreal_floor, "patch_density", return_value=np.full(3, 0.55)):
            moisture = self.floor.moisture(xy)
        self.assertGreater(moisture[0], moisture[1] + 0.35)
        with patch.object(self.floor, "moisture", return_value=moisture[:2]):
            suitability = self.floor.moss_suitability(xy, lambda xy: np.full(len(xy), 0.16))
            self.assertGreater(suitability[0], suitability[1])
            self.assertEqual(suitability[2], 0.16)
            self.assertEqual(self.floor.moss_radius_scale(xy)[2], 1.0)
        np.testing.assert_array_equal(self.floor.replaces_understory(xy), [True, True, False])

    def test_moss_material_fades_to_the_original_ground_at_the_edge(self):
        vertices = np.array([[28, 0, 0], [27.7, 0, 0], [26.9, 0, 0], [35, 0, 0]])
        with patch.object(self.floor, "moisture", return_value=np.array([0.84, 0.84])):
            blend = self.floor.moss_blend(vertices)
        np.testing.assert_array_equal(blend[[0, 3]], [0.0, 0.0])
        self.assertGreater(blend[1], 0)
        self.assertGreater(blend[2], blend[1])
        self.assertEqual(GROUND_BLENDS[BOREAL_MOSS_FLOOR], MOSS_MAT)
        self.assertEqual(ground_snow(BOREAL_MOSS_FLOOR, 0.05), ground_snow("forest floor", 0.05))
