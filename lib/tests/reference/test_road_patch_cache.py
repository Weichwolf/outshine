from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from outshine.architecture.transport.crown_constraints import CrownConstraints
from outshine.world.crown_surface import CrownPatch
from outshine.world.road_terrain import RoadTerrain, _geography


class RoadPatchCacheTest(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = SimpleNamespace(
            road_cache=Path(directory.name),
            dem=SimpleNamespace(receipts={(12, 0, 0): {"sha256": "first"}}, detail=None),
            detail_receipts=[],
            dry_intermittent_ids=(),
            _route_window_options={"detail_provider": "default", "detail_raster": None},
        )
        self.tile = (16, 3, 3)
        self.way = {"properties": {"class": "minor"}, "geometry": [[1, 3], [2, 4]]}
        self.vectors = {(14, 0, 0): {"transportation": {"features": [self.way]}}}

    def build(self, tile):
        x, y = _geography(tile)
        prior = np.zeros((len(y), len(x)))
        target = prior.copy()
        target[1, 1] = 1
        constraints = CrownConstraints(
            np.array([[129, 130, 131]]), np.array([[0., 1., 0.]]),
            np.array([-.2]), np.array([.2]),
        )
        return x, y, CrownPatch(prior, target, constraints)

    def read(self, expected_builds):
        terrain = RoadTerrain(self.source, self.vectors)
        with patch.object(terrain, "_prepare_tile", side_effect=self.build) as build:
            result = terrain._tile(self.tile)
        self.assertEqual(build.call_count, expected_builds)
        return result

    def test_replays_constraints_and_refits_after_moving_the_camera(self):
        first = self.read(1)
        self.source.lat = 1.0
        self.source.datum = 2.0
        second = self.read(0)
        np.testing.assert_array_equal(first.height, second.height)
        self.assertAlmostEqual(second.height[1, 1], 0.2)

    def test_new_terrain_access_and_neighbour_inputs_cannot_reuse_the_prior(self):
        self.read(1)
        self.way["properties"]["class"] = "service"
        self.read(1)
        self.way["geometry"][1][0] = 3
        self.read(1)
        self.vectors[14, 1, 0] = {}
        self.read(1)
        self.source.dem.receipts[12, 0, 0]["sha256"] = "changed"
        self.read(1)
        self.source.dry_intermittent_ids = ("river",)
        self.read(1)
        self.source.detail_receipts.append({"sha256": "detail"})
        self.read(1)
        self.source.dem.detail = SimpleNamespace(route_weight=np.ones((2, 2)))
        self.read(1)
        self.source.dem.detail.route_weight[1, 1] = 0
        self.read(1)
        self.read(0)

    def test_mixed_cached_and_fresh_tiles_solve_the_shared_edge_again(self):
        east = (16, 4, 3)

        def build(tile):
            x, y = _geography(tile)
            prior = np.zeros((len(y), len(x)))
            target = prior.copy()
            target[1, -1 if tile == self.tile else 0] = 1
            constraints = None
            if tile == east:
                constraints = CrownConstraints(
                    np.array([[129, 130, 131]]), np.array([[1., 0., 0.]]),
                    np.array([-.3]), np.array([.3]),
                )
            return x, y, CrownPatch(prior, target, constraints)

        partial = RoadTerrain(self.source, self.vectors)
        with patch.object(partial, "_prepare_tile", side_effect=build):
            partial._patch(self.tile)
        terrain = RoadTerrain(self.source, self.vectors)
        with patch.object(terrain, "_prepare_tile", side_effect=build) as fresh:
            left = terrain._tile(self.tile)
            right = terrain._tile(east)
        fresh.assert_called_once_with(east)
        self.assertAlmostEqual(left.height[1, -1], 0.3)
        np.testing.assert_array_equal(left.height[:, -1], right.height[:, 0])

    def test_custom_vector_objects_bypass_storage(self):
        self.way["properties"]["extra"] = object()
        self.read(1)
        self.read(1)
        self.assertFalse(list(self.source.road_cache.iterdir()))

    def test_unavailable_and_truncated_entries_are_rebuilt(self):
        terrain = RoadTerrain(self.source, self.vectors)
        with patch.object(terrain, "_prepare_tile", return_value=None):
            self.assertIsNone(terrain._tile(self.tile))
        self.assertFalse(list(self.source.road_cache.iterdir()))
        self.read(1)
        entry, = self.source.road_cache.iterdir()
        entry.write_bytes(b"truncated")
        self.read(1)
        self.read(0)
