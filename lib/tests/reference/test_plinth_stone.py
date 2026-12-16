import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import building_walls
from outshine.architecture.buildings.building_foundations import BuildingFoundation
from outshine.architecture.buildings.entrances import Frontage
from outshine.architecture.buildings.facade import FacadeView
from outshine.architecture.buildings.facade_site import FacadeSite
from outshine.architecture.buildings.hillside import HEAD_DEPTH_M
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
        self.assertGreaterEqual(points[:, 2].min(), -HEAD_DEPTH_M)
        courses = np.unique(points[:, 2])
        self.assertEqual(len(courses), 4)
        ends = [points[points[:, 2] == z, 0] for z in courses[::2]]
        self.assertEqual(len(np.intersect1d(*ends)), 2)

    def test_wall_without_daylight_windows_reaches_grade(self):
        points = self.frontage(grade=-0.85)
        self.assertLess(points[:, 2].min(), -0.85)

    def test_avoid_doorway_and_opposing_wall(self):
        door = Frontage(0, 6, 0, shapely.box(5, -2, 7, 0), False)
        self.assertFalse(len(self.frontage(entry=door)))
        self.assertFalse(len(self.frontage(neighbour=shapely.box(1, -5, 11, -0.03))))
        self.assertFalse(len(self.frontage(eye=(6, -160))))
