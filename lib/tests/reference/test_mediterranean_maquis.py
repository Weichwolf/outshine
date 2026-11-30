from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from outshine.terrain.land_cover import MAQUIS_FLOORS, MAQUIS_SURFACES
from outshine.vegetation.mediterranean_maquis import (
    MAQUIS_LEAVES,
    MAQUIS_WOOD,
    MEDITERRANEAN_WOODLANDS,
    maquis_floor_patches,
    maquis_habitat,
    maquis_shrub,
)
from outshine.world.scene import ReferenceScene
from shapely import box


class MediterraneanMaquisTest(TestCase):
    def test_open_scrub_uses_both_sources_and_respects_mapped_exclusions(self):
        xy = np.column_stack((np.arange(7), np.zeros(7)))
        land = np.array([20, 30, 10, 20, 20, 30, 20])
        ecoregion = np.full(len(land), MEDITERRANEAN_WOODLANDS)
        ecoregion[4] = 799
        cover = SimpleNamespace(
            coordinates=lambda xy: xy.T,
            atlas=SimpleNamespace(land_cells=lambda lat, lon: (land, ecoregion)),
            overrides=(
                ("scrub", box(4.8, -1, 5.2, 1)),
                ("wood", box(0.8, -1, 5.2, 1)),
                ("water", box(2.8, -1, 3.2, 1)),
                ("green crop", box(5.8, -1, 6.2, 1)),
            ),
        )
        np.testing.assert_allclose(
            maquis_habitat(cover, xy), (0.85, 0.36, 0, 0, 0, 0.85, 0)
        )

    def test_prototypes_keep_low_scaffolds_and_reduce_far_foliage(self):
        for form in range(4):
            with self.subTest(form=form):
                high, radius = maquis_shrub(form, True)
                low, _ = maquis_shrub(form, False)
                self.assertGreater(radius, 0.65)
                self.assertGreater(len(high[MAQUIS_WOOD][1]), 0)
                self.assertLess(len(low[MAQUIS_WOOD][1]), len(high[MAQUIS_WOOD][1]))
                self.assertGreater(
                    len(high[MAQUIS_LEAVES][1]), 8 * len(low[MAQUIS_LEAVES][1])
                )
                vertices = high[MAQUIS_LEAVES][0]
                self.assertLess(vertices[:, 2].max(), 2.8)
                np.testing.assert_allclose(
                    np.ptp(low[MAQUIS_LEAVES][0], axis=0),
                    np.ptp(vertices, axis=0),
                    rtol=0.15,
                )

    def test_floor_clumps_respect_support_slope_and_wetland_cover(self):
        xy = np.array([[-20.0, 0], [20, 0], [35, 0]])
        cover = SimpleNamespace(
            coordinates=lambda points: points.T,
            source=SimpleNamespace(
                height=lambda points: 1.7 * np.maximum(points[:, 0], 0),
            ),
            atlas=SimpleNamespace(
                land_cells=lambda lat, lon: (
                    np.array([20, 20, 90]),
                    np.full(3, MEDITERRANEAN_WOODLANDS),
                )
            ),
            overrides=(),
        )
        with patch(
            "outshine.vegetation.mediterranean_maquis.patch_density",
            side_effect=lambda source, points, seed, **kwargs: np.full(
                len(points), 0.75
            ),
        ):
            coverage = maquis_floor_patches(cover, xy, 2083)
        self.assertGreater(coverage[0], 0.6)
        np.testing.assert_array_equal(coverage[1:], 0)

    def test_regional_material_preserves_unselected_terrain(self):
        xy = np.array(
            [[0.0, 0.0], [2.0, 0.0], [0.0, 3.0], [4.0, 0.0], [6.0, 0.0], [4.0, 3.0]]
        )
        vertices = np.column_stack((xy, xy[:, 1] * 0.3))
        faces = np.array([[0, 1, 2], [3, 4, 5]])
        source = SimpleNamespace(lon=10.5, lat=36.8, metres=np.array([89000, 111132]))
        cover = SimpleNamespace(
            coordinates=lambda xy: xy.T,
            atlas=SimpleNamespace(
                land_cells=lambda lat, lon: (
                    np.where(lon < 3, 20, 40),
                    np.full(len(lon), MEDITERRANEAN_WOODLANDS),
                )
            ),
            overrides=(),
        )
        scene = SimpleNamespace(
            maquis=True,
            open_cover=cover,
            source=source,
            canopy_seed=2083,
            substrate_blends={},
            mediterranean_floor_weights=lambda xy: np.where(xy[:, 0] < 3, 0.5, 0),
        )
        selected, unchanged = ReferenceScene.mediterranean_surfaces(
            scene, "regional soil", vertices, faces
        )
        self.assertEqual(selected[0], MAQUIS_SURFACES["regional soil"])
        np.testing.assert_array_equal(selected[1][selected[2]], vertices[faces[:1]])
        self.assertTrue(
            (ReferenceScene.ground_blend(scene, selected[0], selected[1]) > 0).all()
        )
        self.assertEqual(unchanged[0], "regional soil")
        np.testing.assert_array_equal(unchanged[2], faces[1:])
        selected, unchanged = ReferenceScene.mediterranean_surfaces(
            scene, "forest floor", vertices, faces, local=True
        )
        self.assertEqual(selected[0], MAQUIS_FLOORS["forest floor"])
        np.testing.assert_array_equal(selected[1][selected[2]], vertices[faces[:1]])
        np.testing.assert_array_equal(
            ReferenceScene.ground_blend(scene, selected[0], selected[1]), 0.5
        )
        self.assertEqual(unchanged[0], "forest floor")
        np.testing.assert_array_equal(unchanged[2], faces[1:])
        [(road, _, road_faces)] = ReferenceScene.mediterranean_surfaces(
            scene, "road", vertices, faces, local=True
        )
        self.assertEqual(road, "road")
        np.testing.assert_array_equal(road_faces, faces)
