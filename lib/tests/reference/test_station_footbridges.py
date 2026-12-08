import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.lift_footbridge_geometry import (
    draw_station_footbridge,
)
from outshine.architecture.transport.pedestrian_overpasses import DECK_DEPTH_M
from outshine.architecture.transport.station_footbridges import plan_station_footbridges
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import indexed_surface_elevations


def _path(coordinates, **tags):
    return (
        "transportation",
        shapely.LineString(coordinates),
        {"class": "path", "subclass": "footway", **tags},
    )


def _patch(west, east, elevation):
    return np.array(
        [
            (west, -14, elevation),
            (east, -14, elevation),
            (east, 14, elevation),
            (west, 14, elevation),
        ]
    )


def _site():
    faces = np.array([[0, 1, 2], [0, 2, 3]])
    road = Mesh(_patch(-2, 2, 0), faces)
    walk = Mesh(
        np.r_[_patch(-11, -9, 0.1), _patch(9, 11, 0.2)], np.vstack((faces, faces + 4))
    )
    paths = [
        _path([(-10, 0), (8, 0)], id=42, layer=1, brunnel="bridge"),
        _path([(-10, -13), (-10, 13)]),
        _path([(10, -13), (10, 13)]),
    ]
    entry = SimpleNamespace(
        floor=SimpleNamespace(
            aisles=(shapely.LineString([(8, 0), (8, 6)]),),
            footprint=shapely.box(7, -1, 9, 7),
        ),
        street_seam=shapely.LineString([(9.2, 5), (10.8, 5)]),
    )
    return road, walk, paths, entry


class StationFootbridgeTest(unittest.TestCase):
    def test_lift_bridge_keeps_two_sidewalk_contacts_and_the_road_open(self):
        road, walk, paths, entry = _site()
        extent = shapely.box(-20, -15, 20, 15)
        (crossing,) = plan_station_footbridges(
            (entry,),
            paths,
            road,
            walk,
            extent,
            shapely.Polygon(),
            (),
            lambda xy: np.zeros(len(xy)),
        )
        self.assertGreaterEqual(crossing.elevation - DECK_DEPTH_M, 4.8)
        self.assertEqual((crossing.source_way, crossing.source_layer), (42, 1))
        for lift, existing in zip(crossing.lifts, (0.1, 0.2), strict=True):
            self.assertFalse(lift.footprint.intersects(shapely.box(-2, -14, 2, 14)))
            v = lift.apron.vertices
            end = shapely.dwithin(shapely.points(v[:, :2]), lift.street_contact, 2e-6)
            np.testing.assert_allclose(v[end, 2], existing, atol=1e-6)
            self.assertTrue(
                crossing.footprint.boundary.buffer(2e-6).covers(lift.upper_door)
            )
        geometry = MeshBuffers()
        draw_station_footbridge(geometry, crossing)
        level = indexed_surface_elevations(geometry["station terrazzo"])
        np.testing.assert_allclose(
            level([crossing.footprint.centroid.coords[0]]), crossing.elevation
        )
        self.assertGreater(len(geometry["window glazing"][1]), 0)

    def test_missing_east_pavement_leaves_the_bridge_unfitted(self):
        road, walk, paths, entry = _site()
        western_pavement = Mesh(walk.vertices[:4], walk.triangles[:2])
        result = plan_station_footbridges(
            (entry,),
            paths,
            road,
            western_pavement,
            shapely.box(-20, -15, 20, 15),
            shapely.Polygon(),
            (),
            lambda xy: np.zeros(len(xy)),
        )
        self.assertEqual(result, ())
