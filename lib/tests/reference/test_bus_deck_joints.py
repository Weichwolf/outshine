import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bus_deck_joints import join_bus_decks
from outshine.architecture.transport.road_grade_contacts import GRADE_CHANGE_PER_M
from outshine.architecture.transport.viaducts import (
    Viaduct,
    source_road_decks,
    viaduct_columns,
)
from outshine.terrain.ground_surface import indexed_surface_elevations, route_area
from outshine.world.mesh import assemble


def _station():
    routes = tuple(
        (
            shapely.LineString(points),
            {"class": "busway", "layer": 1, "oneway": 1, "id": i},
        )
        for i, points in enumerate(
            [((-45, -2), (24, -2)), ((24, 2), (-45, 2))], start=1
        )
    )
    lanes = shapely.union_all([route_area(axis, 3.4) for axis, _ in routes])
    approach = shapely.box(-50, -5, 0.23, 5)
    station = shapely.box(-0.19, -5, 28, 5)
    upstream = Viaduct(
        approach,
        lanes.intersection(approach),
        3,
        frozenset(),
        shapely.Polygon(),
        np.array([-50.0, 0.0]),
        np.array([1.0, 0.0]),
        50.23,
        8.0,
        0.0,
        outline_id=3,
        carriageway_uses=frozenset({("busway", 1)}),
    )
    downstream = replace(
        upstream,
        footprint=station,
        pavement=lanes.intersection(station),
        outline_layer=1,
        outline_id=1,
        origin=np.zeros(2),
        elevation=9.1,
        length=28.19,
        grade=0.025,
        cross_grade=0.006,
    )
    return (upstream, downstream), routes


def _split_station(gap):
    decks, routes = _station()
    ends = (
        shapely.box(-50, -5, -gap / 2, 5),
        shapely.box(gap / 2, -5, 28, 5),
    )
    first, second = (
        replace(deck, footprint=end, pavement=deck.pavement.intersection(end))
        for deck, end in zip(decks, ends, strict=True)
    )
    first = replace(
        first,
        outline_layer=1,
        guard_contacts=(shapely.LineString([(-48, -4), (-48, 4)]),),
    )
    routes = tuple(
        (shapely.LineString(points), tags | {"id": 2 * tags["id"] + i})
        for axis, tags in routes
        for i, points in enumerate(
            (
                (axis.coords[0], (0, axis.coords[0][1])),
                ((0, axis.coords[0][1]), axis.coords[-1]),
            )
        )
    )
    return (first, second), routes


class BusDeckJointTest(unittest.TestCase):
    def test_opposing_lanes_share_a_drivable_seam_at_their_source_level(self):
        decks, routes = _station()
        upstream, downstream = join_bus_decks(decks, routes, viaduct_columns)
        self.assertEqual(upstream.outline_layer, 3)
        self.assertEqual(upstream.carriageway_layer, 1)
        self.assertEqual(upstream.footprint.intersection(downstream.footprint).area, 0)
        self.assertEqual(
            source_road_decks((upstream, downstream), routes),
            {id(axis): (upstream, downstream) for axis, _ in routes},
        )
        old_columns = [area for _, area in viaduct_columns(decks[0])]
        self.assertEqual([area for _, area in viaduct_columns(upstream)], old_columns)
        seam = shapely.get_coordinates(upstream.guard_contacts[0])
        np.testing.assert_allclose(upstream.height(seam), downstream.height(seam))
        for point in seam:
            np.testing.assert_allclose(
                upstream.surface_gradient(point), downstream.surface_gradient(point)
            )
        source = SimpleNamespace(features=[], height=lambda xy: np.zeros(len(xy)))
        world = assemble(source, 55, (upstream, downstream))
        surface = indexed_surface_elevations(world["road"])
        stations = np.linspace(-35, 15, 501)
        for lateral in (-3.65, -2, -0.35, 0.35, 2, 3.65):
            xy = np.c_[stations, np.full(len(stations), lateral)]
            heights = surface(xy)
            self.assertTrue(np.isfinite(heights).all())
            self.assertLessEqual(np.max(abs(np.diff(heights) / np.diff(stations))), 0.1)
            slopes = np.array([upstream.surface_gradient(point)[0] for point in xy])
            self.assertLessEqual(
                np.max(abs(np.diff(slopes) / np.diff(stations))),
                GRADE_CHANGE_PER_M + 1e-12,
            )

    def test_incomplete_or_conflicting_joints_leave_both_decks_untouched(self):
        decks, routes = _station()
        first, second = decks
        narrowed = replace(second, footprint=shapely.box(-0.19, -5, 28, 2.9))
        conflict = replace(
            second, footprint=shapely.box(-13, -4, -9, 4), outline_id=4, elevation=12
        )
        reverse_axis, reverse_tags = routes[1]
        for candidates, observations in (
            (decks, routes[:1]),
            (decks, (routes[0], (reverse_axis, reverse_tags | {"oneway": -1}))),
            ((first, narrowed), routes),
            ((*decks, conflict), routes),
        ):
            result = join_bus_decks(candidates, observations, viaduct_columns)
            self.assertTrue(
                all(a is b for a, b in zip(result, candidates, strict=True))
            )

    def test_split_directions_close_a_short_open_seat_and_keep_the_previous_seam(self):
        decks, routes = _split_station(0.56)
        extensions = []

        def clear(deck, extension):
            extensions.append(extension)
            return deck.soffit(shapely.get_coordinates(extension)).min() > 4.8

        first, second = join_bus_decks(decks, routes, viaduct_columns, clear)
        self.assertEqual(len(extensions), 2)
        self.assertTrue(all(area.area > 0 for area in extensions))
        self.assertEqual(first.guard_contacts[0], decks[0].guard_contacts[0])
        self.assertEqual(first.guard_contacts[-1], second.guard_contacts[0])
        self.assertEqual(first.footprint.intersection(second.footprint).area, 0)
        self.assertEqual(
            set(source_road_decks((first, second), routes)),
            {id(axis) for axis, _ in routes},
        )
        source = SimpleNamespace(features=[], height=lambda xy: np.zeros(len(xy)))
        world = assemble(source, 55, (first, second))
        sample = indexed_surface_elevations(world["road"])
        along = np.linspace(-2, 2, 81)
        for across in (-3.65, -2, -0.35, 0.35, 2, 3.65):
            height = sample(np.c_[along, np.full(len(along), across)])
            self.assertTrue(np.isfinite(height).all())
            self.assertLessEqual(np.max(abs(np.diff(height) / np.diff(along))), 0.1)

    def test_split_seat_requires_both_lanes_support_and_clearance(self):
        decks, routes = _split_station(0.56)
        distant, _ = _split_station(1.2)
        start, end = routes[-1][0].coords
        disconnected = shapely.LineString([(start[0] - 0.15, start[1]), end])
        wrong_direction = (routes[1][0], routes[1][1] | {"oneway": -1})
        for candidates, observations, clear in (
            (decks, routes, lambda *_: False),
            (distant, routes, lambda *_: True),
            (decks, (*routes[:-1], (disconnected, routes[-1][1])), lambda *_: True),
            (decks, (routes[0], wrong_direction, *routes[2:]), lambda *_: True),
        ):
            result = join_bus_decks(candidates, observations, viaduct_columns, clear)
            self.assertTrue(
                all(a is b for a, b in zip(result, candidates, strict=True))
            )

    def test_bus_lane_keeps_its_way_identity_across_tile_fragments(self):
        decks, routes = _split_station(0.56)
        fragments = tuple(
            (axis, tags | {"id": tags["id"] // 2}) for axis, tags in routes
        )
        first, second = join_bus_decks(
            decks, fragments, viaduct_columns, lambda *_: True
        )
        self.assertEqual(second.guard_contacts, (first.guard_contacts[-1],))
        self.assertEqual(
            set(source_road_decks((first, second), fragments)),
            {id(axis) for axis, _ in fragments},
        )
        source = SimpleNamespace(features=[], height=lambda xy: np.zeros(len(xy)))
        world = assemble(source, 55, (first, second))
        sample = indexed_surface_elevations(world["road"])
        stations = np.linspace(-1, 1, 41)
        for lateral in (-2.0, 2.0):
            levels = sample(np.c_[stations, np.full(len(stations), lateral)])
            self.assertTrue(np.isfinite(levels).all())
            self.assertLessEqual(np.max(abs(np.diff(levels) / np.diff(stations))), 0.1)
