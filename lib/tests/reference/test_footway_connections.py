import unittest

import numpy as np
import shapely
from outshine.architecture.transport.bridge_passages import PassageRoute, floor_mesh
from outshine.architecture.transport.footway_connections import (
    footway_connections,
    mapped_footways,
)
from outshine.architecture.transport.passage_pavement import (
    GroundSections,
    sample_profile,
)
from outshine.geometry.route_sections import route_sections
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.lattice import terrain_grid
from shapely.geometry import LineString, box


class FootwayConnectionTest(unittest.TestCase):
    def test_ground_route_can_use_steps_only_when_access_allows(self):
        domain = box(-15, -15, 15, 15)
        terrain = lambda xy: np.full(len(xy), 2.0)
        source = type("Ground", (), {"height": staticmethod(terrain)})()
        vertices, quads = terrain_grid(source, 15)
        ground = GroundSections(vertices, quads, terrain, ())
        main = LineString([(-5, 0), (0, 0), (5, 0)])
        station, sections, _, footprint = route_sections(main, 1.8)
        route = PassageRoute(
            main, station, sections, footprint, (), np.empty(0), "paving", ()
        )
        surface = floor_mesh(
            route, np.zeros(len(station)), sample_profile(route, ground)
        )
        branch = LineString([(0, 0), (0, 8)])
        carriageway = box(-10, 7, 10, 10)

        def connections(**access):
            mapped = mapped_footways(
                [
                    (
                        "transportation",
                        branch,
                        {"class": "path", "subclass": "footway", **access},
                    )
                ]
            )
            return tuple(
                footway_connections(mapped, surface, ground, domain, carriageway)
            )

        (connection,) = connections()
        self.assertEqual(len(connection.links), 2)
        self.assertIsNotNone(connection.stair)
        self.assertLessEqual(connection.footprint.intersection(carriageway).area, 1e-6)
        self.assertAlmostEqual(connection.mouth.length, 1.8)
        for link, port in zip(connection.links, connection.stair.ports, strict=True):
            xy = shapely.get_coordinates(shapely.segmentize(LineString(port.edge), 0.1))
            np.testing.assert_allclose(
                SurfaceSampler(link.mesh).partition_heights(xy),
                port.elevation,
                atol=2e-6,
                rtol=0,
            )
        self.assertEqual(connections(wheelchair="yes"), ())
        self.assertEqual(connections(foot="private"), ())
