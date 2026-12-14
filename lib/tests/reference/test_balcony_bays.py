import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.balcony_bays import BalconySite, balcony_site
from outshine.architecture.buildings.facade import (
    LANDSCAPE,
    STANDARD,
    FacadeView,
    draw_facade,
)
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.palette import WINDOW_GLAZING


class BalconyBays(unittest.TestCase):
    footprint = shapely.box(0, 0, 17, 15)

    def facade(self, *obstacles, entrance=None, windows=STANDARD, eye=(6, -8)):
        mesh = MeshBuffers()
        site = BalconySite(shapely.STRtree([self.footprint, *obstacles]), 16, entrance)
        draw_facade(
            mesh,
            np.zeros(2),
            np.array([17, 0]),
            3.4,
            9.8,
            FacadeView(eye),
            grounded=False,
            bays=True,
            room_footprint=self.footprint,
            balcony_site=site,
            windows=windows,
        )
        return mesh

    def test_guarded_decks_meet_glazed_doors_and_room_floors(self):
        mesh = self.facade()
        glazing = np.asarray(mesh[WINDOW_GLAZING][0]).reshape(-1, 4, 3)
        doors = glazing[np.isclose(glazing[:, :, 0].mean(axis=1), 5.1)]
        self.assertEqual(len(doors), 2)
        floors = np.asarray(mesh["interior floor"][0])
        trim = np.asarray(mesh["street trim"][0])
        guards = np.asarray(mesh["painted iron"][0])
        for door in doors:
            sill = door[:, 2].min()
            self.assertGreater(np.ptp(door[:, 2]), 2)
            self.assertGreater(np.ptp(door[:, 0]), 2)
            self.assertTrue(np.isclose(floors[:, 2], sill).any())
            deck = trim[np.isclose(trim[:, 2], sill - 0.015) & (trim[:, 0] < 8)]
            self.assertAlmostEqual(deck[:, 1].max(), door[0, 1])
            self.assertAlmostEqual(deck[:, 1].min(), -1.2)
            rail = guards[(guards[:, 0] < 8) & (guards[:, 1] < -1.1)]
            self.assertTrue(np.isclose(rail[:, 2], sill - 0.015 + 1.1).any())

    def test_balcony_curtains_keep_one_leaf_clear(self):
        mesh = self.facade()
        cloth = np.asarray(mesh["linen curtain"][0])
        glazing = np.asarray(mesh[WINDOW_GLAZING][0]).reshape(-1, 4, 3)
        covered = 0
        for door in glazing:
            if np.ptp(door[:, 2]) < 2:
                continue
            left, right = door[:, 0].min(), door[:, 0].max()
            sill = door[:, 2].min()
            panel = cloth[
                (cloth[:, 0] >= left)
                & (cloth[:, 0] <= right)
                & (cloth[:, 2] >= sill)
                & (cloth[:, 2] < sill + 3.2)
            ]
            if not len(panel):
                continue
            covered += 1
            centre = (left + right) / 2
            self.assertTrue(
                (panel[:, 0] < centre).all() or (panel[:, 0] > centre).all()
            )
            self.assertGreater(panel[:, 1].min(), door[:, 1].max())
            self.assertGreater(panel[:, 2].min(), sill)
            self.assertGreater(panel[:, 2].max(), door[:, 2].max())
        self.assertGreater(covered, 0)

    def test_stack_keeps_deck_extents_and_guard_coverage_past_window_detail(self):
        def trim_points(mesh):
            vertices, faces = map(np.asarray, mesh["street trim"])
            return vertices[np.unique(faces)]

        def front_area(mesh):
            points, faces = map(np.asarray, mesh["painted iron"])
            triangles = points[faces]
            front = triangles[(triangles[:, :, 1] < -1.1).all(axis=1)]
            return shapely.union_all(shapely.polygons(front[:, :, [0, 2]])).area

        near = self.facade(eye=(6, -69))
        middle = self.facade(eye=(6, -71))
        self.assertNotIn("interior floor", middle)
        self.assertNotIn("frame", middle)
        self.assertLess(len(middle["painted iron"][1]), len(near["painted iron"][1]))
        self.assertAlmostEqual(front_area(middle) / front_area(near), 1, delta=0.05)
        for windows in STANDARD, LANDSCAPE:
            near = self.facade(eye=(6, -69), windows=windows)
            deck = trim_points(near)
            for eye in ((6, -71), (140, -2)):
                distant = self.facade(eye=eye, windows=windows)
                plates = trim_points(distant)
                np.testing.assert_allclose(plates.min(axis=0), deck.min(axis=0))
                np.testing.assert_allclose(plates.max(axis=0), deck.max(axis=0))
            self.assertNotIn("street trim", self.facade(eye=(6, -800), windows=windows))

    def test_screens_span_only_covered_decks_and_clear_the_door_and_guard(self):
        for windows in STANDARD, LANDSCAPE:
            mesh = self.facade(windows=windows)
            points = np.asarray(mesh["timber louvre"][0])
            for centre, side in ((5.1, 1), (15.3, -1)):
                fins = points[abs(points[:, 0] - centre) < 1.52]
                offset = side * (fins[:, 0] - centre)
                self.assertGreater(offset.min(), 1.05)
                self.assertLess(offset.max(), 1.52 - 0.10)
                self.assertLess(fins[:, 1].max(), 0)
                self.assertGreater(fins[:, 1].min(), -1.10)
                np.testing.assert_allclose(np.unique(fins[:, 2]), [3.4, 6.6 - 0.16])

    def test_narrow_deck_preserves_full_door_width(self):
        from outshine.architecture.buildings.balconies import BalconyPlan
        from outshine.architecture.buildings.balcony_bays import privacy_screen

        self.assertIsNone(privacy_screen(BalconyPlan(2.4), 3.2, 1))

    def test_horizontal_bays_keep_a_solid_guard_instead_of_pickets(self):
        mesh = self.facade(windows=LANDSCAPE)
        self.assertNotIn("painted iron", mesh)
        wall = np.asarray(mesh["wall"][0])
        front = wall[np.isclose(wall[:, 1], -1.2)]
        self.assertAlmostEqual(front[:, 2].max(), 6.6 + 1.1)

    def test_opposite_building_and_entrance_can_rule_out_separate_stacks(self):
        opposite = shapely.box(3, -8, 7, -1.8)
        mesh = self.facade(opposite, entrance=15.3)
        self.assertNotIn("street trim", mesh)
        self.assertIn("window sill", mesh)

    def test_use_and_explicit_exclusions(self):
        form = SimpleNamespace(
            top=12,
            bottom=0,
            minimum_height=0,
            passages=(),
            station=None,
            polygon=self.footprint,
        )
        buildings = shapely.STRtree([self.footprint])
        tags = {"id": 17, "building": "apartments"}
        self.assertIsNotNone(balcony_site(form, tags, buildings))
        for change in (
            {"balcony": "no"},
            {"building": "warehouse"},
            {"historic": "yes"},
        ):
            self.assertIsNone(balcony_site(form, tags | change, buildings))
