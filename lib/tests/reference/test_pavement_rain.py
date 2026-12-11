import unittest
from types import SimpleNamespace

import numpy as np
from outshine.materials.pavement_rain import (
    PAVEMENT_DRY,
    rain_surfaces,
    wet_pavement_roughness,
)
from outshine.terrain.forest_roadside import PAVEMENT_MARGIN
from outshine.terrain.ground_surface import terrain_triangles


def plane(x0, x1, z0, z1):
    return np.array([(x0, 0, z0), (x1, 0, z1), (x1, 10, z1), (x0, 10, z0)]), np.array(
        [(0, 1, 2, 3)]
    )


def area(vertices, faces):
    triangles = terrain_triangles(faces) if faces.shape[1] == 4 else faces
    a, b, c = vertices[triangles].transpose(1, 0, 2)
    cross = np.cross(b - a, c - a)
    return np.abs(cross[:, 2]).sum() / 2


class PavementRainTest(unittest.TestCase):
    def test_rain_follows_the_shelter_boundary_not_the_road_triangles(self):
        road = plane(0, 10, 0, 0)
        cover = plane(2, 6, 3, 3)
        local = {"road": road, "bridge deck": cover}
        rain = SimpleNamespace(rain_mm_h=8.0)
        for material in ("road", PAVEMENT_MARGIN):
            with self.subTest(material=material):
                wet, dry = 0, 0
                for _, vertices, faces, response in rain_surfaces([(material, *road)], local, rain):
                    if response == PAVEMENT_DRY:
                        dry += area(vertices, faces)
                    else:
                        wet += area(vertices, faces)
                        self.assertLess(response[0], 0.6)
                self.assertAlmostEqual(dry, 40)
                self.assertAlmostEqual(wet, 60)

    def test_touching_deck_is_shelter_only_above_the_separation(self):
        road = plane(0, 10, 0, 0)
        deck = plane(0, 10, 0, 0.08)
        local = {"road": road, "bridge deck": deck}
        rain = SimpleNamespace(rain_mm_h=8.0)
        batches = rain_surfaces([("road", *road)], local, rain)
        dry = sum(
            area(v, f) for _, v, f, response in batches if response == PAVEMENT_DRY
        )
        self.assertAlmostEqual(dry, 50)

    def test_concrete_canopy_shelters_landing_and_matching_finishes_respond_alike(self):
        finish = plane(0, 10, 0, 0)
        canopy = plane(2, 6, 3, 3)
        rain = SimpleNamespace(rain_mm_h=8.0)
        exposed_responses = {}
        for name in ("road", "sidewalk", "paving", "bridge deck"):
            local = {name: finish, "bridge structural concrete": canopy}
            [(material, vertices, faces, dry), (_, _, _, exposed)] = sorted(
                rain_surfaces([(name, *finish)], local, rain),
                key=lambda batch: batch[3][1],
            )
            self.assertEqual(material, name)
            self.assertEqual(dry, PAVEMENT_DRY)
            self.assertAlmostEqual(area(vertices, faces), 40)
            self.assertGreater(exposed[1], 0.95)
            exposed_responses[name] = exposed[0], wet_pavement_roughness(name)
        self.assertLess(exposed_responses["road"][0], exposed_responses["sidewalk"][0])
        self.assertLess(exposed_responses["road"][1], exposed_responses["sidewalk"][1])
        self.assertEqual(
            len(set(exposed_responses.values())), len(exposed_responses)
        )

    def test_without_rain_the_original_geometry_is_passed_through(self):
        road = plane(0, 10, 0, 0)
        [(_, vertices, faces, response)] = rain_surfaces([("road", *road)], {}, None)
        self.assertIs(vertices, road[0])
        self.assertIs(faces, road[1])
        self.assertEqual(response, PAVEMENT_DRY)
