"""Temporary rail boarding surfaces over the actual platform lip."""

from types import SimpleNamespace
from unittest import TestCase

import numpy as np
import shapely
from outshine.architecture.buildings.station_stops import BoardingStop
from outshine.architecture.site_plan import AccessPlan, ArchitecturePlan
from outshine.architecture.transport.heights import _face_gradients
from outshine.world.geometry_products import LocalGeometry


def _station(*, start=0.23, level=0.0, crossfall=0.0, ridge=0.0, ceiling=None):
    xy = np.stack(
        np.meshgrid([start, (start + 0.4) / 2, 0.4, 1.1], [-0.6, 0.0, 0.6]), axis=-1
    ).reshape(-1, 2)
    z = level + crossfall * xy[:, 1]
    z[5] += ridge
    faces = (
        np.array([0, 1, 2, 4, 5, 6])[:, None, None] + np.array([[0, 1, 5], [0, 5, 4]])
    ).reshape(-1, 3)
    points = np.c_[xy, z]
    if ceiling is not None:
        faces = np.vstack([faces, faces + len(points)])
        points = np.vstack([points, points + [0, 0, ceiling]])
    stop = BoardingStop(
        (0.0, 0.0),
        shapely.box(-2, -10, 0, 10),
        np.array([[0.0, 0.0, 0.0]]),
        np.array([[0.4, 0.0, level]]),
    )
    access = AccessPlan(surface_platforms=(SimpleNamespace(stops=(stop,)),))
    world = LocalGeometry(
        geometry={"paving": (points, faces)}, architecture=ArchitecturePlan().with_access(access)
    )
    return world, stop


class BoardingBridgeTest(TestCase):
    def test_stopped_car_only_and_no_static_edits(self):
        world, stop = _station(crossfall=0.012, ceiling=4)
        before = world["paving"][0].copy()
        bridge = world.boarding_bridge(stop, 0)
        np.testing.assert_allclose(bridge.end, stop.landings[0])
        mesh = bridge.surface
        xy = mesh.vertices[:, :2]
        self.assertAlmostEqual(
            shapely.union_all(shapely.polygons(xy[mesh.triangles])).area, 0.32
        )
        self.assertEqual(list(world), ["paving"])
        np.testing.assert_array_equal(before, world["paving"][0])
        _, other = _station()
        with self.assertRaises(ValueError):
            world.boarding_bridge(other, 0)

    def test_interior_ridge_sets_the_limiting_slope(self):
        world, stop = _station(start=0.20, ridge=0.006)
        mesh = world.boarding_bridge(stop, 0).surface
        g = _face_gradients(mesh.vertices[:, :2], mesh.triangles, mesh.vertices[:, 2])
        # The off-edge ridge is 0.10 m from the nominal contact.
        self.assertAlmostEqual(g[:, 0].min(), -0.061)
        self.assertAlmostEqual(g[:, 0].max(), 0.021)
        self.assertLessEqual(abs(g[:, 1]).max(), 0.02)

    def test_use_first_fitting_extension_before_the_turn(self):
        world, stop = _station(level=-0.041)
        bridge = world.boarding_bridge(stop, 0)
        np.testing.assert_allclose(bridge.end, [0.55, 0.0, -0.041])
        self.assertAlmostEqual(stop.landings[0, 0], 0.4)

    def test_refuse_void_obstruction_crossfall_or_excessive_reach(self):
        for params in (
            {"start": 0.39},
            {"ceiling": 1.95},
            {"crossfall": 0.03},
            {"level": -0.05},
            {"ridge": 0.04},
        ):
            with self.subTest(**params):
                world, stop = _station(**params)
                self.assertIsNone(world.boarding_bridge(stop, 0))
