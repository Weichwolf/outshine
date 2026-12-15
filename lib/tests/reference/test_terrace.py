import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.facade import FacadeView
from outshine.architecture.buildings.facade_site import FacadeSite
from outshine.architecture.buildings.interiors import FINISHED_FLOOR_M
from outshine.architecture.buildings.roof_edges import draw_roof_terrace
from outshine.architecture.buildings.setback import Setback
from outshine.architecture.buildings.terrace import draw_terrace_fronts, terrace_opening
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.vegetation.trough_plants import trough_plants


class TerraceTest(unittest.TestCase):
    def test_move_to_a_clear_bay_or_leave_the_window(self):
        plan = shapely.box(0, 0, 10.2, 6)
        walk = shapely.box(0, -2, 10.2, 0)
        args = np.zeros(2), np.array([1, 0]), np.array([0, -1]), 10.2, 3.2
        centre = terrace_opening(plan, walk, *args)
        self.assertAlmostEqual(centre[0], 5.1 - 1.05)
        side = terrace_opening(plan, walk.difference(shapely.box(4, -1, 6, 0)), *args)
        self.assertLess(side[2], 4)
        self.assertIsNone(terrace_opening(plan, shapely.box(0, -0.75, 10.2, 0), *args))
        self.assertIsNone(terrace_opening(shapely.box(0, 0, 10.2, 0.75), walk, *args))

    def test_glazed_door_replaces_a_window_and_has_a_clear_threshold(self):
        mesh = MeshBuffers()
        storey = Setback(shapely.box(0, 0, 10.2, 6), 18, False)
        walk = shapely.box(-2, -2, 12.2, 8).difference(storey.plan)
        draw_terrace_fronts(
            mesh,
            storey,
            walk,
            SimpleNamespace(top=21.2, wall="wall"),
            FacadeView((5, -5), 700, 20),
        )
        glass = np.asarray(mesh["glass"][0])
        front = glass[glass[:, 1] < 0.3]
        self.assertAlmostEqual(front[:, 2].min(), 18 + FINISHED_FLOOR_M)
        points, faces = map(np.asarray, mesh["wall"])
        triangles = points[faces]
        facade = triangles[(triangles[:, :, 1] == 0).all(axis=1)]
        surface = shapely.union_all(shapely.polygons(facade[:, :, [0, 2]]))
        self.assertFalse(surface.covers(shapely.Point(5.1, 18.5)))
        self.assertTrue(surface.covers(shapely.Point(1.7, 18.5)))

    def test_troughs_rest_on_the_cap_outside_the_walk(self):
        mesh = MeshBuffers()
        footprint = shapely.box(-2, -2, 12, 8)
        storey = Setback(shapely.box(0, 0, 10, 6), 18, False)
        site = FacadeSite(shapely.STRtree([footprint]), 7, planting=trough_plants)
        walk = draw_roof_terrace(
            mesh, footprint, storey, "wall", site, FacadeView((5, -5), 700, 20)
        )
        points = np.asarray(mesh["painted iron"][0])
        self.assertAlmostEqual(points[:, 2].min(), 19.1)
        xy = shapely.points(points[:, :2])
        self.assertTrue(shapely.covers(footprint, xy).all())
        self.assertFalse(shapely.intersects(walk, xy).any())
        self.assertIn("grass blades", mesh)
