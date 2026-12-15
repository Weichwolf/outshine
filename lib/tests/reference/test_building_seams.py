import unittest
from types import SimpleNamespace

import numpy as np
from outshine.geometry.geodesy import metres_at
from outshine.sources.tiles import tile_geography
from outshine.world.sources import LocalScene
from shapely.geometry import MultiPolygon, box, mapping


class BuildingSeamTest(unittest.TestCase):
    def scene(self, east, *, height=12):
        scene = LocalScene.__new__(LocalScene)
        scene._radius = 60
        west, right = (14, 8192, 8191), (14, 8193, 8191)
        lat, lon = tile_geography(np.array([[4096, 2010]]), 4096, west)
        scene.lat, scene.lon = lat[0], lon[0]
        scene.metres = metres_at(scene.lat)
        row = MultiPolygon([box(4050, 2000, 4106, 2020), box(4000, 2000, 4020, 2020)])
        vectors = {}
        scene.features = []
        for tile, shape, identity, h in (
            (west, row, 12, 12),
            (right, east, 21, height),
        ):
            feature = {
                "id": identity,
                "properties": {"render_height": h},
                "geometry": mapping(shape),
            }
            vectors[tile] = {"building": {"extent": 4096, "features": [feature]}}
            scene.features.extend(
                ("building", p, t)
                for p, t in scene._tile_building_rows(tile, vectors[tile], select=None)
            )
        scene.road_terrain = SimpleNamespace(vectors=vectors)
        return scene

    def test_regrouped_outline_is_recovered_from_either_side(self):
        scene = self.scene(box(-10, 2000, 40, 2020))
        full = box(-52, -5, 22, 5)
        a, b = scene.building_observations(full)
        self.assertEqual(a[1]["id"], b[1]["id"])
        self.assertTrue(a[0].disjoint(b[0]))
        for x in [-16, 0, 16]:
            with self.subTest(x=x):
                [footprint] = scene.buildings_in(box(x - 1, -1, x + 1, 1))
                self.assertTrue(footprint.covers(box(-20, -5, 20, 5)))
                self.assertTrue(footprint.equals(a[0]) or footprint.equals(b[0]))

    def test_different_storeys_or_wall_traces_remain_separate(self):
        for east, height in [
            (box(-10, 2000, 40, 2020), 18),
            (box(-10, 2004, 40, 2020), 12),
            (box(-3, 2000, 40, 2020), 12),
        ]:
            scene = self.scene(east, height=height)
            self.assertEqual(len(list(scene.buildings_in(box(-1, -1, 1, 1)))), 2)

    def test_ambiguous_partners_do_not_absorb_an_outline(self):
        scene = self.scene(box(-10, 2000, 40, 2020))
        east = scene.road_terrain.vectors[(14, 8193, 8191)]["building"]["features"]
        east.append(east[0] | {"id": 22, "geometry": mapping(box(-10, 2000, 35, 2020))})
        [west] = scene.buildings_in(box(-17, -1, -15, 1))
        self.assertLess(west.bounds[2], 10)

    def test_north_and_south_clips_allow_one_cell_of_rounding(self):
        scene = self.scene(box(-10, 2000, 40, 2020))
        south, north = (14, 8192, 8191), (14, 8192, 8190)
        latitude, longitude = tile_geography(np.array([[1000, 0]]), 4096, south)
        scene.lat, scene.lon = latitude[0], longitude[0]
        scene.metres = metres_at(scene.lat)
        vectors = scene.road_terrain.vectors
        vectors[north] = vectors.pop((14, 8193, 8191))
        scene.features.clear()
        for tile, shape in (
            (south, box(980, -10, 1020, 40)),
            (north, box(980, 4056, 1020.5, 4106)),
        ):
            vectors[tile]["building"]["features"][0]["geometry"] = mapping(shape)
            scene.features.extend(
                scene.metric_features({"tile": tile}, ("building",), vectors[tile])
            )
        [roof] = scene.buildings_in(box(-2, -2, 2, 2))
        self.assertTrue(roof.covers(box(-10, -20, 10, 20)))
