"""Street-level dining fits the available frontage and circulation space."""

import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import building_walls
from outshine.architecture.buildings.entrances import (
    APPROACH_WIDTH_M,
    STREET_STOREY_M,
    Frontage,
)
from outshine.architecture.buildings.facade_layout import (
    MIN_UPPER_STOREY_M,
    FacadeView,
    WindowProportions,
)
from outshine.architecture.buildings.facade_site import FacadeSite
from outshine.architecture.buildings.interiors.dining import DiningPendant
from outshine.architecture.buildings.storefront import DISPLAY_SILL_M, draw_storefront
from outshine.architecture.buildings.street_facade import (
    draw_street_storey,
    street_openings,
)
from outshine.architecture.site_plan import ArchitecturePlan
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.glazing import WINDOW_GLAZING
from outshine.materials.palette import (
    PENDANT_DIFFUSER,
    surface_emission,
    surface_properties,
)
from outshine.terrain.wall_ground import GROUND_GAP_M
from outshine.world.architecture_lights import architecture_spotlights


def frontage(use):
    return Frontage(0, 8.5, 0, shapely.box(7, -2, 10, 0), False, public_use=use)


def storey(depth, use, lights=None, *, seed=0):
    mesh = MeshBuffers()
    draw_street_storey(
        mesh,
        np.array([0.0, 0]),
        np.array([17.0, 0]),
        0,
        STREET_STOREY_M,
        "wall",
        FacadeView((8, -6)),
        None,
        frontage(use),
        facade_site=FacadeSite(shapely.STRtree([]), seed),
        footprint=shapely.box(0, 0, 17, depth),
        lights=lights,
    )
    mesh.pack()
    return mesh


def finish_points(mesh, base):
    return np.vstack(
        [
            vertices
            for name, (vertices, _) in mesh.items()
            if name.startswith(base + " #")
        ]
    )


class DiningTests(unittest.TestCase):
    def test_each_table_has_a_downlight_below_its_diffuser(self):
        fixtures = []
        mesh = storey(9, "cafe", fixtures)
        pendants = tuple(item for item in fixtures if isinstance(item, DiningPendant))
        plan = ArchitecturePlan(dining_pendants=pendants)
        frame = SimpleNamespace(lat=47, lon=10, metres=(75000, 111000), datum=400)
        lights = architecture_spotlights(frame, plan, exterior_level=0)
        self.assertEqual(len(lights), 4)
        self.assertGreater(min(surface_emission(PENDANT_DIFFUSER)), 0)
        diffusers = mesh[PENDANT_DIFFUSER][0].reshape(-1, 8, 3)
        tables = mesh["interior joinery"][0].reshape(-1, 8, 3)
        tables = tables[tables[:, :, 1].max(axis=1) < 1.5]
        for light, diffuser, table in zip(lights, diffusers, tables, strict=True):
            np.testing.assert_allclose(light.direction, (0, 0, -1), atol=1e-10)
            np.testing.assert_allclose(
                diffuser[:, :2].mean(axis=0), table[:, :2].mean(axis=0)
            )
            xy = [
                (light.longitude - frame.lon) * frame.metres[0],
                (light.latitude - frame.lat) * frame.metres[1],
            ]
            np.testing.assert_allclose(xy, table[:, :2].mean(axis=0), atol=1e-6)
            z = light.elevation_m - frame.datum
            self.assertLess(z, diffuser[:, 2].min())
            self.assertLess(z - table[:, 2].max(), light.reach_m)
        for depth, use in [(1.9, "cafe"), (9, "shop")]:
            fixtures.clear()
            self.assertNotIn(PENDANT_DIFFUSER, storey(depth, use, fixtures))
            self.assertFalse(any(isinstance(item, DiningPendant) for item in fixtures))

    def test_high_windows_share_the_room_but_never_cross_an_upper_floor(self):
        def glazing(height, obstacle=None):
            mesh = MeshBuffers()
            building_walls(
                mesh,
                shapely.Polygon([(0, 0), (17, 0), (17, 10), (0, 10)]),
                0,
                height,
                FacadeView((8, -6)),
                (),
                grounded=True,
                wall="wall",
                front=replace(frontage("cafe"), low=True, sill=0),
                blocked_openings=lambda a, b: obstacle if a[1] == b[1] == 0 else None,
            )
            mesh.pack()
            vertices, faces = mesh[WINDOW_GLAZING]
            panes = vertices[faces]
            return panes[
                (panes[:, :, 1].max(axis=1) < 0.2) & (panes[:, :, 2].min(axis=1) < 1)
            ]

        single = glazing(5.1)
        self.assertGreater(single[:, :, 2].max(), 4)
        blocked = glazing(5.1, shapely.box(0, 3, 8, 5))
        self.assertLess(blocked[blocked[:, :, 0].max(axis=1) < 8, :, 2].max(), 3)
        self.assertGreater(blocked[:, :, 2].max(), 4)
        stacked = glazing(STREET_STOREY_M + MIN_UPPER_STOREY_M)
        self.assertLess(stacked[:, :, 2].max(), STREET_STOREY_M)

    def test_window_seating_leaves_the_entrance_and_back_aisle_clear(self):
        mesh = storey(9, "cafe")
        wood = mesh["timber louvre"][0]
        door = mesh["entrance door"][0]
        self.assertGreater(np.min(abs(wood[:, 0] - 8.5)), np.max(abs(door[:, 0] - 8.5)))
        counter, faces = mesh["balustrade limestone"]
        spans = counter[faces, 0]
        self.assertTrue(
            np.all(
                (spans.max(axis=1) <= door[:, 0].min())
                | (spans.min(axis=1) >= door[:, 0].max())
            )
        )
        tables = mesh["interior joinery"][0]
        tables = tables[tables[:, 1] < counter[:, 1].min()]
        self.assertGreaterEqual(counter[:, 1].min() - tables[:, 1].max(), 0.95)
        shallow = storey(2.5, "cafe")
        self.assertTrue((shallow["timber louvre"][0][:, 1] > 0).any())
        self.assertNotIn("balustrade limestone", shallow)
        self.assertFalse((storey(1.9, "cafe")["timber louvre"][0][:, 1] > 0).any())
        shop = storey(9, "shop")
        self.assertNotIn("balustrade limestone", shop)
        self.assertNotIn(PENDANT_DIFFUSER, shop)

    def test_product_displays_leave_the_door_and_rear_aisle_open(self):
        for use, product in (
            ("shop", "pine canvas"),
            ("grocery", "kraft carton"),
            ("pharmacy", "ivory enamel"),
        ):
            with self.subTest(use=use):
                mesh = storey(1.9, use)
                goods = mesh[product][0]
                goods = goods[goods[:, 1] > 0.15]
                self.assertGreater(len(goods), 0)
                self.assertGreater(goods[:, 2].min(), 0.32)
                self.assertLess(goods[:, 2].max(), 2.24)
                bases = mesh["interior joinery"][0]
                self.assertGreater(bases[:, 1].min(), 0.135)
                self.assertGreaterEqual(1.65 - bases[:, 1].max(), 0.95)
                self.assertGreater(np.abs(bases[:, 0] - 8.5).min(), 1.025)
                self.assertIn(WINDOW_GLAZING, mesh)
                self.assertNotIn("linen curtain", mesh)

    def test_shallow_shop_does_not_put_goods_outside_a_room(self):
        for use in ("shop", "grocery", "pharmacy"):
            mesh = storey(1.3, use)
            self.assertNotIn("interior joinery", mesh)
            self.assertNotIn("kraft carton", mesh)

    def test_projecting_pier_moves_restaurant_sign_to_clear_side(self):
        mesh = MeshBuffers()
        draw_street_storey(
            mesh,
            np.array([0.0, 0]),
            np.array([17.0, 0]),
            0,
            STREET_STOREY_M,
            "wall",
            FacadeView((8, -6)),
            None,
            frontage("restaurant"),
            windows=WindowProportions(pier_spacing=3),
        )
        mesh.pack()
        piers = mesh["street trim"][0]
        self.assertTrue(np.any((piers[:, 0] > 10) & (piers[:, 0] < 10.4)))
        self.assertLess(mesh["ivory enamel"][0][:, 0].max(), 8.5)
        tiles = finish_points(mesh, "ivory enamel")
        self.assertLess(tiles[:, 0].max(), 8.5)

    def test_cladding_profiles_follow_use_and_building_identity(self):
        restaurant = storey(9, "restaurant")
        pharmacy = storey(9, "pharmacy")
        tiles = finish_points(restaurant, "ivory enamel")
        panels = finish_points(pharmacy, "ivory enamel")
        self.assertGreater(len(np.unique(tiles[:, 2])), len(np.unique(panels[:, 2])))
        for material in (tiles, panels):
            self.assertGreater(np.min(abs(material[:, 0] - 8.5)), APPROACH_WIDTH_M / 2)
            self.assertAlmostEqual(material[:, 1].min(), -0.065)
        for use in ("restaurant", "shop", "pharmacy"):
            finishes = set()
            for seed in (0, 1, 2):
                mesh = storey(9, use, seed=seed)
                (name,) = [n for n in mesh if n.startswith("green enamel #")]
                finishes.add(surface_properties(name)[1])
                self.assertAlmostEqual(mesh[name][0][:, 1].min(), -0.105)
            self.assertEqual(len(finishes), 3)

        def battens(seed):
            wood = storey(9, "shop", seed=seed)["timber louvre"][0]
            return wood[wood[:, 1] < 0]

        np.testing.assert_array_equal(battens(16), battens(16))
        self.assertGreater(len(battens(0)), len(battens(32)))

    def test_dining_sign_keeps_the_landing_clear(self):
        for use in ("beer", "restaurant", "cafe", "fast_food"):
            mesh = storey(9, use)
            enamel = mesh["ivory enamel"][0]
            symbol = enamel[enamel[:, 1] < -0.1]
            self.assertGreater(len(symbol), 0, use)
            self.assertGreater(np.min(abs(symbol[:, 0] - 8.5)), APPROACH_WIDTH_M / 2)

    def test_paved_threshold_and_raised_jamb_leave_room_for_the_shop_sign(self):
        entry = replace(frontage("restaurant"), sill=0.0)
        door = (7.825, 0, 9.175, 2.24)
        for height, framed in ((GROUND_GAP_M, True), (0.3, False)):
            with self.subTest(obstruction=height):
                wall = shapely.box(6, 0, 11, 3).difference(
                    shapely.box(door[2], 0, door[2] + 0.1, height)
                )
                mesh = MeshBuffers()
                draw_storefront(
                    mesh,
                    entry,
                    [(door, "entrance door", True)],
                    wall,
                    np.zeros(2),
                    np.array([1, 0]),
                    np.array([0, -1]),
                    0,
                )
                mesh.pack()
                symbol = mesh["ivory enamel"][0]
                self.assertGreater(
                    symbol[:, 0].min(), entry.station + APPROACH_WIDTH_M / 2
                )
                enamel = finish_points(mesh, "green enamel")
                surround = enamel[
                    np.abs(enamel[:, 0] - entry.station) < APPROACH_WIDTH_M / 2
                ]
                self.assertEqual(bool(len(surround)), framed)
                if framed:
                    self.assertGreaterEqual(surround[:, 2].min(), height)

    def test_sign_faces_the_display_side_when_both_panels_fit(self):
        for side in (-1, 1):
            with self.subTest(side=side):
                near, far = sorted((8.5 + side * 2.5, 8.5 + side * 5.5))
                openings = [
                    ((7.825, 0, 9.175, 2.24), "entrance door", True),
                    ((near, DISPLAY_SILL_M, far, 2.63), "glass", True),
                ]
                mesh = MeshBuffers()
                draw_storefront(
                    mesh,
                    frontage("shop"),
                    openings,
                    shapely.box(0, 0, 17, 3),
                    np.zeros(2),
                    np.array([1, 0]),
                    np.array([0, -1]),
                    0,
                )
                mesh.pack()
                symbol = mesh["ivory enamel"][0]
                self.assertGreater(
                    np.min((symbol[:, 0] - 8.5) * side), APPROACH_WIDTH_M / 2
                )

    def test_portal_respects_windows_and_obstructed_wall(self):
        openings = [
            ((7.825, 0, 9.175, 2.24), "entrance door", True),
            ((9.65, 0.4, 12, 2.6), "glass", True),
        ]

        def portal(start):
            mesh = MeshBuffers()
            draw_storefront(
                mesh,
                frontage("cafe"),
                openings,
                shapely.box(start, 0, 17, 3),
                np.zeros(2),
                np.array([1, 0]),
                np.array([0, -1]),
                0,
            )
            mesh.pack()
            return mesh

        self.assertLess(portal(0)["ivory enamel"][0][:, 0].max(), 8.5)
        tight = portal(7.3)
        self.assertGreater(len(finish_points(tight, "green enamel")), 0)
        self.assertNotIn("timber louvre", tight)
        self.assertNotIn("ivory enamel", tight)

    def test_only_the_entrance_room_gets_coffee_equipment(self):
        mesh = storey(9, "cafe")
        counters = mesh["balustrade limestone"][0]
        steel = mesh["stainless steel"][0]
        equipment = steel[steel[:, 1] > 1]
        door = mesh["entrance door"][0][:, 0].mean()
        self.assertLess(counters[:, 0].min(), door)
        self.assertGreater(counters[:, 0].max(), door)
        self.assertTrue(len(equipment))
        self.assertTrue(
            np.all(equipment[:, 0] < door) or np.all(equipment[:, 0] > door)
        )

    def test_restaurant_only_opens_the_bays_near_its_door(self):
        def glass(use):
            return [
                rect
                for rect, material, _ in street_openings(
                    34, STREET_STOREY_M, [2] * 10, frontage(use), 0
                )
                if material == "glass"
            ]

        residential, restaurant = glass(None), glass("restaurant")
        self.assertEqual(residential[-1], restaurant[-1])
        self.assertLess(restaurant[1][1], residential[1][1])
        self.assertGreater(restaurant[1][2], residential[1][2])
