from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from outshine.vegetation.mediterranean_marsh import (
    FRESH_BLADES,
    MediterraneanMarsh,
    marsh_landscape,
)
from outshine.vegetation.plant_sites import scatter_mesh
from outshine.world.regional import regional_marsh_features
from shapely import Point, box


class MediterraneanMarshTest(TestCase):
    def test_regional_polygon_habitat_uses_tile_cores_and_joins_at_the_border(self):
        west = {"kind": "vector", "tile": (14, 0, 0), "url": "west"}
        east = {"kind": "vector", "tile": (14, 1, 0), "url": "east"}
        tags = {"class": "wetland"}
        by_tile = {
            "west": [
                ("landcover", box(-9, -9, 3, 9), tags),
                ("landcover", box(-3, 1, 2, 6), {"class": "farmland"}),
            ],
            "east": [("landcover", box(-3, -9, 9, 9), tags)],
        }
        source = SimpleNamespace(
            receipts=[west],
            lat=43,
            metric_features=lambda receipt, layers, data: iter(by_tile[receipt["url"]]),
        )
        raw = {"landcover": {"features": [{"properties": tags}]}}
        transport = SimpleNamespace(
            receipts=[west, east], nearby={"west": raw, "east": raw}
        )
        bounds = (
            np.array([[-10, 10], [0, -10]]),
            np.array([[0, 10], [10, -10]]),
        )
        with patch("outshine.world.regional.tile_rect", side_effect=bounds):
            features = list(regional_marsh_features(source, transport, 10))
        habitat = MediterraneanMarsh.from_scene(
            source, (), 4, features=features
        ).footprint
        self.assertTrue(habitat.contains(Point(0, 0)))
        self.assertTrue(habitat.contains(Point(1, 3)))
        self.assertFalse(habitat.covers(Point(-1, 3)))

    def test_mapped_wetland_keeps_open_ground_and_respects_stronger_local_evidence(
        self,
    ):
        features = [
            ("landcover", box(-12, -10, 12, 10), {"class": "wetland"}),
            ("landcover", box(-6, -4, -3, 4), {"class": "farmland"}),
            ("landcover", box(6, -4, 9, 4), {"class": "wetland", "subclass": "swamp"}),
        ]
        source = SimpleNamespace(
            lat=43, lon=4, metres=np.array([81500.0, 111132.0]), features=features
        )
        water = SimpleNamespace(footprint=box(3, -3, 5, 3))
        marsh = MediterraneanMarsh.from_scene(source, (water,), 4)
        self.assertTrue(marsh.footprint.contains(Point(-8, 0)))
        points = np.array(
            [
                [-8, 0],
                [-11.5, 0],
                [-12, 0],
                [-4, 0],
                [4, 0],
                [8, 0],
                [13, 0],
            ]
        )
        with patch(
            "outshine.vegetation.mediterranean_marsh.patch_density",
            side_effect=lambda source, points, seed, scale: np.full(len(points), 0.8),
        ):
            amount = marsh.cover_fraction(points, 2083)
            landscape = marsh_landscape(marsh, None, 2083)
        self.assertGreater(amount[0], amount[1])
        self.assertGreater(amount[1], 0)
        np.testing.assert_array_equal(amount[2:], 0)
        self.assertNotIn("road", landscape.materials)
        self.assertNotIn("water", landscape.materials)

    def test_far_cover_tracks_the_same_geographic_grid_across_cameras(self):
        metres = np.array([81000.0, 111132.0])
        anchor = np.array([4.4, 43.48])

        def product(offset):
            lon, lat = anchor + offset / metres
            dx, dy = offset
            tags = {"class": "wetland"}
            local = ("landcover", box(-40 - dx, -60 - dy, 40 - dx, 300 - dy), tags)
            far = ("landcover", box(-40 - dx, -60 - dy, 40 - dx, 1650 - dy), tags)
            crop = (
                "landcover",
                box(-40 - dx, 780 - dy, 40 - dx, 870 - dy),
                {"class": "farmland"},
            )
            source = SimpleNamespace(lat=lat, lon=lon, metres=metres, features=[local])
            marsh = MediterraneanMarsh.from_scene(source, (), 4)
            regional = MediterraneanMarsh.from_scene(
                source, (), 4, features=[far, crop]
            )
            return marsh_landscape(marsh, regional, 2083)

        def sample(grid, point):
            origin = np.array(grid.transform[:2])
            width, height = grid.pixels.shape[1::-1]
            uv = (np.asarray(point) - origin) * grid.transform[2:]
            cell = uv * [width, height] - 0.5
            x, y = np.floor(cell).astype(int)
            fx, fy = cell - [x, y]
            block = grid.pixels[y : y + 2, x : x + 2].astype(float)
            column = block[:, 0] * (1 - fx) + block[:, 1] * fx
            return column[0] * (1 - fy) + column[1] * fy

        first = product(np.zeros(2))
        shift = np.array([7.2, 0])
        second = product(shift)
        self.assertIsNotNone(first.detail)
        self.assertGreater(sample(first, [0, 635])[3], 0)
        self.assertFalse(sample(first, [0, 825]).any())
        for point in ((0, 100), (10, 635), (-12, 1095)):
            np.testing.assert_allclose(
                sample(first, point), sample(second, point - shift)
            )
        np.testing.assert_allclose(
            sample(first.detail, [0, 100]), sample(second.detail, [0, 100] - shift)
        )

    def test_roots_follow_the_solved_ground_and_avoid_the_road_and_water(self):
        source = SimpleNamespace(
            lat=43,
            lon=4,
            metres=np.array([81500.0, 111132.0]),
            features=[("landcover", box(-10, -5, 10, 5), {"class": "wetland"})],
        )
        water = SimpleNamespace(footprint=box(4, -5, 8, 5))
        marsh = MediterraneanMarsh.from_scene(source, (water,), 4)

        def surface(left, right):
            return (
                np.array([(left, -5, 1), (right, -5, 1), (right, 5, 1), (left, 5, 1)]),
                np.array([[0, 1, 2], [0, 2, 3]]),
            )

        surfaces = {"ground": surface(-10, 10), "road": surface(-1, 1)}
        candidates = np.array([[-6, 0], [0, 0], [6, 0], [12, 0]])
        marks = np.tile([0.4, 0.7, 0.0], (4, 1))
        with (
            patch(
                "outshine.vegetation.mediterranean_marsh.tile_sites",
                return_value=iter([(candidates, marks)]),
            ),
            patch(
                "outshine.vegetation.mediterranean_marsh.patch_density",
                side_effect=lambda source, points, seed, scale: np.full(
                    len(points), 0.8
                ),
            ),
            patch(
                "outshine.vegetation.mediterranean_marsh.scatter_mesh",
                wraps=scatter_mesh,
            ) as scatter,
        ):
            batches = list(
                marsh.batches(
                    SimpleNamespace(exclusion=None), surfaces, np.array([0, 0, 2]), 2083
                )
            )
        self.assertEqual([name for name, *_ in batches], [FRESH_BLADES])
        np.testing.assert_allclose(scatter.call_args.args[1], [[-6, 0, 0.992]])
