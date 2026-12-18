import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.sources.elevation import Elevation
from outshine.water.river_control import RiverProfile
from outshine.water.water_surface import WaterBody
from outshine.world import regional
from outshine.world.regional_cache import read_surface, store_surface


class RegionalCacheTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.source = SimpleNamespace(
            lat=0.0,
            lon=0.0,
            datum=0.0,
            metres=np.full(2, 111132.0),
            regional_cache=self.cache,
        )
        self.dem = Elevation([])
        self.dem.sample = lambda lat, lon: np.full_like(lat, 2.0)
        self.water = WaterBody(shapely.box(74, 198, 103, 302), 0, water_class="pond")
        self.data = {}

    def draw(self):
        with (
            patch.object(
                regional,
                "tile_rect",
                return_value=np.array([[0.0, 300.0], [100.0, 200.0]]),
            ),
            patch.object(regional, "regional_tile_grid", return_value=(16, [])),
        ):
            return regional.tile_surface(
                self.source,
                {"tile": (14, 0, 0)},
                self.dem,
                720,
                20,
                self.data,
                (),
                (),
                water_plan=(self.water,),
            )[0]

    def test_live_stage_and_terrain_replace_only_changed_geometry(self):
        original = self.draw()
        with patch.object(regional, "partition_tile", side_effect=AssertionError):
            warm = self.draw()
        for first, second in zip(original, warm, strict=True):
            self.assertEqual(first[0], second[0])
            for a, b in zip(first[1:], second[1:], strict=True):
                self.assertEqual(a.dtype, b.dtype)
                np.testing.assert_array_equal(a, b)

        def highest(products, material):
            return max(v[:, 2].max() for name, v, _ in products if name == material)

        self.water = replace(self.water, level=1.0)
        raised = self.draw()
        self.assertAlmostEqual(
            highest(raised, "regional water") - highest(original, "regional water"), 1.0
        )
        self.dem.sample = lambda lat, lon: np.full_like(lat, 6.0)
        self.assertGreater(
            highest(self.draw(), "regional soil"), highest(raised, "regional soil")
        )
        self.assertEqual(len(list(self.cache.glob("*.npz"))), 3)

    def test_building_tags_and_dem_receipts_invalidate_shells(self):
        tags = {"render_height": 5}
        self.data["building"] = {
            "features": [
                {
                    "properties": tags,
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [[(1, 1), (4, 1), (4, 5), (1, 1)]],
                    },
                }
            ],
            "extent": 100,
        }
        with patch.object(regional, "building_shells", return_value=[]) as shells:
            self.draw()
            self.draw()
            self.assertEqual(shells.call_count, 1)
            tags["render_height"] += 1
            self.draw()
            self.dem.receipts[(12, 0, 0)] = {"sha256": "changed"}
            self.draw()
            self.assertEqual(shells.call_count, 3)

    def test_changed_downstream_profile_and_route_replace_their_mesh(self):
        profile = RiverProfile(
            np.zeros(2),
            self.source.metres,
            shapely.LineString([(90, 200), (90, 300)]),
            np.array([0.0, 100.0]),
            np.array([0.0, -1.0]),
        )
        self.water = replace(self.water, profile=profile, water_class="river")
        original = self.draw()
        self.water = replace(
            self.water, profile=replace(profile, drops_m=np.array([0.0, -3.0]))
        )
        lowered = self.draw()

        def downstream(products):
            return min(
                v[:, 2].min() for name, v, _ in products if name == "regional water"
            )

        self.assertLess(downstream(lowered), downstream(original) - 1.9)
        self.data["transportation"] = {
            "extent": 100,
            "features": [
                {
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [(50, 0), (50, 100)],
                    },
                    "properties": {"class": "tertiary"},
                }
            ],
        }
        self.assertIn("road", {name for name, _, _ in self.draw()})
        self.assertEqual(len(list(self.cache.glob("*.npz"))), 3)

    def test_detailed_elevation_bypasses_cached_geometry(self):
        self.draw()
        self.dem.detail = object()
        with patch.object(regional, "read_surface", side_effect=AssertionError):
            self.draw()

    def test_truncated_or_mismatched_mesh_is_a_miss(self):
        mesh = [("soil", np.eye(3), np.array([[0, 1, 2]]))]
        mesh.append((np.str_("walls"), mesh[0][1], mesh[0][2]))
        store_surface(self.cache, "original", mesh)
        warm = read_surface(self.cache, "original")
        self.assertIs(type(warm[0][0]), str)
        self.assertIs(type(warm[1][0]), np.str_)
        path = self.cache / "other.npz"
        (self.cache / "original.npz").rename(path)
        self.assertIsNone(read_surface(self.cache, "other"))
        path.write_bytes(path.read_bytes()[:50])
        self.assertIsNone(read_surface(self.cache, "other"))
