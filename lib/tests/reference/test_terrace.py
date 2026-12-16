import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.facade_layout import FacadeView
from outshine.architecture.buildings.facade_site import FacadeSite
from outshine.architecture.buildings.interiors import FINISHED_FLOOR_M
from outshine.architecture.buildings.roof_edges import draw_roof_terrace
from outshine.architecture.buildings.setback import Setback
from outshine.architecture.buildings.terrace import (
    draw_terrace_fronts,
    terrace_column,
    terrace_pergola,
)
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.glazing import WINDOW_GLAZING
from outshine.vegetation.trough_plants import trough_plants


class TerraceTest(unittest.TestCase):
    def test_move_to_a_clear_bay_or_leave_the_window(self):
        plan = shapely.box(0, 0, 10.2, 6)
        walk = shapely.box(0, -2, 10.2, 0)
        args = np.zeros(2), np.array([1, 0]), np.array([0, -1]), 10.2, 3.2
        centre = terrace_column(plan, walk, *args)
        self.assertEqual(centre, 1)
        side = terrace_column(plan, walk.difference(shapely.box(4, -1, 6, 0)), *args)
        self.assertEqual(side, 0)
        self.assertIsNone(terrace_column(plan, shapely.box(0, -0.75, 10.2, 0), *args))
        self.assertIsNone(terrace_column(shapely.box(0, 0, 10.2, 0.75), walk, *args))

    def test_pergola_fits_outer_walk_and_keeps_adjacent_returns_clear(self):
        def fit(walk, height=3.2, occupied=None):
            return terrace_pergola(
                walk,
                np.zeros(2),
                np.array([1, 0]),
                np.array([0, -1]),
                10.2,
                height,
                1,
                [] if occupied is None else occupied,
                FacadeView(),
            )

        walk = shapely.box(0, -1.8, 10.2, 0)
        occupied = []
        centre, parts = fit(walk, occupied=occupied)
        np.testing.assert_allclose(centre, [5.1, 0])
        (_, arms, _), (_, blades, _) = parts
        self.assertAlmostEqual(arms[:, 2].max(), 1.65)
        self.assertEqual(arms[:, 2].min(), 0)
        self.assertGreater(arms[:, 1].min(), 2.4)
        self.assertAlmostEqual(arms[:, 1].max(), blades[:, 1].min())
        self.assertLess(blades[:, 1].max(), 3.2 - 0.15)
        self.assertGreater(np.ptp(blades[:, 0]), 9)
        self.assertIsNone(fit(walk, occupied=occupied))
        self.assertIsNone(fit(walk, height=2.7))
        notch = walk.difference(shapely.box(0, -1.8, 3, -0.5))
        _, (_, (_, timber, _)) = fit(notch)
        self.assertLess(np.ptp(timber[:, 0]), 3.4)
        self.assertGreater(np.ptp(timber[:, 0]), 2.1)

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
        glass = np.asarray(mesh[WINDOW_GLAZING][0])
        front = glass[glass[:, 1] < 0.3]
        self.assertAlmostEqual(front[:, 2].min(), 18 + FINISHED_FLOOR_M)
        floors = np.asarray(mesh["interior floor"][0]).reshape(-1, 4, 3)
        self.assertTrue(np.allclose(floors[:, :, 2], front[:, 2].min()))
        self.assertAlmostEqual(floors[:, :, 1].min(), front[:, 1].min())
        inside = shapely.polygons(floors[:, :, :2])
        self.assertTrue(
            shapely.covers(inside, shapely.box(4.05, 0.19, 6.15, 1.1)).any()
        )
        self.assertTrue((np.asarray(mesh["interior joinery"][0])[:, 1] > 1.1).all())
        points, faces = map(np.asarray, mesh["wall"])
        triangles = points[faces]
        facade = triangles[(triangles[:, :, 1] == 0).all(axis=1)]
        surface = shapely.union_all(shapely.polygons(facade[:, :, [0, 2]]))
        self.assertFalse(surface.covers(shapely.Point(5.1, 18.5)))
        self.assertTrue(surface.covers(shapely.Point(1.7, 18.5)))

    def test_corner_suite_shares_two_windows_but_never_the_terrace_door(self):
        for length, shared in ((10.2, True), (6.8, False)):
            plan = shapely.box(0, 0, length, length)
            mesh = MeshBuffers()
            draw_terrace_fronts(
                mesh,
                Setback(plan, 18, False),
                plan.buffer(2).difference(plan),
                SimpleNamespace(top=21.2, wall="wall"),
                FacadeView((-5, -5), 700, 20),
            )
            floors = shapely.polygons(
                np.asarray(mesh["interior floor"][0]).reshape(-1, 4, 3)[:, :, :2]
            )
            panes = np.asarray(mesh[WINDOW_GLAZING][0]).reshape(-1, 4, 3)
            panes = panes[(panes.mean(axis=1)[:, :2] < 3).all(axis=1)]
            if shared:
                self.assertEqual(len(panes), 2)
                centres = shapely.points(panes.mean(axis=1)[:, :2])
                self.assertEqual(
                    sum(
                        shapely.dwithin(room.boundary, centres, 1e-6).all()
                        for room in floors
                    ),
                    1,
                )
                self.assertIn("book linen", mesh)
            else:
                self.assertTrue((panes[:, :, 2].min(axis=1) < 18.1).any())
                self.assertFalse(shapely.covers(floors, shapely.Point(0.2, 0.2)).any())

    def test_narrow_return_keeps_the_corner_room_without_a_curtain_track(self):
        side = 5.5 * np.array([np.cos(np.radians(76)), np.sin(np.radians(76))])
        plan = shapely.Polygon([(0, 0), (13.6, 0), side + (13.6, 0), side])
        mesh = MeshBuffers()
        draw_terrace_fronts(
            mesh,
            Setback(plan, 18, False),
            plan.buffer(2).difference(plan),
            SimpleNamespace(top=21.2, wall="wall"),
            FacadeView((-5, -5), 700, 20),
        )
        floors = shapely.polygons(
            np.asarray(mesh["interior floor"][0]).reshape(-1, 4, 3)[:, :, :2]
        )
        (corner,) = (floor for floor in floors if floor.covers(shapely.Point(0.5, 0.5)))
        panes = np.asarray(mesh[WINDOW_GLAZING][0]).reshape(-1, 4, 3)
        self.assertEqual(
            shapely.dwithin(
                corner.boundary, shapely.points(panes.mean(axis=1)[:, :2]), 1e-6
            ).sum(),
            2,
        )
        if "linen curtain" in mesh:
            linen = np.asarray(mesh["linen curtain"][0])
            self.assertFalse(
                shapely.intersects(corner, shapely.points(linen[:, :2])).any()
            )

    def test_court_and_street_rooms_fit_without_overlapping(self):
        plan = shapely.box(0, 0, 32, 28).difference(shapely.box(7, 6, 25, 22))
        for eye in ((16, 14), (-5, -5)):
            mesh = MeshBuffers()
            draw_terrace_fronts(
                mesh,
                Setback(plan, 18, False),
                plan.buffer(2).difference(plan),
                SimpleNamespace(top=21.2, wall="wall"),
                FacadeView(eye, 700, 20),
            )
            xyz, faces = map(np.asarray, mesh["interior floor"])
            triangles = shapely.polygons(xyz[faces, :2])
            rooms = shapely.union_all(triangles)
            self.assertTrue(plan.contains_properly(rooms))
            self.assertAlmostEqual(rooms.area, shapely.area(triangles).sum())

    def test_distant_terrace_skips_interior_geometry(self):
        mesh = MeshBuffers()
        plan = shapely.box(0, 0, 10.2, 6)
        draw_terrace_fronts(
            mesh,
            Setback(plan, 18, False),
            plan.buffer(2).difference(plan),
            SimpleNamespace(top=21.2, wall="wall"),
            FacadeView((5, -300), 700, 20),
        )
        self.assertNotIn("interior floor", mesh)
        self.assertNotIn(WINDOW_GLAZING, mesh)
        self.assertIn("glass", mesh)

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
