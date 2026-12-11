import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.deck_grades import RoadDeckLift
from outshine.architecture.transport.road_deck_connection import (
    FittedRoadConnection,
    RoadDeckContact,
)
from outshine.architecture.transport.road_deck_profiles import minimum_deck_adjustment
from outshine.architecture.transport.road_deck_transition import _stacked_clearances
from outshine.architecture.transport.road_grade_contacts import (
    GRADE_CHANGE_PER_M,
    pavement_edge_profile,
    profile_grade,
    surface_index,
)
from outshine.architecture.transport.viaducts import Viaduct, draw_viaduct
from outshine.contracts import Mesh
from outshine.world.geometry_products import (
    LocalGeometry,
    RoadBridgeSurface,
    ViaductSurface,
)
from outshine.world.road_surface_contacts import measured_road_headroom
from outshine.world.viaduct_headroom import viaduct_headroom_repairs


def _patch(left, right, height):
    xy = np.array([(left, 0), (right, 0), (right, 4), (left, 4)])
    return Mesh(np.c_[xy, np.full(4, height)], np.array([[0, 1, 2], [0, 2, 3]]))


class RoadDeckProfileTest(unittest.TestCase):
    def test_crossing_headroom_requires_the_emitted_pavement_of_its_owner(self):
        world = LocalGeometry()
        roof = _patch(0, 10, 5.2)
        assigned = _patch(0, 6, 0.3)
        other = _patch(6, 10, 0.2)
        world.geometry.add("bridge deck", roof.vertices, roof.triangles[:, ::-1])
        world.geometry.add("unpaved road", assigned.vertices, assigned.triangles)
        world.geometry.add("unpaved road", other.vertices, other.triangles)
        upper = ViaductSurface(None, {"bridge deck": slice(0, 2)})
        lower = RoadBridgeSurface(
            SimpleNamespace(road_material="unpaved road"),
            {"unpaved road": slice(0, 2)},
            (),
        )
        area = shapely.box(0, 0, 10, 4)
        measurement = measured_road_headroom(world, upper, lower, area)
        self.assertFalse(measurement.covers(area, 4.8))
        self.assertTrue(measurement.covers(shapely.box(0, 0, 6, 4), 4.8))
        self.assertAlmostEqual(measurement.clearance.min(), 4.9)

    def test_headroom_coverage_uses_the_precision_of_emitted_coordinates(self):
        world = LocalGeometry()
        roof = _patch(320, 330, 7.0)
        floor = _patch(320, 329.75, 2.0)
        detail = _patch(320.123, 321.246, 2.0)
        world.geometry.add("bridge deck", roof.vertices, roof.triangles[:, ::-1])
        world.geometry.add("road", floor.vertices, floor.triangles)
        world.geometry.add("road", detail.vertices, detail.triangles)
        upper = ViaductSurface(None, {"bridge deck": slice(0, 2)})
        lower = ViaductSurface(None, {"road": slice(0, 4)})
        exact = shapely.box(320, 0, 329.75, 4)
        rounded = shapely.box(320, 0, 329.750010, 4)
        missing = shapely.box(320, 0, 329.750100, 4)
        measurement = measured_road_headroom(world, upper, lower, missing)
        self.assertTrue(measurement.footprint.equals(exact))
        self.assertTrue(measurement.covers(rounded, 4.8))
        self.assertFalse(measurement.covers(missing, 4.8))

    def test_viaduct_clearance_repair_keeps_an_installed_seat(self):
        axis = shapely.LineString([(0, 0), (144, 0)])
        upper_area = shapely.box(0, -4, 144, 4)
        lower_area = shapely.box(58, -30, 64, 30)
        origin = np.zeros(2)
        direction = np.array([1.0, 0.0])
        upper = Viaduct(
            upper_area,
            upper_area,
            2,
            frozenset({id(axis)}),
            shapely.Polygon(),
            origin,
            direction,
            144,
            7.0,
            0.01,
            supports=(),
            cross_grade=0.01,
            outline_id=2,
            deck_grade=RoadDeckLift(origin, direction, (103, 116, 124, 137), 0.18),
        )
        lower = Viaduct(
            lower_area,
            lower_area,
            1,
            frozenset(),
            shapely.Polygon(),
            np.array([61.0, -30.0]),
            np.array([0.0, 1.0]),
            60,
            2.0,
            0.0,
            supports=(),
            outline_id=1,
        )
        source = SimpleNamespace(
            features=(("transportation", axis, {"class": "motorway"}),),
            viaduct_context=(),
            height=lambda xy: np.zeros(len(xy)),
        )
        fixed = shapely.LineString([(20, -3), (20, 3)])
        contact = RoadDeckContact(2, 2, shapely.box(20, -3, 21, 3), fixed)
        links = (FittedRoadConnection(None, (contact,)),)

        def build(decks):
            world = LocalGeometry()
            records = []
            for deck in decks:
                names = ("road", "bridge deck")
                starts = {
                    name: len(world.geometry.get(name, ((), ()))[1]) for name in names
                }
                draw_viaduct(world.geometry, deck, source.height)
                records.append(
                    ViaductSurface(
                        deck,
                        {
                            name: slice(starts[name], len(world[name][1]))
                            for name in names
                        },
                    )
                )
            return replace(world, viaduct_surfaces=tuple(records))

        decks = (lower, upper)
        baseline = build(decks)
        (repair,) = tuple(viaduct_headroom_repairs(source, baseline, decks, (), links))
        self.assertFalse(repair.accepts(baseline))
        revised, _ = repair.apply(decks, ())
        self.assertTrue(repair.accepts(build(revised)))
        roof = replace(lower, outline_id=3, outline_layer=3, elevation=13.0)
        blocked = (*decks, roof)
        self.assertEqual(
            tuple(viaduct_headroom_repairs(source, build(blocked), blocked, (), links)),
            (),
        )
        partial = replace(lower, pavement=shapely.box(58, -30, 60, 30))
        self.assertFalse(repair.accepts(build((partial, revised[1]))))
        xy = shapely.get_coordinates(fixed)
        np.testing.assert_array_equal(upper.height(xy), revised[1].height(xy))
        stations = repair.profile.stations
        points = np.c_[stations, np.zeros(len(stations))]
        self.assertLessEqual(
            np.max(abs(np.diff(revised[1].height(points), n=2)))
            / (stations[1] - stations[0]) ** 2,
            GRADE_CHANGE_PER_M + 2e-6,
        )

    def test_pavement_seam_keeps_exact_ends_and_distinct_interior_breaks(self):
        pavement = _patch(0, 4, 3)
        seam = shapely.LineString([(1, 1.5), (2.80000001, 1.5)])
        profile = pavement_edge_profile(pavement, surface_index(pavement), seam)
        np.testing.assert_allclose(
            np.asarray(profile.coords),
            [(1, 1.5, 3), (1.5, 1.5, 3), (2.80000001, 1.5, 3)],
            atol=1e-7,
            rtol=0,
        )

    def test_pavement_profile_uses_the_containing_face_at_close_breaks(self):
        stations = np.array([0, 0.4, 0.400001, 0.400003, 2])
        xy = np.column_stack((stations.repeat(2), np.tile([0.0, 2.0], 5)))
        faces = np.r_[
            np.arange(4)[:, None] * 2 + [0, 2, 1], np.arange(4)[:, None] * 2 + [1, 2, 3]
        ]
        pavement = Mesh(np.c_[xy, np.maximum(xy[:, 0] - 0.4, 0) * 0.08], faces)
        index = surface_index(pavement)
        seam = shapely.LineString([(0.1, 1), (1.9, 1)])
        for edge in (seam, seam.reverse()):
            profile = pavement_edge_profile(pavement, index, edge)
            self.assertIsNotNone(profile)
            self.assertAlmostEqual(profile_grade(profile), 0.08, delta=1e-7)

    def test_retained_crossing_is_lifted_over_only_when_its_vertical_order_is_known(
        self,
    ):
        footprint = shapely.box(0, 0, 10, 4)
        surface = _patch(0, 10, 7.0)
        crossing = SimpleNamespace(
            footprint=shapely.box(4, 0, 6, 4), top=_patch(4, 6, 1.5)
        )
        floors, ceilings = _stacked_clearances(surface, footprint, (crossing,), 4.8)
        lift = minimum_deck_adjustment(
            surface, np.ones(len(surface.vertices)), footprint, floors, ceilings, 1.0
        )
        self.assertAlmostEqual(lift, 0.3)
        for ambiguous in (_patch(4, 6, 7.0), _patch(4, 5, 1.5)):
            with self.subTest(vertices=ambiguous.vertices):
                crossing.top = ambiguous
                with self.assertRaisesRegex(ValueError, "no consistent vertical order"):
                    _stacked_clearances(surface, footprint, (crossing,), 4.8)

    def test_clearance_lift_is_limited_by_the_edge_of_the_lower_surface(self):
        top = _patch(0, 10, 5)
        floor = _patch(4, 6, 1)
        response = top.vertices[:, 0] / 10
        lift = minimum_deck_adjustment(
            top, response, shapely.box(0, 0, 10, 4), ((floor, 4.8),), (), 0.4
        )
        self.assertAlmostEqual(lift, 3.0)

    def test_lift_cannot_change_a_fixed_seat(self):
        top = _patch(0, 10, 5)
        floor = _patch(0, 2, 1)
        response = top.vertices[:, 0] / 10
        lift = minimum_deck_adjustment(
            top, response, shapely.box(0, 0, 10, 4), ((floor, 4.8),), (), 0.4
        )
        self.assertIsNone(lift)
