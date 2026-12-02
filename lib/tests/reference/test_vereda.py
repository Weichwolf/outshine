import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.landscape_cover import wet_bank_reflectance
from outshine.vegetation.plants.mauritia import flexuosa
from outshine.vegetation.vereda import VEREDA_CORE, VEREDA_MARGIN, vereda_banks
from outshine.world.sand_deposits import observed_sand_cover, regional_sand

from lib.tests.fixtures.vegetation.build_atlas import covering_keys
from lib.tests.fixtures.vegetation.sentinel_vereda import (
    dune_classes,
    jalapao_observations,
    vereda_classes,
)


class VeredaTest(unittest.TestCase):
    def test_dune_signals_leave_cloud_and_mixed_cover_unclassified(self):
        red = np.array([0.4, 0.4, 0.22, 0.4, 0.1, 0.1, 0.4])
        nir = np.array([0.44, 0.44, 0.30, 0.44, 0.40, 0.4, 0.44])
        scene = np.array([5, 5, 4, 5, 4, 9, 6])
        sand, vegetation = dune_classes(red, nir, scene)
        np.testing.assert_array_equal(sand, [1, 1, 0, 0, 0, 0, 0])
        np.testing.assert_array_equal(vegetation, [0, 0, 0, 0, 1, 0, 0])

    def test_sand_observation_updates_local_cover_and_regional_material(self):
        tags = {"class": "sand", "id": 1}
        original = shapely.box(0, 0, 9, 4)
        vegetation = shapely.box(5, -1, 7, 5)
        exposed = shapely.box(-2, 0, 2, 4)
        features = [
            ("landcover", original, tags),
            ("landcover", shapely.box(12, 0, 16, 4), tags | {"id": 2}),
        ]
        resolved, footprint = observed_sand_cover(features, exposed, vegetation)
        self.assertTrue(footprint.equals(original.union(exposed).difference(vegetation)))
        self.assertEqual(len(resolved), 5)
        self.assertIn(features[1], resolved)
        self.assertEqual(
            [tags["class"] for _, shape, tags in resolved if shape.contains(shapely.Point(6, 2))],
            ["grass"],
        )
        points = np.array([[0, 0, 1], [9, 0, 1], [9, 4, 2], [0, 4, 2]], dtype=float)
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        batches = list(regional_sand(
            "sand", points, faces, footprint, "corrected sand", vegetation=vegetation,
        ))
        area = {}
        for name, vertices, triangles in batches:
            area[name] = area.get(name, 0) + shapely.area(
                shapely.polygons(vertices[triangles, :2])
            ).sum()
        self.assertAlmostEqual(area["corrected sand"], 28.0)
        self.assertAlmostEqual(area["grass"], 8.0)

    def test_clear_vegetation_must_be_moist_for_both_observation_classes(self):
        red = np.array([0.10, 0.14, 0.10, 0.10, 0.10, np.nan])
        nir = np.array([0.34, 0.30, 0.34, 0.34, 0.34, 0.34])
        swir = np.array([0.21, 0.30, 0.43, 0.21, 0.21, 0.21])
        scene = np.array([4, 5, 4, 6, 9, 4])
        np.testing.assert_array_equal(
            vereda_classes(red, nir, swir, scene), [2, 1, 0, 0, 0, 0]
        )

    def test_pinned_dry_season_crop_retains_both_classes_and_open_crest(self):
        lat, lon = -10.564722, -46.661111
        records, polygons, sources = jalapao_observations(
            covering_keys([(lat, lon)]), 0
        )
        self.assertEqual(
            [row["map_unit"] for row in records], [VEREDA_MARGIN, VEREDA_CORE]
        )
        self.assertEqual({index for _, index in polygons}, {1, 2})
        self.assertFalse(
            any(area.covers(shapely.Point(lon, lat)) for area, _ in polygons)
        )
        self.assertTrue(
            sources["jalapao_sentinel_vegetation"]["datetime"].startswith("2023-07-03")
        )

    def test_observed_banks_exclude_the_channel_and_resolved_water(self):
        source = SimpleNamespace(
            features=[
                (
                    "waterway",
                    shapely.LineString([(0, -10), (0, 10)]),
                    {"class": "stream"},
                ),
                (
                    "waterway",
                    shapely.LineString([(100, -10), (100, 10)]),
                    {"class": "stream", "brunnel": "tunnel"},
                ),
            ]
        )
        cover = SimpleNamespace(
            source=source, atlas=SimpleNamespace(observation_indices={VEREDA_CORE: 1})
        )
        water = SimpleNamespace(footprint=shapely.box(4, -3, 12, 3))
        with patch(
            "outshine.vegetation.vereda.atlas_cover_regions",
            return_value=shapely.box(-8, -80, 120, 80),
        ):
            banks = vereda_banks(cover, [water])
        points = shapely.points([(0, 0), (1.9, 0), (8, 0), (19, 0), (67, 0), (105, 0)])
        np.testing.assert_array_equal(
            banks.covers(points), [False, False, False, True, False, False]
        )

    def test_wet_substrate_blend_preserves_open_ground_and_exclusions(self):
        source = SimpleNamespace(features=[], lon=0, lat=0, metres=np.array([1e5, 1e5]))
        cover = SimpleNamespace(source=source, exclusion=shapely.box(3.5, 0, 4.5, 2))
        points = np.array([[[0, 1], [2, 1], [4, 1], [7, 1], [12, 1]]])
        indices, fields = wet_bank_reflectance(
            cover, shapely.box(1, -5, 11, 5), points, np.array([2, 2]), 9
        )
        np.testing.assert_array_equal(indices, [1, 3])
        self.assertLess(fields[0, 3], fields[1, 3])

    def test_buriti_fans_attach_to_petiole_ends_at_both_detail_levels(self):
        results = []
        for detailed in (False, True):
            meshes, radius = flexuosa.buriti(1, detailed)
            vertices, faces = meshes[flexuosa.FANS]
            petiole, _ = meshes[flexuosa.PETIOLE]
            # The common vertex of each leaf base is the petiole end cap centre.
            anchors = vertices[np.flatnonzero(np.bincount(faces.ravel()) > 10)]
            self.assertTrue(np.isfinite(vertices).all())
            self.assertEqual(len(anchors), 16)
            self.assertLess(
                np.linalg.norm(anchors[:, None, :] - petiole[None, :, :], axis=-1)
                .min(axis=1)
                .max(),
                1e-6,
            )
            self.assertGreater(radius, 3.0)
            results.append(anchors)
        np.testing.assert_allclose(*results, atol=1e-6)
