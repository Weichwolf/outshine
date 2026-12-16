import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import building_walls
from outshine.architecture.buildings.facade_layout import FacadeView
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.glazing import WINDOW_GLAZING


class CornerRoomTest(unittest.TestCase):
    def upper_floor(self, eye, *, skew=0, blocked=False):
        footprint = shapely.Polygon([(0, 0), (14, 0), (14 + skew, 12), (skew, 12)])
        meshes = MeshBuffers()

        def obstruction(a, b):
            if np.allclose(b, [0, 0]):
                return shapely.box(8, 3.35, 14, 7)

        building_walls(
            meshes,
            footprint,
            0,
            6.55,
            FacadeView(eye),
            [],
            grounded=True,
            street=False,
            wall="wall",
            blocked_openings=obstruction if blocked else None,
        )
        floors = np.asarray(meshes["interior floor"][0]).reshape(-1, 4, 3)
        plans = shapely.polygons(floors[floors[:, 0, 2] > 3.35, :, :2])
        for i, plan in enumerate(plans):
            self.assertTrue(footprint.contains_properly(plan))
            self.assertTrue(shapely.disjoint(plan, plans[:i]).all())
        panes = np.asarray(meshes[WINDOW_GLAZING][0]).reshape(-1, 4, 3)
        centres = panes.mean(axis=1)
        return plans, centres[
            (centres[:, 2] > 3.35) & (np.linalg.norm(centres[:, :2], axis=1) < 3), :2
        ]

    def test_two_panes_light_the_same_room_around_a_corner(self):
        for skew in (0, 1, -0.4):
            reference = None
            for eye in ((-6, -7), (6, -7), (-7, 5)):
                plans, panes = self.upper_floor(eye, skew=skew)
                self.assertEqual(len(panes), 2)
                rooms = [
                    plan
                    for plan in plans
                    if all(
                        plan.boundary.distance(shapely.Point(p)) < 1e-6 for p in panes
                    )
                ]
                self.assertEqual(len(rooms), 1)
                if reference is not None:
                    self.assertTrue(rooms[0].equals(reference))
                reference = rooms[0]

    def test_obstruction_prevents_a_shared_corner(self):
        _, panes = self.upper_floor((-6, -7), blocked=True)
        self.assertLess(len(panes), 2)
