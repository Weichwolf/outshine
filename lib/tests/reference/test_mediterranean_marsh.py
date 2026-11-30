from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from outshine.vegetation.mediterranean_marsh import FRESH_BLADES, MediterraneanMarsh
from outshine.vegetation.plant_sites import scatter_mesh
from shapely import Point, box


class MediterraneanMarshTest(TestCase):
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
            landscape = marsh.landscape(2083)
        self.assertGreater(amount[0], amount[1])
        self.assertGreater(amount[1], 0)
        np.testing.assert_array_equal(amount[2:], 0)
        self.assertNotIn("road", landscape.materials)
        self.assertNotIn("water", landscape.materials)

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
