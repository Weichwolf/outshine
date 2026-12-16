import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import building_walls
from outshine.architecture.buildings.building_foundations import BuildingFoundation
from outshine.architecture.buildings.entrances import APPROACH_WIDTH_M, Frontage
from outshine.architecture.buildings.facade import SILL_MARGIN_M, FacadeView
from outshine.architecture.buildings.facade_site import FacadeSite
from outshine.architecture.buildings.hillside import HEAD_DEPTH_M
from outshine.architecture.buildings.plinth_stone import JOINT_M
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.wall_ground import WallGround


class PlinthStone(unittest.TestCase):
    def frontage(self, *, entry=None, neighbour=None, eye=(6, -8), grade=None):
        plan = shapely.Polygon([(0, 0), (12, 0), (12, 9), (0, 9)])
        ground = WallGround.from_triangles(
            np.array([[[-20.0, -20, -6], [50, -20, 1], [-20, 50, -6]]])
        )
        if grade is not None:
            ground = WallGround.from_triangles(
                np.array([[[-20.0, -20, grade], [50, -20, grade], [-20, 50, grade]]])
            )
        site = FacadeSite(shapely.STRtree([plan, neighbour]), 19)
        mesh = MeshBuffers()
        building_walls(
            mesh,
            plan,
            0,
            10,
            FacadeView(eye),
            (),
            BuildingFoundation(plan, -0.5, -8, 0),
            grounded=True,
            wall="wall",
            street=True,
            facade_site=site,
            front=entry,
            wall_ground=ground,
        )
        mesh.pack()
        if "plinth stone" not in mesh:
            return np.empty((0, 3))
        points = mesh["plinth stone"][0]
        return points[points[:, 1] < 0]

    def test_bond_over_daylight_basement(self):
        points = self.frontage()
        self.assertLess(points[:, 2].min(), -2)
        faces = points.reshape(-1, 4, 3)[:, :, [0, 2]]
        blocks = shapely.box(*faces.min(axis=1).T, *faces.max(axis=1).T)
        for centre in (1.5, 4.5, 7.5, 10.5):
            left, right = centre - 0.63, centre + 0.63
            pane = shapely.box(left, -1.67, right, -HEAD_DEPTH_M)
            sill = shapely.box(
                left - SILL_MARGIN_M,
                -1.67 - SILL_MARGIN_M,
                right + SILL_MARGIN_M,
                -1.67,
            )
            self.assertFalse(shapely.intersects(blocks, pane.union(sill)).any())
            self.assertTrue(shapely.covers(blocks, shapely.Point(centre, -2.1)).any())
        courses = np.unique(points[points[:, 2] > -HEAD_DEPTH_M, 2])
        self.assertEqual(len(courses), 4)
        ends = [points[points[:, 2] == z, 0] for z in courses[::2]]
        self.assertEqual(len(np.intersect1d(*ends)), 2)

    def test_wall_without_daylight_windows_reaches_grade(self):
        points = self.frontage(grade=-0.85)
        self.assertLess(points[:, 2].min(), -0.85)

    def test_off_centre_stair_and_turning_path_leave_two_runs(self):
        approach = shapely.box(3, -2, 5, 0).union(shapely.box(3, -3, 11, -1))
        door = Frontage(0, 4, 0, approach, False, stairs=shapely.box(2.6, -1, 5, -0.02))
        points = self.frontage(entry=door)
        x = points[:, 0]
        self.assertAlmostEqual(x[x < 4].max(), 2.6 - JOINT_M)
        self.assertAlmostEqual(x[x > 4].min(), 4 + APPROACH_WIDTH_M / 2 + JOINT_M)
        right = self.frontage(entry=door, neighbour=shapely.box(1, -5, 2, -0.03))
        self.assertGreater(right[:, 0].min(), 5)

    def test_skip_public_glazing_and_opposing_wall(self):
        door = Frontage(0, 6, 0, shapely.box(5, -2, 7, 0), False, public_use="cafe")
        self.assertFalse(len(self.frontage(entry=door)))
        self.assertFalse(len(self.frontage(neighbour=shapely.box(1, -5, 11, -0.03))))
        self.assertFalse(len(self.frontage(eye=(6, -160))))
