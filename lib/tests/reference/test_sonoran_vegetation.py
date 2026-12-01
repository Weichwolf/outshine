import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.materials.palette import GROUND_BLENDS
from outshine.terrain.ground_surface import MINERAL_TRAIL_SHOULDER_M
from outshine.vegetation.open_cover import SONORAN_DESERT, RegionalOpenCover
from outshine.vegetation.plants.carnegiea.gigantea import SAGUARO, SKIN, SPINES, saguaro
from outshine.vegetation.sonoran import (
    SAGUARO_TAXON,
    SONORAN_PATH,
    SONORAN_SOIL,
    sonoran_woody,
)
from outshine.world.geometry_products import LocalGeometry
from outshine.world.scene import ReferenceScene
from shapely.geometry import LineString, box


def slope(xy):
    return np.asarray(xy) @ [0.13, 0.04]


def terrain(left, right):
    xy = np.array(((left, -10), (right, -10), (right, 10), (left, 10)))
    return np.column_stack((xy, slope(xy))), np.array(((0, 1, 2), (0, 2, 3)))


class SonoranVegetationTest(unittest.TestCase):
    def test_saguaro_detail_preserves_shoot_heights_and_closed_ribbed_skin(self):
        small = saguaro(0, 4, True)[SKIN][0]
        low = saguaro(3, 4, False)
        high = saguaro(3, 4, True)
        self.assertGreater(high[SKIN][0][:, 2].max(), small[:, 2].max() + 4.5)
        self.assertLess(abs(high[SKIN][0][:, 2].max() - low[SKIN][0][:, 2].max()), 0.04)
        self.assertNotIn(SPINES, low)
        self.assertIn(SPINES, high)
        _, faces = high[SKIN]
        edges = np.sort(
            np.concatenate((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [0, 2]])),
            axis=1,
        )
        _, incidences = np.unique(edges, axis=0, return_counts=True)
        np.testing.assert_array_equal(incidences, 2)
        self.assertLess(len(low[SKIN][1]), 0.34 * len(faces))

    def test_native_sites_reserve_routes_and_water_on_sloped_ground(self):
        atlas = SimpleNamespace(
            land_cells=lambda lat, lon: (
                np.full(len(lat), 20),
                np.full(len(lat), SONORAN_DESERT),
            ),
            sample=lambda lat, lon: SimpleNamespace(native_candidates=(SAGUARO_TAXON,)),
        )
        source = SimpleNamespace(
            lon=-111.19,
            lat=32.27,
            datum=815,
            metres=np.array([94345, 111132]),
            height=slope,
            features=[("water", box(10, -2, 14, 2), {})],
        )
        cover = RegionalOpenCover(atlas, source, datetime(2026, 5, 7, tzinfo=UTC))
        xy = np.array([[-7, 2], [0, 0], [1.1, 0], [6, 0], [12, 0]], dtype=float)
        marks = np.zeros((len(xy), 3))
        with patch(
            "outshine.vegetation.sonoran.tile_sites",
            side_effect=lambda *args, **kwargs: iter([(xy, marks)]),
        ):
            result = list(
                sonoran_woody(
                    cover,
                    {"ground": terrain(-16, 16), "unpaved path": terrain(-1, 1)},
                    np.zeros(2),
                    2083,
                )
            )
        self.assertEqual([batch[0] for batch in result], [SAGUARO])
        poses = result[0][3]
        np.testing.assert_array_equal(poses[:, :2], xy[[0, 3]])
        np.testing.assert_allclose(
            poses[:, 2], slope(poses[:, :2]) - 0.06 - 0.12 * poses[:, 4]
        )

    def test_tread_blends_to_bare_soil_on_the_existing_shoulder(self):
        scene = object.__new__(ReferenceScene)
        scene.local = LocalGeometry()
        scene.sand = None
        scene.local.support.mineral_trail_edges = LineString([(0, -2), (0, 2)])
        width = MINERAL_TRAIL_SHOULDER_M
        vertices = np.array([[0, 0, 0], [width / 2, 0, 0], [width, 0, 0]])
        scene.local.geometry["unpaved path"] = vertices, []
        np.testing.assert_allclose(
            scene.ground_blend(SONORAN_PATH, vertices), [1, 0.5, 0]
        )
        self.assertEqual(GROUND_BLENDS[SONORAN_PATH], SONORAN_SOIL)
