import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import building_walls
from outshine.architecture.buildings.facade_layout import FacadeView
from outshine.architecture.buildings.interiors import FINISHED_FLOOR_M
from outshine.architecture.buildings.interiors.bookcases import (
    draw_bookcase,
    draw_rear_bookcase,
    fit_bookcase,
)
from outshine.architecture.buildings.interiors.curtains import (
    HEM_RIPPLE_M,
    TRACK_OFFSET_M,
)
from outshine.geometry.mesh_buffers import MeshBuffers


class BookcaseTest(unittest.TestCase):
    def test_case_and_activity_fit_an_oblique_room_with_two_curtain_walls(self):
        xy = np.array([[0, 0], [2.9, 0], [2.9, 2.3], [0.2, 2.6]])
        ceiling, bottom = 2.53, 5.4
        room = shapely.Polygon(xy)
        curtains = shapely.LineString(xy[[1, 0, 3]])
        item = fit_bookcase(xy, ceiling)
        for area in item["footprint"], item["activity"]:
            self.assertTrue(room.contains_properly(area))
            self.assertGreater(curtains.distance(area), TRACK_OFFSET_M + HEM_RIPPLE_M)
        self.assertEqual(item["footprint"].intersection(item["activity"]).area, 0)
        mesh = MeshBuffers()
        draw_bookcase(mesh, item, bottom, 0)
        vertices = np.vstack([part[0] for part in mesh.values()])
        self.assertTrue(
            shapely.covers(
                item["footprint"].buffer(1e-8), shapely.points(vertices[:, :2])
            ).all()
        )
        self.assertAlmostEqual(vertices[:, 2].min(), bottom + FINISHED_FLOOR_M)
        self.assertLess(vertices[:, 2].max(), bottom + ceiling)
        wood = np.asarray(mesh["interior joinery"][0])
        for cover in ("book linen", "book cloth"):
            volumes = np.asarray(mesh[cover][0]).reshape(-1, 8, 3)
            for book in volumes:
                self.assertTrue(np.isclose(wood[:, 2], book[:, 2].min()).any())

    def test_rear_storage_stays_out_of_the_door_axis(self):
        room = np.array([[0, -0.18], [6, -0.18], [6, -2.3], [0, -2.3]])
        openings = [(0.3, 0.8, 2.9, 2.4), (3.5, FINISHED_FLOOR_M, 5.6, 2.35)]
        heights = set()
        for seed in (1, 4097, 8194):
            mesh = MeshBuffers()
            self.assertTrue(
                draw_rear_bookcase(
                    mesh,
                    room,
                    openings,
                    np.zeros(2),
                    np.array([1, 0]),
                    np.array([0, -1]),
                    0,
                    2.5,
                    seed,
                )
            )
            points = np.vstack([part[0] for part in mesh.values()])
            self.assertLess(points[:, 0].max(), 3.5)
            self.assertGreater(points[:, 1].min(), 1.1)
            heights.add(points[:, 2].max())
        self.assertEqual(len(heights), 3)

    def test_books_stay_in_the_same_corner_as_the_eye_moves(self):
        footprint = shapely.box(0, 0, 14, 12)

        def near_corner(eye):
            mesh = MeshBuffers()
            building_walls(
                mesh,
                footprint,
                0,
                6.55,
                FacadeView(eye),
                [],
                grounded=True,
                wall="wall",
            )
            books = np.asarray(mesh["book cloth"][0])
            return books[(books[:, 0] < 3) & (books[:, 1] < 3)]

        left = near_corner((-7, 5))
        self.assertGreater(len(left), 0)
        np.testing.assert_allclose(left, near_corner((6, -7)))

    def test_reduces_width_before_omitting_an_unusable_case(self):
        def case(width):
            return fit_bookcase(
                np.array([[0, 0], [width, 0], [width, width], [0, width]]), 2.7
            )

        self.assertLess(case(1.5)["spec"].width_m, case(3)["spec"].width_m)
        self.assertIsNone(case(1.1))
