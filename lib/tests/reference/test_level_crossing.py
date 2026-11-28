import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.transport.level_crossings import _track_approaches
from outshine.transport.rail_routes import surface_rail_courses
from outshine.transport.route_graph import route_graph
from outshine.transport.route_tiles import WORLD_CELLS, grid_point
from outshine.world.mesh import assemble
from outshine.world.scene import support_height

from lib.tests.reference.test_route_graph import WEST, layer, way


def crossing_world(shared_vertex):
    road = {"class": "secondary", "surface": "paved"}
    rail = {"class": "rail", "subclass": "rail"}
    road_points = [(64, 6), (64, 64), (64, 122)]
    if not shared_vertex:
        road_points.pop(1)
    ways = [
        way(1, road_points, road),
        way(2, [(6, 64), (64, 64), (122, 64)], rail),
    ]
    tile_size = WORLD_CELLS >> WEST[0]
    origin = (np.array(WEST[1:]) + 0.5) * tile_size

    def project(longitude, latitude):
        grid = np.array(
            [grid_point(lon, lat) for lon, lat in zip(longitude, latitude, strict=True)]
        )
        return (grid - origin) * (128 / tile_size) * [1, -1]

    graph = route_graph({WEST: layer(*ways, extent=128)})
    courses = tuple(surface_rail_courses(graph, project))
    source = SimpleNamespace(
        height=lambda xy: np.zeros(len(xy)),
        metric=project,
        transport_graph=graph,
        surface_rail_courses=courses,
        surface_rail_lines=tuple(line for _, line in courses),
        features=[
            (
                "transportation",
                shapely.LineString(
                    (np.asarray(item["geometry"]["coordinates"]) - 64) * [1, -1]
                ),
                item["properties"],
            )
            for item in ways
        ],
    )
    return assemble(source, 60)


class LevelCrossingTest(unittest.TestCase):
    def test_crossing_bed_narrows_only_to_fit_the_reserved_clearance(self):
        axis = shapely.LineString([(-45, 0), (45, 0)])
        extent = shapely.box(-50, -20, 50, 20)
        contact = shapely.Point(0, 0)
        building = shapely.box(-4, 2.1, 7, 8)

        path, bed, half_width = _track_approaches(axis, contact, extent, building)

        self.assertEqual(path, axis)
        self.assertAlmostEqual(half_width, 2.05, delta=2e-6)
        self.assertAlmostEqual(bed.distance(building), 0.05, delta=2e-6)
        self.assertIsNone(
            _track_approaches(axis, contact, extent, shapely.box(-4, 1.68, 7, 8))
        )

    def test_running_heads_meet_road_at_a_shared_source_vertex(self):
        world = crossing_world(True)
        for side in (-1, 1):
            for x in (-45.0, -4.0, 0.0, 4.0, 45.0):
                rail = support_height(world["rail head"], (x, side * 0.7535)).max()
                self.assertTrue(np.isfinite(rail))
            rim = support_height(world["rail head"], (0, side * 0.7885)).max()
            pavement = support_height(world["road"], (0, side * 0.7905)).max()
            self.assertAlmostEqual(rim, pavement, delta=0.0003)
            rail = support_height(world["rail head"], (0, side * 0.7185)).max()
            slot = support_height(world["tram flangeway"], (0, side * 0.7165)).max()
            self.assertAlmostEqual(rail - slot, 0.029, delta=0.0003)
            self.assertFalse(len(support_height(world["road"], (0, side * 0.6945))))

    def test_a_planar_intersection_alone_preserves_the_road_reservation(self):
        world = crossing_world(False)
        self.assertNotIn("tram flangeway", world)
        self.assertFalse(len(support_height(world["rail head"], (0, 0.7535))))
