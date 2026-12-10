import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bridge_junctions import BridgeJunction
from outshine.architecture.transport.pavement_assembly import join_profiled_pavement
from outshine.architecture.transport.profile_junction_surface import (
    ProfileJunctionWindow,
)
from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble


def pavement(west, south, east, north, intercept=0.0):
    area = shapely.box(west, south, east, north)
    xy = shapely.get_coordinates(area)[:-1]
    return BridgeJunction(
        area, Mesh(np.c_[xy, intercept + 0.03 * xy[:, 0]], [[0, 1, 2], [0, 2, 3]])
    )


class PavementAssemblyTest(unittest.TestCase):
    def test_ground_lane_markings_follow_the_road_and_leave_a_junction_clear(self):
        main = shapely.LineString([(-43, 0), (43, 0)])
        crossing = shapely.LineString([(0, -40), (0, 40)])
        unmarked = shapely.LineString([(-43, 14), (43, 14)])
        tags = {"class": "secondary", "surface": "paved"}
        source = SimpleNamespace(
            height=lambda xy: 0.03 * xy[:, 0] - 0.04 * xy[:, 1],
            features=[
                ("transportation", main, tags),
                ("transportation", crossing, {"class": "minor", "surface": "paved"}),
                ("transportation", unmarked, tags | {"lane_markings": "no"}),
            ],
        )
        for radius in (21, 40):
            world = assemble(source, radius)
            paint = indexed_surface_elevations(world["pavement paint"])
            road = indexed_surface_elevations(world.ground_pavement("road"))
            active = [[-15, 0], [12, 0]]
            np.testing.assert_allclose(paint(active) - road(active), 0.008, atol=2e-6)
            self.assertFalse(np.isfinite(paint([[-20, 0], [2.5, 0], [12, 14]])).any())

    def test_route_keeps_both_junctions_in_one_continuous_mesh(self):
        road = pavement(-25, -2, 25, 2)
        west = pavement(-18, -4, -7, 4)
        east = pavement(7, -4, 18, 4)
        windows = (
            (ProfileJunctionWindow((0,), west.footprint, 0.08), west),
            (ProfileJunctionWindow((0,), east.footprint, 0.08), east),
        )
        result = join_profiled_pavement({0: road.mesh}, windows)
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result.footprint.area, 288)
        xy = np.c_[np.linspace(-25.0, 25.0, 201), np.zeros(201)]
        heights = SurfaceSampler(result.mesh, xy_tolerance_m=2e-6).partition_heights(xy)
        self.assertTrue(np.isfinite(heights).all())
        np.testing.assert_allclose(heights, 0.03 * xy[:, 0], atol=2e-6)

    def test_rejects_a_discontinuous_patch_or_unowned_overlap(self):
        road = pavement(-20, -2, 20, 2)
        raised = pavement(-6, -5, 6, 5, intercept=0.15)
        window = ProfileJunctionWindow((0,), raised.footprint, 0.08)
        self.assertIsNone(join_profiled_pavement({0: road.mesh}, ((window, raised),)))
        other_road = pavement(-2, -20, 2, 20)
        self.assertIsNone(
            join_profiled_pavement({0: road.mesh, 1: other_road.mesh}, ())
        )

    def test_checks_inserted_seam_vertices_against_both_original_faces(self):
        left = pavement(-5, -2, 0, 2)
        xy = np.array([(0, -2), (5, -2), (5, 0), (0, 0), (5, 2), (0, 2)])
        faces = [[0, 1, 2], [0, 2, 3], [3, 2, 4], [3, 4, 5]]
        z = 0.03 * xy[:, 0]
        joined = join_profiled_pavement(
            {0: left.mesh, 1: Mesh(np.c_[xy, z], faces)}, ()
        )
        self.assertIsNotNone(joined)
        z[3] = 0.15
        self.assertIsNone(
            join_profiled_pavement({0: left.mesh, 1: Mesh(np.c_[xy, z], faces)}, ())
        )
