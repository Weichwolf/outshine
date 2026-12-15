import unittest
from types import SimpleNamespace

import numpy as np
from outshine.geometry.mesh_buffers import SurfaceDraw
from outshine.materials.pavement_rain import (
    PAVEMENT_DRY,
    rain_surfaces,
    wet_pavement_roughness,
)
from outshine.terrain.forest_roadside import OCHRE_PAVEMENT_MARGIN, PAVEMENT_MARGIN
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
                for draw in rain_surfaces([SurfaceDraw(material, *road)], local, rain):
                    if draw.pavement == PAVEMENT_DRY:
                        dry += area(draw.vertices, draw.faces)
                    else:
                        wet += area(draw.vertices, draw.faces)
                        self.assertLess(draw.pavement[0], 0.6)
                self.assertAlmostEqual(dry, 40)
                self.assertAlmostEqual(wet, 60)

    def test_setback_roof_shelters_the_entire_passage(self):
        walk = plane(0, 10, 0, 0)
        local = {
            "roof coping": plane(0, 0.2, 13.1, 13.1),
            "roof terrace": plane(0.2, 3, 12, 12),
            "roof": plane(3, 6, 15, 15),
            "roof tile #8b513d": plane(6, 9, 15, 15),
        }
        rain = SimpleNamespace(rain_mm_h=8.0)
        batches = rain_surfaces([SurfaceDraw("sidewalk", *walk)], local, rain)
        dry = sum(
            area(draw.vertices, draw.faces)
            for draw in batches
            if draw.pavement == PAVEMENT_DRY
        )
        self.assertAlmostEqual(dry, 90)

    def test_touching_deck_is_shelter_only_above_the_separation(self):
        road = plane(0, 10, 0, 0)
        deck = plane(0, 10, 0, 0.08)
        local = {"road": road, "bridge deck": deck}
        rain = SimpleNamespace(rain_mm_h=8.0)
        batches = rain_surfaces([SurfaceDraw("road", *road)], local, rain)
        dry = sum(
            area(draw.vertices, draw.faces)
            for draw in batches
            if draw.pavement == PAVEMENT_DRY
        )
        self.assertAlmostEqual(dry, 50)

    def test_concrete_canopy_shelters_landing_and_matching_finishes_respond_alike(self):
        finish = plane(0, 10, 0, 0)
        canopy = plane(2, 6, 3, 3)
        rain = SimpleNamespace(rain_mm_h=8.0)
        exposed_responses = {}
        for name in ("road", "sidewalk", "paving", "bridge deck"):
            local = {name: finish, "bridge structural concrete": canopy}
            dry, exposed = sorted(
                rain_surfaces([SurfaceDraw(name, *finish)], local, rain),
                key=lambda draw: draw.pavement[1],
            )
            self.assertEqual(dry.material, name)
            self.assertEqual(dry.pavement, PAVEMENT_DRY)
            self.assertAlmostEqual(area(dry.vertices, dry.faces), 40)
            self.assertGreater(exposed.pavement[1], 0.95)
            exposed_responses[name] = exposed.pavement[0], wet_pavement_roughness(name)
        self.assertLess(exposed_responses["road"][0], exposed_responses["sidewalk"][0])
        self.assertLess(exposed_responses["road"][1], exposed_responses["sidewalk"][1])
        self.assertEqual(
            len(set(exposed_responses.values())), len(exposed_responses)
        )

    def test_without_rain_the_original_geometry_is_passed_through(self):
        road = plane(0, 10, 0, 0)
        [draw] = rain_surfaces([SurfaceDraw("road", *road)], {}, None)
        self.assertIs(draw.vertices, road[0])
        self.assertIs(draw.faces, road[1])
        self.assertEqual(draw.pavement, PAVEMENT_DRY)

    def test_shelter_preserves_pavement_blend_and_normals_across_the_cut(self):
        vertices, faces = plane(0, 10, 1, 2)
        contact = vertices[:, 1] / 10
        grain = vertices[:, 0] / 10
        normals = np.column_stack((grain, contact, 1 - grain))
        local = {"bridge structural concrete": plane(2, 6, 3, 3)}
        rain = SimpleNamespace(rain_mm_h=8.0)
        for name, blend in (
            ("sidewalk", contact),
            (OCHRE_PAVEMENT_MARGIN, np.column_stack((contact, grain))),
        ):
            surface = SurfaceDraw(name, vertices, faces, blend, normals=normals)
            draws = list(rain_surfaces([surface], local, rain))
            self.assertEqual(len(draws), 2)
            self.assertNotEqual(draws[0].pavement, draws[1].pavement)
            for draw in draws:
                x, y, z = draw.vertices.T
                np.testing.assert_allclose(z, 1 + x / 10)
                expected = y / 10 if blend.ndim == 1 else np.column_stack((y, x)) / 10
                np.testing.assert_allclose(draw.blend, expected, atol=1e-12)
                np.testing.assert_allclose(
                    draw.normals, np.column_stack((x / 10, y / 10, 1 - x / 10)),
                    atol=1e-12,
                )
