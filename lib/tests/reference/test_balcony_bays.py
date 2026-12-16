import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.balconies import BalconyPlan
from outshine.architecture.buildings.balcony_bays import (
    balcony_blind,
    balcony_shade,
    door_opening,
    privacy_screen,
)
from outshine.architecture.buildings.facade import draw_facade
from outshine.architecture.buildings.facade_layout import (
    LANDSCAPE,
    STANDARD,
    FacadeView,
)
from outshine.architecture.buildings.facade_site import FacadeSite, facade_site
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.glazing import WINDOW_GLAZING
from outshine.vegetation.trough_plants import trough_plants
from outshine.world.view import support_height


class BalconyBays(unittest.TestCase):
    footprint = shapely.box(0, 0, 17, 15)

    def facade(
        self,
        *obstacles,
        entrance=None,
        windows=STANDARD,
        eye=(6, -8),
        planting=None,
        latitude=None,
        seed=16,
    ):
        mesh = MeshBuffers()
        site = FacadeSite(
            shapely.STRtree([self.footprint, *obstacles]),
            seed,
            entrance,
            planting,
            latitude,
        )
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
            facade_site=site,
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
        bars = np.asarray(middle["frame"][0])
        for centre in (5.1, 15.3):
            self.assertGreater(np.min(abs(bars[:, 0] - centre)), 1.52)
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
            points = points[points[:, 2] < 6.6]  # Lower privacy fins only.
            for centre, side in ((5.1, 1), (15.3, -1)):
                fins = points[abs(points[:, 0] - centre) < 1.52]
                offset = side * (fins[:, 0] - centre)
                self.assertGreater(offset.min(), 1.05)
                self.assertLess(offset.max(), 1.52 - 0.10)
                self.assertLess(fins[:, 1].max(), 0)
                self.assertGreater(fins[:, 1].min(), -1.10)
                np.testing.assert_allclose(np.unique(fins[:, 2]), [3.4, 6.6 - 0.16])

    def test_top_shade_bears_on_both_arms_and_clears_door_and_roof(self):
        for eye in ((6, -8), (6, -71)):
            mesh = self.facade(eye=eye)
            timber = np.asarray(mesh["timber louvre"][0])
            iron = np.asarray(mesh["painted iron"][0])
            boards = timber[(timber[:, 0] < 8) & (timber[:, 2] > 6.6)]
            arms = iron[(iron[:, 0] < 8) & (iron[:, 2] > 6.6 + 1.11)]
            self.assertGreater(arms[:, 2].min(), 6.6 + 2.35)
            self.assertLess(boards[:, 2].max(), 9.8 - 0.15)
            self.assertAlmostEqual(arms[:, 2].max(), boards[:, 2].min())
            self.assertEqual(len(np.unique(arms[:, 0])), 4)
            # Each board spans both supports and leaves an open slot for light.
            edges = np.unique(boards[:, 1])
            self.assertGreater(len(edges), 2)
            for depth in edges:
                span = boards[boards[:, 1] == depth, 0]
                self.assertGreater(arms[:, 0].min(), span.min())
                self.assertLess(arms[:, 0].max(), span.max())
            self.assertLess(arms[:, 0].min(), 5.1)
            self.assertGreater(arms[:, 0].max(), 5.1)
            self.assertAlmostEqual(arms[:, 1].max(), 0)
            self.assertGreater(boards[:, 1].min(), arms[:, 1].min())
            self.assertLess(boards[:, 1].max(), arms[:, 1].max())

    def test_shade_intercepts_high_sun_but_admits_low_sun(self):
        opening = shapely.box(*door_opening(0, 3.2))
        shade = balcony_shade(BalconyPlan(3.04), 3.2)

        def shadow_fraction(elevation):
            projected = []
            for _, points, faces in shade:
                xy = points[:, :2].copy()
                xy[:, 1] -= points[:, 2] * np.tan(np.deg2rad(elevation))
                triangles = shapely.polygons(xy[faces])
                projected.extend(triangles[shapely.area(triangles) > 1e-10])
            return (
                shapely.union_all(projected).intersection(opening).area / opening.area
            )

        self.assertLess(shadow_fraction(15), 0.1)
        self.assertGreater(shadow_fraction(60), 0.5)

    def test_blind_hangs_from_soffit_outside_the_walking_area(self):
        plan = BalconyPlan(3.04)
        case, cloth, stripe, bar = (
            points for _, points, _ in balcony_blind(plan, 3.2, 1, "pine canvas")
        )
        spans = np.vstack(
            [
                np.sort(piece[:, 0].reshape(-1, 4))[:, [0, -1]]
                for piece in (cloth, stripe)
            ]
        )
        spans = spans[spans[:, 0].argsort()]
        np.testing.assert_allclose(spans[1:, 0], spans[:-1, 1])
        self.assertAlmostEqual(case[:, 1].max(), 3.2 - plan.slab_m)
        self.assertAlmostEqual(cloth[:, 1].max(), case[:, 1].min())
        self.assertAlmostEqual(cloth[:, 1].min(), bar[:, 1].max())
        self.assertGreater(bar[:, 1].min(), plan.guard_height_m)
        self.assertGreater(bar[:, 2].min(), plan.depth_m - plan.guard_m)
        self.assertLess(case[:, 2].max(), plan.depth_m)
        for side in (-1, 1):
            fins, _ = privacy_screen(plan, 3.2, side)
            self.assertLess(abs(case[:, 0]).max(), abs(fins[:, 0]).min())
        self.assertEqual(len(balcony_blind(plan, 3.2, 0, "pine canvas")), 1)
        self.assertFalse(balcony_blind(plan, 2.3, 1, "pine canvas"))

    def test_south_facing_stack_only_shades_exposed_covered_decks(self):
        mesh = self.facade(latitude=50)
        canvas = np.asarray(mesh["awning canvas"][0])
        self.assertLess(canvas[canvas[:, 1] < 0, 2].max(), 6.6)
        shaded = self.facade(latitude=-50)
        if "awning canvas" in shaded:
            self.assertTrue((np.asarray(shaded["awning canvas"][0])[:, 1] > 0).all())

    def test_low_headroom_omits_shade(self):
        self.assertFalse(balcony_shade(BalconyPlan(3), 2.65))

    def test_planting_stays_with_the_apartment_and_inside_the_guard(self):
        mesh = self.facade(planting=trough_plants)
        moved = self.facade(eye=(10, -12), planting=trough_plants)
        for material in ("potting soil", "grass blades"):
            np.testing.assert_allclose(mesh[material][0], moved[material][0])
        soil = np.asarray(mesh["potting soil"][0])
        self.assertGreater(soil[:, 1].min(), -1.15)
        self.assertLess(soil[:, 1].max(), -0.80)
        self.assertNotIn(
            "potting soil", self.facade(planting=trough_plants, eye=(6, -140))
        )

    def test_parapet_boxes_bear_on_guard_and_stay_inside_slab(self):
        mesh = self.facade(planting=trough_plants, windows=LANDSCAPE)
        moved = self.facade(eye=(10, -12), planting=trough_plants, windows=LANDSCAPE)
        np.testing.assert_allclose(mesh["potting soil"][0], moved["potting soil"][0])
        boxes = np.asarray(mesh["painted iron"][0]).reshape(-1, 8, 3)
        self.assertAlmostEqual(boxes[:, :, 1].min(), -1.2)
        self.assertLessEqual(boxes[:, :, 1].max(), -0.95)
        bases = boxes[np.ptp(boxes[:, :, 0], axis=1) > 1.0]
        for box in bases:
            left, front, z = box.min(axis=0)
            for x in (left, box[:, 0].max()):
                hits = support_height(mesh["wall"], (x, front + 0.05))
                self.assertTrue(np.isclose(hits, z).any())
        self.assertEqual(len(bases), len(mesh["potting soil"][0]) // 8)
        self.assertGreater(len(bases), 0)

    def test_blades_emerge_inside_the_rim_in_every_planting_pattern(self):
        for seed in range(16):
            _, points, faces = next(trough_plants(seed))
            corners = points[faces]
            start = corners.reshape(-1, 3)
            end = corners[:, [1, 2, 0]].reshape(-1, 3)
            crosses = (start[:, 2] < 0.02) & (end[:, 2] > 0.02)
            self.assertTrue(crosses.any())
            a = start[crosses]
            run = end[crosses] - a
            rim = a + run * ((0.02 - a[:, 2]) / run[:, 2])[:, None]
            self.assertTrue(np.all(abs(rim[:, :2]) < [0.50, 0.10]))
            self.assertLess(points[:, 2].min(), 0)

    def test_trailing_stems_cross_above_rail_then_hang_outside(self):
        seen = False
        for seed in range(16):
            for material, points, faces in trough_plants(seed):
                if material != "foliage":
                    continue
                seen = True
                tris = points[faces]
                # Local Y points outwards from soil centre. Rail starts at
                # 120 mm and the slab ends at 195 mm. Rim is 20 mm above soil.
                below = tris[:, :, 2].min(axis=1) < 0.02
                inside = tris[:, :, 1].max(axis=1) < 0.10
                outside = tris[:, :, 1].min(axis=1) > 0.195
                self.assertTrue(np.all(inside | outside | ~below))
                self.assertLess(tris[inside, :, 2].min(), 0)
                self.assertLess(tris[outside, :, 2].min(), -0.2)
                self.assertGreater(points[:, 2].min(), -1.08)
        self.assertTrue(seen)

    def test_narrow_deck_preserves_full_door_width(self):
        self.assertIsNone(privacy_screen(BalconyPlan(2.4), 3.2, 1))

    def test_solid_front_keeps_one_unobstructed_finish_across_detail_levels(self):
        for seed, finish in ((16, "timber louvre #"), (20, "green enamel #")):
            views = []
            for distance in (8, 80):
                mesh = self.facade(windows=LANDSCAPE, seed=seed, eye=(6, -distance))
                (name,) = [key for key in mesh if key.startswith(finish)]
                points, faces = map(np.asarray, mesh[name])
                self.assertGreaterEqual(points[:, 1].min(), -1.2)
                projected = shapely.union_all(
                    shapely.polygons(points[faces][:, :, [0, 2]])
                )
                wall, triangles = map(np.asarray, mesh["wall"])
                spans = wall[triangles]
                front = spans[np.isclose(spans[:, :, 1], -1.2).all(axis=1)]
                border = shapely.union_all(shapely.polygons(front[:, :, [0, 2]]))
                self.assertAlmostEqual(projected.intersection(border).area, 0)
                views.append((name, projected, len(faces)))
            near, far = views
            self.assertEqual(near[0], far[0])
            self.assertGreater(near[2], far[2])
            self.assertGreater(near[1].area / far[1].area, 0.9)
            self.assertAlmostEqual(near[1].difference(far[1]).area, 0)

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
            windows=STANDARD,
        )
        buildings = shapely.STRtree([self.footprint])
        tags = {"id": 17, "building": "apartments"}
        self.assertIsNotNone(facade_site(form, tags, buildings))
        for change in (
            {"balcony": "no"},
            {"building": "warehouse"},
            {"historic": "yes"},
        ):
            self.assertIsNone(facade_site(form, tags | change, buildings))
