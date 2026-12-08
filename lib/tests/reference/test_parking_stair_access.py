import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.materials.palette import TUNNEL_LIGHT_LENS
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble


class ParkingStairAccessTest(unittest.TestCase):
    def test_public_stair_reaches_parking_floor_through_its_host(self):
        def path(points, source, layer, kind="footway"):
            return (
                "transportation",
                shapely.LineString(points),
                {"class": "path", "subclass": kind, "layer": layer, "id": source},
            )

        shell = shapely.Polygon(
            [(-26, 0), (-7, 0), (-7, -3), (5, -3), (5, 0), (24, 0), (24, 18), (-26, 18)]
        )
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("building", shell, {"render_height": 12}),
                path([(5, -1.5), (10, -1.5)], 1, 0),
                path([(-23, -1.5), (5, -1.5)], 2, 2, "steps"),
                path([(-23, -1.5), (-23, 2)], 3, 2),
                (
                    "transportation",
                    shapely.box(-25, -2.8, -7, 0),
                    {"class": "bridge", "brunnel": "bridge", "id": 4},
                ),
                (
                    "transportation",
                    shapely.LineString(
                        [(-23, 2), (-23, 14), (20, 14), (20, 2), (-23, 2)]
                    ),
                    {
                        "class": "service",
                        "service": "parking_aisle",
                        "brunnel": "bridge",
                        "id": 5,
                    },
                ),
            ],
        )
        world = assemble(source, 42)
        (access,) = world.architecture.parking_stair_access
        self.assertTrue(shell.covers(access.parking_floor))
        self.assertTrue(access.parking_floor.covers(access.gallery.ports[-1]))
        self.assertTrue(access.luminaires)
        self.assertEqual(len(world[TUNNEL_LIGHT_LENS][1]), 2 * len(access.luminaires))
        self.assertTrue(
            shapely.equals(
                access.lower.ports[-1], shapely.LineString(access.stair.ports[0].edge)
            )
        )
        self.assertTrue(
            shapely.equals(
                access.gallery.ports[0], shapely.LineString(access.stair.ports[1].edge)
            )
        )
        self.assertTrue(
            {2, 3, 4, 5}.isdisjoint(item.source_id for item in world.unfitted_routes)
        )
        walkable = indexed_surface_elevations(world["paving"])
        centres = shapely.get_coordinates(shapely.centroid(access.stair.treads))
        np.testing.assert_allclose(walkable(centres), access.stair.heights, atol=2e-6)
        for port in access.gallery.ports:
            np.testing.assert_allclose(
                walkable(np.linspace(*port.coords, num=9)[1:-1]),
                access.gallery.height,
                atol=2e-6,
            )

        source.features.pop()
        self.assertFalse(assemble(source, 42).architecture.parking_stair_access)
