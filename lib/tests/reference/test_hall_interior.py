import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import building_walls
from outshine.architecture.buildings.entrances import Frontage
from outshine.architecture.buildings.facade import HALL, FacadeView
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.palette import WINDOW_GLAZING
from shapely.affinity import rotate


def build(plan, eye, **kwargs):
    mesh = MeshBuffers()
    building_walls(
        mesh,
        plan,
        0,
        5,
        FacadeView(eye),
        [],
        grounded=True,
        wall="wall",
        windows=HALL,
        **kwargs,
    )
    mesh.pack()
    return mesh


class HallInteriorTests(unittest.TestCase):
    def test_common_floor_and_roof_stop_at_the_court(self):
        plan = rotate(
            shapely.box(0, 0, 68, 34).difference(shapely.box(15, 10, 41, 26)), 29
        )
        mesh = build(plan, (15, -6))
        self.assertIn(WINDOW_GLAZING, mesh)
        self.assertNotIn("interior joinery", mesh)
        for surface in ("interior floor", "interior plaster"):
            points, faces = mesh[surface]
            triangles = shapely.polygons(points[faces][:, :, :2])
            self.assertAlmostEqual(shapely.area(triangles).sum(), plan.area)
            self.assertAlmostEqual(
                shapely.union_all(triangles).symmetric_difference(plan).area, 0
            )
        beams, faces = mesh["painted iron"]
        self.assertTrue(plan.contains(shapely.MultiPoint(beams[:, :2])))
        for triangle in beams[faces]:
            self.assertTrue(
                plan.covers(shapely.MultiPoint(triangle[:, :2]).convex_hull)
            )
        self.assertAlmostEqual(
            beams[:, 2].max(), mesh["interior plaster"][0][:, 2].min()
        )

    def test_posts_bear_on_floor_and_leave_entry_free(self):
        plan = shapely.Polygon([(0, 0), (68, 0), (68, 34), (0, 34)])
        front = Frontage(
            0, 6.8, 0, shapely.box(5, -2, 8, 0), False, public_use="library"
        )
        seats = []
        mesh = build(plan, (7, -6), front=front, entrance_light_seats=seats)
        self.assertEqual(len(seats), 1)
        beams = mesh["painted iron"][0]
        trim = mesh["street trim"][0]
        posts = trim[shapely.contains_xy(plan, trim[:, 0], trim[:, 1])]
        self.assertGreater(len(posts), 0)
        self.assertAlmostEqual(posts[:, 2].min(), mesh["interior floor"][0][:, 2].min())
        self.assertAlmostEqual(posts[:, 2].max(), beams[:, 2].min())
        access = shapely.box(5.8, 0, 7.8, 3)
        self.assertFalse(shapely.intersects_xy(access, posts[:, 0], posts[:, 1]).any())
        self.assertTrue(np.any((abs(posts[:, 0] - 6.8) < 0.2) & (posts[:, 1] > 3)))

    def test_no_detail_without_resolved_glazing(self):
        mesh = build(shapely.box(0, 0, 68, 34), (34, -300))
        self.assertNotIn("interior floor", mesh)
        self.assertNotIn("painted iron", mesh)
