"""Fit room contents to the same openings seen from the street."""

import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.facade import (
    MIN_UPPER_STOREY_M,
    OFFICE,
    SCHOOL,
    FacadeView,
    draw_facade,
    facade_bands,
)
from outshine.architecture.buildings.interiors.window_views import draw_window_rooms
from outshine.architecture.buildings.interiors.workspaces import AISLE_M
from outshine.geometry.mesh_buffers import MeshBuffers


def room(use, depth=5, entry=False):
    meshes = MeshBuffers()
    opening = (0.5, 0 if entry else 0.7, 2.7, 2.2)
    glazed = draw_window_rooms(
        meshes,
        [opening, (3.7, 0.7, 5.9, 2.2)],
        np.zeros(2),
        np.array([1, 0]),
        np.array([0, -1]),
        2,
        3.1,
        shapely.box(0, 0, 7, depth),
        family=use,
        doorway=opening if entry else None,
    )
    assert len(glazed) == 2
    meshes.pack()
    return meshes


class Workspaces(unittest.TestCase):
    def test_desk_rows_leave_side_and_cross_aisles(self):
        for use in (SCHOOL, OFFICE):
            mesh = room(use)
            floor = mesh["interior floor"][0]
            for material in ("interior joinery", "painted iron", "timber louvre"):
                parts = mesh[material][0].reshape(-1, 8, 3)
                for part in parts:
                    self.assertTrue(
                        (part.min(axis=0) >= floor.min(axis=0) - 1e-8).all()
                    )
                    if part[:, 1].min() > 2.8:
                        continue
                    self.assertLessEqual(part[:, 0].max(), floor[:, 0].max() - AISLE_M)
                    self.assertLessEqual(
                        part[:, 1].max(), floor[:, 1].max() - AISLE_M - 0.13
                    )
            self.assertEqual("ivory enamel" in mesh, use == SCHOOL)
            self.assertEqual("green enamel" in mesh, use == OFFICE)

    def test_shallow_and_entry_rooms_omit_seating(self):
        for use in (SCHOOL, OFFICE):
            self.assertNotIn("timber louvre", room(use, depth=2))
            self.assertNotIn("timber louvre", room(use, entry=True))

    def test_lobby_height_uses_only_spare_headroom(self):
        for height in np.arange(4.6, 10, 0.05):
            bands = list(facade_bands(10, height, 3, True, OFFICE))
            for _, band in bands:
                self.assertGreaterEqual(band.cell_size_m[1], MIN_UPPER_STOREY_M - 1e-8)
            self.assertAlmostEqual(sum(band.height_m for _, band in bands), height)

    def test_ground_and_upper_bays_share_the_programme(self):
        for use, finish in ((OFFICE, "green enamel"), (SCHOOL, "ivory enamel")):
            mesh = MeshBuffers()
            draw_facade(
                mesh,
                np.zeros(2),
                np.array([10.2, 0]),
                0,
                5.0,
                FacadeView((5, -8)),
                grounded=True,
                bays=True,
                windows=use,
                room_footprint=shapely.box(0, 0, 10.2, 9),
            )
            z = np.asarray(mesh[finish][0])[:, 2]
            self.assertLess(z.min(), 2)
            self.assertGreater(z.max(), 3.7)
