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
