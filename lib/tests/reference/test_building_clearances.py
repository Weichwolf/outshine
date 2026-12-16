import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.buildings.building_envelope import FLAT_ROOF_DEPTH_M
from outshine.architecture.transport.rail_vehicle import car_footprints
from outshine.architecture.transport.viaducts import Viaduct
from outshine.terrain.ground_surface import at_grade_width, route_area
from outshine.water.water_surface import WaterBody
from outshine.world import mesh
from outshine.world.mesh import assemble
from outshine.world.view import support_height
from shapely.affinity import rotate
from shapely.geometry import LineString, Point, box

from lib.tests.fixtures.infrastructure.stair_review import stair_profile


def building(ident, footprint, minimum=0):
    return (
        "building",
        footprint,
        {
            "id": ident,
            "render_min_height": minimum,
            "render_height": 10,
            "roof:shape": "flat",
        },
    )


def site(features, water=(), viaducts=(), *, height=None):
    source = SimpleNamespace(
        lon=0.0,
        lat=0.0,
        metres=np.full(2, 111000.0),
        datum=0.0,
        height=height if height is not None else lambda xy: np.zeros(len(xy)),
        features=features,
    )
    return assemble(source, 40, water_plan=water, viaducts=viaducts)


class BuildingClearanceTests(unittest.TestCase):
    def stair_site(self, lot, reverse=False, slope=0.15, **tags):
        axis = LineString([(-12, 0), (12, 0)])
        route = (
            "transportation",
            axis.reverse() if reverse else axis,
            {"id": 91, "class": "path", "subclass": "steps", **tags},
        )
        return site([lot, route], height=lambda xy: slope * xy[:, 0]), axis

    def test_public_stairs_clear_the_emitted_frontage_in_both_directions(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                world, axis = self.stair_site(building(90, box(-7, 0.1, 7, 8)), reverse)
                (change,) = world.architecture.building_adjustments
                self.assertEqual(change.reason, "stair frontage route:91")
                (kept,) = change.adjusted
                self.assertFalse(kept.geometry.covers(Point(0, 0.3)))
                self.assertGreater(
                    len(support_height(world["roof ballast"], (0, 4))), 0
                )
                report = stair_profile(
                    world, axis, ("sidewalk", "paving", "station terrazzo")
                )
                self.assertEqual(report["obstructions"], [])

    def test_elevated_floor_keeps_the_downhill_overhang(self):
        world, _ = self.stair_site(building(90, box(-7, 0.1, 7, 8), 3))
        (change,) = world.architecture.building_adjustments
        (kept,) = change.adjusted
        self.assertTrue(kept.geometry.covers(Point(-6, 0.3)))
        self.assertFalse(kept.geometry.covers(Point(6, 0.3)))

    def test_stair_frontage_leaves_other_passages_alone(self):
        lot = building(90, box(-7, 0.1, 7, 8))
        for feature, settings in (
            (lot, {"access": "private"}),
            (lot, {"covered": "yes"}),
            (lot, {"slope": 0}),
            (building(90, lot[1], 7), {}),
            (building(90, box(-7, -5, 7, 8)), {}),
        ):
            with self.subTest(lot=feature, settings=settings):
                world, _ = self.stair_site(feature, **settings)
                self.assertEqual(world.architecture.building_adjustments, ())

    def test_footprint_without_solid_height_leaves_surface_rail_clear(self):
        _, outline, tags = building(90, box(-8, -6, 8, 6))
        rail = LineString([(-35, 0), (35, 0)])
        local = site(
            [
                ("building", outline, tags | {"render_height": 0}),
                ("transportation", rail, {"class": "rail", "id": 91}),
            ]
        )
        for x in (-12, 0, 12):
            self.assertGreater(len(support_height(local["rail ballast"], (x, 0))), 0)
        self.assertEqual(local.architecture.building_adjustments, ())

    def test_building_beside_surface_rail_preserves_the_terminal_clearance(self):
        rail = LineString([(-35, 0), (12, 0)])
        outline = box(-5, 0.8, 20, 9)
        local = site(
            [
                building(90, outline),
                ("transportation", rail, {"class": "rail", "id": 91}),
            ]
        )
        (change,) = local.architecture.building_adjustments
        (kept,) = change.adjusted
        self.assertEqual(change.reason, "surface rail clearance route:91")
        self.assertTrue(kept.geometry.covers(shapely.Point(0, 5)))
        self.assertFalse(kept.geometry.covers(shapely.Point(12, 1.4)))
        self.assertGreater(len(support_height(local["rail ballast"], (11.99, 0))), 0)

    def test_both_sides_of_a_bend_clear_a_passing_car(self):
        theta = np.linspace(-1, 1, 81)
        axis = LineString(
            np.column_stack((25 * np.sin(theta), 25 * np.cos(theta) - 25))
        )
        lots = (box(-2, 2.25, 2, 10), box(-2.5, -12, 2.5, -2.36))
        world = site(
            [
                building(1, lots[0]),
                building(2, lots[1]),
                (
                    "transportation",
                    axis,
                    {"id": 9, "class": "rail", "subclass": "rail"},
                ),
            ]
        )
        kept = [
            part.geometry
            for change in world.architecture.building_adjustments
            for part in change.adjusted
        ]
        self.assertEqual(len(kept), 2)
        self.assertGreater(
            sum(part.area for part in kept), 0.95 * sum(lot.area for lot in lots)
        )
        for path in (axis, axis.reverse()):
            cars = car_footprints(
                path, length=20, width=2.8, pivot_spacing=14, step=0.01
            )
            for lot in lots:
                self.assertTrue(shapely.intersects(cars, lot).any())
            for part in kept:
                self.assertGreaterEqual(shapely.distance(cars, part).min(), 0.05)

    def test_service_tracks_keep_the_building_corner_outside_the_ballast(self):
        rail = LineString([(-35, 0), (35, 0)])
        outline = shapely.Polygon([(-8, 5), (0, 0.8), (8, 5), (8, 12), (-8, 12)])
        for service in ("yard", "siding", "spur"):
            with self.subTest(service=service):
                tags = {"class": "rail", "service": service, "id": 91}
                local = site([building(90, outline), ("transportation", rail, tags)])
                (change,) = local.architecture.building_adjustments
                (kept,) = change.adjusted
                self.assertTrue(kept.geometry.covers(Point(0, 5)))
                self.assertGreater(kept.geometry.distance(rail), 1.65)
                self.assertTrue(len(support_height(local["rail ballast"], (0, 0))))

    def test_overlapping_source_fragments_form_one_outline_with_a_courtyard(self):
        courtyard = box(-13, -3, -8, 3)
        west = box(-17, -7, 0, 7).difference(courtyard)
        east = box(-1, -7, 13, 7)
        annex = box(13, -7, 19, 7)
        outline = west.union(east)
        features = [building(20, shape) for shape in (west, east, annex)]
        for ordered in (features, features[::-1]):
            scene = site(ordered)
            aliases = scene.architecture.building_footprint_aliases
            self.assertEqual(len(aliases), 2)
            self.assertTrue(all(alias.covering.equals(outline) for alias in aliases))
            self.assertTrue(shapely.is_ccw(aliases[0].covering.exterior))
            self.assertFalse(shapely.is_ccw(aliases[0].covering.interiors[0]))
            self.assertTrue(
                any(alias.observation.geometry.equals(west) for alias in aliases)
            )
            self.assertTrue(
                any(alias.observation.geometry.equals(east) for alias in aliases)
            )
            self.assertEqual(len(support_height(scene["roof"], (-10, 0))), 0)
            for point in ((-16, 0), (-0.5, 0), (12, 0), (16, 0)):
                roof = support_height(scene["roof"], point)
                self.assertEqual(len(np.unique(roof)), 1, point)

    def test_contained_source_copy_is_removed_before_fitting_the_building(self):
        main = box(-16, -6, -6, 6)
        fragment = box(-16, -5, -12, 5)
        annex = box(-6, -6, -3, 6)
        upper = box(-15, 2, -13, 4)
        features = [
            building(71, main),
            building(71, fragment),
            building(71, annex),
            building(71, upper, 5),
            ("transportation", LineString([(-35, 0), (35, 0)]), {"class": "minor"}),
        ]
        for ordered in (features, features[::-1]):
            scene = site(ordered)
            (alias,) = scene.architecture.building_footprint_aliases
            self.assertEqual(alias.observation.source_id, "building:71")
            self.assertTrue(alias.observation.geometry.equals(fragment))
            self.assertTrue(alias.covering.equals(main))
            self.assertCountEqual(
                [a.original.geometry for a in scene.architecture.building_adjustments],
                list(shapely.orient_polygons([main, annex])),
            )
            self.assertEqual(len(support_height(scene["roof"], (-14, 0))), 0)
            self.assertGreater(len(support_height(scene["roof"], (-14, 3))), 0)

    def test_low_attachment_shares_a_pad_and_keeps_transport_claims(self):
        host = box(-18, -8, 6, 6)
        annex = box(6, -3, 11, 3)
        tags = {"id": 51, "render_height": 5, "render_min_height": 0}
        buildings = [("building", polygon, tags) for polygon in (host, annex)]
        for ordered in (buildings, buildings[::-1]):
            scene = site(ordered)
            attached = scene.architecture.building_footprint_aliases
            self.assertEqual(len(attached), 2)
            self.assertEqual(
                {alias.observation.geometry for alias in attached}, {host, annex}
            )
            union = host.union(annex)
            self.assertTrue(all(alias.covering.equals(union) for alias in attached))
            for point in ((-2, 0), (6, 0), (8, 0)):
                roof = support_height(scene["roof"], point)
                self.assertGreater(len(roof), 0)
                np.testing.assert_allclose(roof, 5.5)
            self.assertEqual(len(support_height(scene["roof"], (8, 4))), 0)

        road = ("transportation", LineString([(9, -34), (9, 34)]), {"class": "minor"})
        scene = site([*buildings, road])
        self.assertEqual(scene.architecture.building_footprint_aliases, ())
        self.assertGreater(len(support_height(scene["road"], (9, 0))), 0)

    def test_snapped_oblique_deck_cut_keeps_both_clear_parts(self):
        lot = rotate(box(-12, -7, 12, 7), 31)
        outline = rotate(box(-25, -2, 25, 2), 2)
        angle = np.deg2rad(2)
        along = np.array([np.cos(angle), np.sin(angle)])
        bridge = Viaduct(
            outline,
            outline,
            1,
            frozenset(),
            shapely.Polygon(),
            -25 * along,
            along,
            50,
            8.7,
            0,
            supports=(),
        )
        world = site([building(91, lot)], viaducts=(bridge,))
        [change] = world.architecture.building_adjustments
        self.assertEqual(len(change.adjusted), 2)
        self.assertNotIn("refitted part conflicts", change.reason)
        kept = shapely.union_all([piece.geometry for piece in change.adjusted])
        self.assertLess(kept.symmetric_difference(lot.difference(outline)).area, 0.0003)
        self.assertFalse(kept.intersects(outline.buffer(-2e-6)))

    def test_sloping_deck_clears_only_the_conflicting_part_of_a_building(self):
        deck = box(-20, -3, 20, 3)
        bridge = Viaduct(
            deck,
            deck,
            1,
            frozenset(),
            shapely.Polygon(),
            np.array([-20.0, 0.0]),
            np.array([1.0, 0.0]),
            40.0,
            8.7,
            0.06,
            supports=(),
        )
        _, outline, tags = building(91, box(-12, -7, 12, 7))
        scene = site(
            [("building", outline, tags | {"render_height": 8.5})], viaducts=(bridge,)
        )
        (change,) = scene.architecture.building_adjustments
        (kept,) = change.adjusted
        self.assertIn("bridge clearance", change.reason)
        # The 9 m roof first clears the 1 m slab where the wearing course reaches 10 m.
        expected = outline.difference(box(-20, -3, -20 + (10 - 8.7) / 0.06, 3))
        self.assertLess(kept.geometry.symmetric_difference(expected).area, 1e-5)
        for point in ((-8, 5), (8, 0)):
            deck = support_height(scene["roof ballast"], point)
            self.assertAlmostEqual(deck.max(), 9 - FLAT_ROOF_DEPTH_M)
        for material in ("roof", "roof ballast", "roof coping"):
            self.assertEqual(len(support_height(scene[material], (-8, 0))), 0)

    def test_through_road_splits_at_grade_mass_and_keeps_high_roof(self):
        road = LineString([(-35, 0), (35, 0)])
        tags = {"id": 81, "class": "minor"}
        subject = box(-16, -6, -6, 6)
        raised = box(6, -6, 16, 6)
        thin = box(21, -3, 27, 3)
        features = [
            building(71, subject),
            building(72, raised, 6),
            building(73, thin),
            ("transportation", road, tags),
        ]
        pavement = route_area(road, at_grade_width(tags))
        for ordered in (features, features[::-1]):
            meshes = site(ordered)
            adjustments = {
                a.original.source_id: a
                for a in meshes.architecture.building_adjustments
            }
            self.assertEqual(set(adjustments), {"building:71", "building:73"})
            cut = adjustments["building:71"]
            self.assertEqual(cut.reason, "through carriageway route:81")
            self.assertEqual(len(cut.adjusted), 2)
            self.assertEqual(adjustments["building:73"].adjusted, ())
            for piece in cut.adjusted:
                self.assertEqual(piece.geometry.intersection(pavement).area, 0)
            for x in (-12, 10, 24):
                self.assertEqual(support_height(meshes["road"], (x, 0)).max(), 0)
            self.assertGreater(support_height(meshes["roof"], (10, 0)).max(), 6)

    def test_grounded_house_keeps_its_dry_wing_and_the_wet_area_keeps_its_shore(self):
        mixed = box(-8, -5, 6, 5)
        lake = box(-5, -12, 25, 12)
        surfaces = site(
            [building(90, mixed)],
            (WaterBody(lake, 0, water_class="lake", source_id="17"),),
        )
        (change,) = surfaces.architecture.building_adjustments
        (wing,) = change.adjusted
        self.assertTrue(wing.geometry.equals(box(-8, -5, -5, 5)))
        self.assertEqual(change.reason, "open water water:17")
        self.assertGreater(len(support_height(surfaces["roof"], (-6, 0))), 0)
        self.assertEqual(len(support_height(surfaces["roof"], (0, 0))), 0)
        self.assertGreater(len(support_height(surfaces["water"], (0, 0))), 0)

    def test_crossing_plan_reserves_only_the_dry_building_lot(self):
        mixed = box(-8, -5, 6, 5)
        lake = box(-5, -12, 25, 12)
        with patch.object(
            mesh, "plan_road_bridge_networks", wraps=mesh.plan_road_bridge_networks
        ) as plan:
            site(
                [building(90, mixed), building(91, box(1, -4, 6, 4))],
                (
                    WaterBody(
                        box(-5, -12, 25, 0), 0, water_class="lake", source_id="17"
                    ),
                    WaterBody(
                        box(-5, 0, 25, 12), 0, water_class="lake", source_id="17"
                    ),
                ),
            )
        (lot,) = plan.call_args.kwargs["building_sites"]
        self.assertTrue(lot.equals(box(-8, -5, -5, 5)))
        self.assertEqual(lot.intersection(lake).area, 0)

    def test_access_keeps_selected_destinations_and_routes_out_of_the_window(self):
        parking = {"class": "service", "service": "parking_aisle"}
        features = [
            building(90, box(-3, 15, 3, 25)),
            building(91, box(17, 15, 23, 25)),
            ("poi", Point(-20, -15), {"class": "parking"}),
            (
                "transportation",
                LineString([(-35, 0), (-20, 0), (0, 0), (20, 0), (35, 0)]),
                {"id": 1, "class": "minor"},
            ),
            ("transportation", LineString([(0, 0), (0, 14)]), parking | {"id": 2}),
            ("transportation", LineString([(20, 0), (20, 14)]), parking | {"id": 3}),
            ("transportation", LineString([(-20, 0), (-20, -14)]), parking | {"id": 4}),
            ("transportation", LineString([(-20, 0), (-20, 44)]), parking | {"id": 5}),
            (
                "transportation",
                LineString([(0, 0), (0, -12), (20, -12), (20, 0)]),
                parking | {"id": 6, "oneway": 1},
            ),
            (
                "transportation",
                LineString([(0, 14), (7, 12), (7, 6)]),
                parking | {"id": 7, "oneway": 1},
            ),
            (
                "transportation",
                LineString([(7, 6), (4, 6), (0, 14)]),
                parking | {"id": 8, "oneway": 1},
            ),
        ]
        water = (WaterBody(box(-9, 15, 8, 39), 0, water_class="lake"),)
        for ordered in (features, features[::-1]):
            world = site(ordered, water)
            self.assertCountEqual(
                [row.source for row in world.architecture.access_omissions], [2, 7, 8]
            )
            for point in [(0, 10), (7, 10)]:
                self.assertEqual(support_height(world["road"], point).size, 0)
            for point in [(20, 10), (-20, -10), (-20, 25), (10, -12)]:
                self.assertGreater(support_height(world["road"], point).size, 0)

    def test_driveway_ending_inside_a_building_preserves_the_mapped_outline(self):
        roof = box(-8, -5, 6, 5)
        drive = LineString([(-29, 0), (0, 0)])
        scene = site(
            [building(25, roof), ("transportation", drive, {"class": "service"})]
        )
        self.assertEqual(scene.architecture.building_adjustments, ())
        self.assertGreater(len(support_height(scene["roof ballast"], (0, 0))), 0)

    def test_swimming_pool_is_not_hydrographic_evidence_for_a_building_cut(self):
        pool = WaterBody(box(-2, -1, 4, 1), 3, water_class="swimming_pool")
        scene = site([building(19, box(-8, -6, 8, 6))], (pool,))
        self.assertEqual(scene.architecture.building_adjustments, ())
