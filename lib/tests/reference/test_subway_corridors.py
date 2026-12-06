import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.route_graph import (
    RouteAttributes,
    RouteNode,
    RoutePath,
)
from outshine.architecture.transport.route_tiles import grid_point
from outshine.architecture.transport.subway_corridors import plan_subway_corridors
from outshine.terrain.ground_surface import indexed_surface_elevations


def subway(way, layer, endpoints):
    domain = ("subway", layer, "tunnel", "", False)
    return RoutePath(
        ((14, 8192, 8192), way),
        RouteAttributes("transit", domain, (1,), frozenset({"subway"}), ()),
        tuple(
            RouteNode(grid_point(x / 100_000, y / 100_000), domain)
            for x, y in endpoints
        ),
    )


def source(*paths):
    return SimpleNamespace(
        metric=lambda lon, lat: 100_000 * np.c_[lon, lat],
        coarse_height=lambda xy: np.zeros(len(xy)),
        datum=30.0,
        road_bridge_graph=SimpleNamespace(paths=paths),
    )


def ground():
    return SimpleNamespace(minimum=lambda area: 0)


class SubwayCorridorTest(unittest.TestCase):
    def setUp(self):
        self.short = subway(1, -1, [(-72, 2), (72, 2)])
        self.guide = subway(2, -3, [(90, 0), (-90, 0)])
        self.area = shapely.box(-60, -10, 50, 10)

    def test_emitted_track_gauge_and_clearance_survive_moving_crop(self):
        [wide] = plan_subway_corridors(
            source(self.short, self.guide), self.area, ground, lambda *args: False
        )
        [shifted] = plan_subway_corridors(
            source(self.guide, self.short),
            shapely.box(-35, -15, 65, 15),
            ground,
            lambda *args: False,
        )
        self.assertEqual((wide.bed, wide.crown), (shifted.bed, shifted.crown))
        a, b = wide.tracks
        self.assertEqual((a.path, b.path), (self.short, self.guide))
        self.assertGreater(b.source_fractions[0], b.source_fractions[1])
        self.assertGreater(a.footprint.distance(b.footprint), 0.59)
        for track, moved, start in zip(
            wide.tracks, shifted.tracks, (0, 4), strict=True
        ):
            self.assertTrue(track.axis.equals(moved.axis))
            x = np.linspace(-32, 46, 49)
            y = track.axis.coords[0][1]
            floor, walls, rails, _ = wide.products[start : start + 4]
            floor, walls, rails = (
                indexed_surface_elevations((vertices, triangles))
                for _, vertices, triangles in (floor, walls, rails)
            )
            center = np.c_[x, np.full_like(x, y)]
            np.testing.assert_allclose(floor(center), wide.bed)
            np.testing.assert_allclose(walls(center), wide.crown)
            for sign in (-1, 1):
                edge = np.array([0, sign * 0.7175])
                outside = center + edge + [0, 0.001 * sign]
                inside = center + edge - [0, 0.001 * sign]
                top = wide.bed + RAIL_TOP_ABOVE_BED
                np.testing.assert_allclose(rails(outside), top)
                self.assertTrue(np.all(rails(inside) < top - 0.02))

    def test_refuses_crossing_third_track_and_obstructed_bore(self):
        crossing = subway(2, -3, [(0, -90), (0, 90)])
        third = subway(3, -2, [(76, -2), (-76, -2)])
        for paths, obstruction in (
            ((self.short, crossing), False),
            ((self.short, self.guide, third), False),
            ((self.short, self.guide), True),
        ):
            with self.subTest(paths=paths, obstruction=obstruction):
                self.assertFalse(
                    plan_subway_corridors(
                        source(*paths),
                        self.area,
                        ground,
                        lambda *args, blocked=obstruction: blocked,
                    )
                )
