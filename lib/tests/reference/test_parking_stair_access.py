import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.materials.palette import TUNNEL_LIGHT_LENS
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble
from outshine.world.parking_drive_repairs import accepts_parking_drive


class ParkingStairAccessTest(unittest.TestCase):
    def parking_site(self):
        def path(points, source, layer, kind="footway"):
            return (
                "transportation",
                shapely.LineString(points),
                {"class": "path", "subclass": kind, "layer": layer, "id": source},
            )

        shell = shapely.Polygon(
            [(-26, 0), (-7, 0), (-7, -3), (5, -3), (5, 0), (24, 0), (24, 18), (-26, 18)]
        )
        return SimpleNamespace(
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

    def test_public_stair_reaches_parking_floor_through_its_host(self):
        source = self.parking_site()
        _, shell, _ = source.features[0]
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

    def test_bidirectional_drive_reaches_the_same_parking_floor(self):
        source = self.parking_site()
        source.features.extend(
            [
                (
                    "transportation",
                    shapely.LineString([(5, 65), (5, 49)]),
                    {"class": "service", "id": 6},
                ),
                (
                    "transportation",
                    shapely.LineString([(5, 49), (5, 14)]),
                    {"class": "service", "brunnel": "bridge", "layer": 1, "id": 7},
                ),
            ]
        )
        world = assemble(source, 70)
        (access,) = world.architecture.parking_stair_access
        (drive,) = world.architecture.parking_drives
        self.assertTrue(drive.serves(access))
        circulation = drive.circulation
        self.assertIsNotNone(circulation)
        self.assertTrue(circulation.circuit.is_ring)
        self.assertEqual(circulation.directions, (1, -1))
        for turn in circulation.turns:
            self.assertLess(
                circulation.circuit.distance(shapely.Point(turn.coords[-1])), 2e-6
            )
        self.assertGreater(len(access.luminaires), 2)
        road = drive.connection.road
        axis = road.axes[0]
        points = shapely.get_coordinates(
            shapely.line_interpolate_point(
                axis, np.linspace(0.01, 0.99, 51), normalized=True
            )
        )
        paving = indexed_surface_elevations(world["road"])
        np.testing.assert_allclose(paving(points), road.height(points), atol=0.006)
        self.assertTrue(access.parking_floor.covers(access.gallery.ports[-1]))
        crossing = circulation.circuit.interpolate(0.5, normalized=True)
        x, y = crossing.coords[0]
        obstruction = np.array(
            [[x - 1, y - 1, 0.2], [x + 1, y + 1, 0.2], [x - 1, y - 1, 2.1]]
        )
        obstruction[:, 2] += drive.elevation
        world.geometry.add("bridge structural concrete", obstruction, [[0, 1, 2]])
        self.assertFalse(accepts_parking_drive(world, drive))

        source.features[5][2]["oneway"] = "-1"
        (reverse,) = assemble(source, 70).architecture.parking_drives
        self.assertEqual(reverse.circulation.directions, (-1,))

        source.features[5][2]["motor_vehicle"] = "no"
        limited = assemble(source, 70)
        self.assertFalse(limited.architecture.parking_drives)
        self.assertTrue(limited.architecture.parking_stair_access)

        del source.features[5][2]["motor_vehicle"]
        source.features[-1][2]["oneway"] = "yes"
        self.assertFalse(assemble(source, 70).architecture.parking_drives)
