import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.transport.pedestrian_tunnels import HEADROOM
from outshine.transport.rail_routes import surface_rail_courses
from outshine.transport.route_graph import route_graph
from outshine.transport.route_tiles import WORLD_CELLS, grid_point
from outshine.world.mesh import assemble
from outshine.world.scene import support_height

from lib.tests.reference.test_route_graph import WEST, layer, way


class PedestrianTunnelTest(unittest.TestCase):
    def test_mapped_approaches_form_a_stair_accessed_rail_underpass(self):
        foot = {"class": "path", "subclass": "footway"}
        rail = {"class": "rail", "subclass": "rail"}
        ways = [
            way(1, [(10, 64), (47, 64)], foot),
            way(2, [(47, 64), (81, 64)], foot | {"brunnel": "tunnel"}),
            way(3, [(81, 64), (118, 64)], foot),
            way(4, [(64, 25), (64, 103)], rail),
        ]
        tile_size = WORLD_CELLS >> WEST[0]
        origin = (np.array(WEST[1:]) + 0.5) * tile_size

        def project(longitude, latitude):
            points = np.array(
                [
                    grid_point(lon, lat)
                    for lon, lat in zip(longitude, latitude, strict=True)
                ]
            )
            return (points - origin) * (128 / tile_size) * [1, -1]

        def source():
            return SimpleNamespace(
                height=lambda xy: np.zeros(len(xy)),
                metric=project,
                transport_graph=route_graph({WEST: layer(*ways, extent=128)}),
                features=[
                    (
                        "transportation",
                        shapely.LineString(
                            (np.asarray(entry["geometry"]["coordinates"]) - 64)
                            * [1, -1]
                        ),
                        entry["properties"],
                    )
                    for entry in ways
                ],
            )

        meshes = assemble(source(), 58)
        [passage] = meshes.pedestrian_tunnels
        self.assertAlmostEqual(passage.bore.clearance, HEADROOM)
        self.assertAlmostEqual(
            passage.openings.intersection(shapely.box(-1.65, -40, 1.65, 40)).area, 0
        )
        floor = support_height(meshes["sidewalk"], (0, 0)).min()
        roof = support_height(meshes["bridge deck"], (0, 0)).min()
        self.assertAlmostEqual(roof - floor, HEADROOM)
        self.assertGreater(support_height(meshes["rail ballast"], (0, 0)).max(), roof)
        for flight, landing in zip(passage.stairs, passage.landings, strict=True):
            rise = np.abs(np.diff(flight.heights))
            self.assertGreater(np.count_nonzero(rise > 0), 0)
            self.assertLessEqual(rise.max(), 0.20)
            self.assertAlmostEqual(flight.heights[-1], floor)
            self.assertTrue(np.isclose(landing.vertices[:, 2], 0).all())

        ways[3] = way(4, [(64, 25), (64, 69), (64, 103)], rail)
        ways.append(way(5, [(64, 69), (73, 103)], rail))
        joined = source()
        joined.surface_rail_courses = tuple(
            surface_rail_courses(joined.transport_graph, joined.metric)
        )
        joined.surface_rail_lines = tuple(
            line for _, line in joined.surface_rail_courses
        )
        combined = assemble(joined, 58)
        self.assertEqual(len(combined.pedestrian_tunnels), 1)
        self.assertGreater(
            support_height(combined["rail ballast"], (7, -32)).max(),
            roof,
        )
        self.assertGreater(
            support_height(combined["rail ballast"], (0, -32)).max(),
            roof,
        )
        ways[1]["properties"] |= {"wheelchair": "yes"}
        self.assertFalse(assemble(source(), 58).pedestrian_tunnels)
