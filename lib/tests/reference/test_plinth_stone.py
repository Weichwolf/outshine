import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import building_walls
from outshine.architecture.buildings.building_foundations import BuildingFoundation
from outshine.architecture.buildings.entrances import (
    APPROACH_WIDTH_M,
    EntranceFloor,
    Frontage,
)
from outshine.architecture.buildings.facade_layout import (
    SILL_MARGIN_M,
    STANDARD,
    FacadeView,
)
from outshine.architecture.buildings.facade_site import FacadeSite, facade_site
from outshine.architecture.buildings.hillside import HEAD_DEPTH_M
from outshine.architecture.buildings.plinth_stone import CAP_HEIGHT_M, JOINT_M
from outshine.architecture.buildings.storefront import DISPLAY_SILL_M, PANEL_BASE_M
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.wall_ground import WallGround


class PlinthStone(unittest.TestCase):
    def wall_mesh(
        self, *, entry=None, neighbour=None, eye=(6, -8), grade=None, height=10
    ):
        plan = shapely.Polygon([(0, 0), (12, 0), (12, 9), (0, 9)])
        ground = WallGround.from_triangles(
            np.array([[[-20.0, -20, -6], [50, -20, 1], [-20, 50, -6]]])
        )
        if grade is not None:
            ground = WallGround.from_triangles(
                np.array([[[-20.0, -20, grade], [50, -20, grade], [-20, 50, grade]]])
            )
        buildings = shapely.STRtree([plan, neighbour])
        site = FacadeSite(buildings, 19)
        if entry and (entry.public_entry or entry.low):
            form = SimpleNamespace(
                top=height,
                bottom=0,
                minimum_height=0,
                passages=(),
                station=None,
                polygon=plan,
                windows=STANDARD,
            )
            site = facade_site(
                form,
                {"building": "retail" if entry.public_entry else "house", "id": 19},
                buildings,
                entry=entry,
            )

        mesh = MeshBuffers()
        building_walls(
            mesh,
            plan,
            0,
            height,
            FacadeView(eye),
            (),
            BuildingFoundation(plan, -0.5, -8, 0),
            grounded=True,
            wall="wall",
            street=height >= 6.4,
            facade_site=site,
            front=entry,
            wall_ground=ground,
        )
        mesh.pack()
        return mesh

    def frontage(self, **kwargs):
        mesh = self.wall_mesh(**kwargs)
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

    def test_ramp_return_at_the_wall_shortens_the_course(self):
        ramp = EntranceFloor(
            shapely.box(7, -1, 9, -0.02), np.array([7, 0]), 0, np.array([0.02, 0])
        )
        door = Frontage(0, 6, 0, shapely.box(5, -2, 7, 0), True, ramp=(ramp,))
        x = self.frontage(entry=door, height=5, grade=-0.2)[:, 0]
        self.assertAlmostEqual(x[x > 6].min(), 9 + JOINT_M)

    def test_shopfront_coping_stays_below_panels_and_glass(self):
        door = Frontage(0, 6, 0, shapely.box(5, -2, 7, 0), False, public_use="cafe")
        mesh = self.wall_mesh(entry=door, grade=-0.2)
        blocks = mesh["plinth stone"][0]
        self.assertTrue(np.all(blocks[:, 1] < 0.01))
        self.assertTrue(np.all(np.abs(blocks[:, 0] - 6) > APPROACH_WIDTH_M / 2))
        top = blocks[:, 2].max() + CAP_HEIGHT_M
        self.assertAlmostEqual(top, PANEL_BASE_M - JOINT_M)
        self.assertLess(top, DISPLAY_SILL_M - SILL_MARGIN_M)
        self.assertGreaterEqual(mesh["painted iron"][0][:, 1].min(), 0)
        trim = mesh["street trim"][0]
        cap = trim[(trim[:, 1] < 0) & (trim[:, 2] < 1)]
        self.assertAlmostEqual(cap[:, 2].max(), top)

    def test_low_house_keeps_a_continuous_course_clear_of_the_door(self):
        door = Frontage(0, 6, 0, shapely.box(5, -2, 7, 0), True)
        mesh = self.wall_mesh(entry=door, grade=-0.2, height=5)
        blocks = mesh["plinth stone"][0]
        self.assertTrue(np.all(blocks[:, 1] < 0.01))
        self.assertTrue(np.all(np.abs(blocks[:, 0] - 6) > APPROACH_WIDTH_M / 2))
        sills = mesh["window sill"][0]
        beside = np.abs(sills[:, 0] - door.station) > APPROACH_WIDTH_M / 2
        self.assertLess(blocks[:, 2].max() + CAP_HEIGHT_M, sills[beside, 2].min())

    def test_single_storey_cafe_keeps_its_base(self):
        door = Frontage(0, 6, 0, shapely.box(5, -2, 7, 0), False, public_use="cafe")
        mesh = self.wall_mesh(entry=door, grade=-0.5, height=5)
        self.assertIn("plinth stone", mesh)
        self.assertIn("ivory enamel", mesh)

    def test_opposing_wall_and_distant_view(self):
        self.assertFalse(len(self.frontage(neighbour=shapely.box(1, -5, 11, -0.03))))
        self.assertFalse(len(self.frontage(eye=(6, -160))))
