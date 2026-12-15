"""Fit room contents to the same openings seen from the street."""

import unittest
from types import SimpleNamespace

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
from outshine.architecture.site_plan import ArchitecturePlan
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.palette import ENTRANCE_LIGHT_LENS
from outshine.world.architecture_lights import architecture_spotlights


def room(use, depth=5, entry=False, lights=None):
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
        entrance_light_seats=lights,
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

    def test_task_lighting_is_attached_to_fitted_desk_rows(self):
        frame = SimpleNamespace(lat=47, lon=10, metres=(75000, 111000), datum=400)
        for use in (SCHOOL, OFFICE):
            fixtures = []
            mesh = room(use, lights=fixtures)
            lenses = mesh[ENTRANCE_LIGHT_LENS][0].reshape(-1, 8, 3)
            plan = ArchitecturePlan(task_lights=tuple(fixtures))
            lights = architecture_spotlights(frame, plan, exterior_level=0)
            self.assertGreater(len(lights), 0)
            for light, fixture, lens in zip(lights, fixtures, lenses, strict=True):
                np.testing.assert_allclose(lens.mean(axis=0)[:2], fixture.position[:2])
                self.assertLess(fixture.position[2], lens[:, 2].min())
                np.testing.assert_allclose(light.direction, (0, 0, -1), atol=1e-10)
                desk = mesh["interior floor"][0][0, 2] + 0.75
                self.assertAlmostEqual(
                    light.intensity_cd / (fixture.position[2] - desk) ** 2, 500
                )
            shallow = []
            room(use, depth=2, lights=shallow)
            self.assertFalse(shallow)

    def test_lobby_height_uses_only_spare_headroom(self):
        for height in np.arange(4.6, 10, 0.05):
            bands = list(facade_bands(10, height, 3, True, OFFICE))
            for _, band in bands:
                self.assertGreaterEqual(band.cell_size_m[1], MIN_UPPER_STOREY_M - 1e-8)
            self.assertAlmostEqual(sum(band.height_m for _, band in bands), height)

    def test_ground_and_upper_bays_share_the_programme(self):
        for use, finish in ((OFFICE, "green enamel"), (SCHOOL, "ivory enamel")):
            mesh = MeshBuffers()
            lamps = []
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
                lights=lamps,
                room_footprint=shapely.box(0, 0, 10.2, 9),
            )
            self.assertEqual(len({lamp.position[2] for lamp in lamps}), 2)
            z = np.asarray(mesh[finish][0])[:, 2]
            self.assertLess(z.min(), 2)
            self.assertGreater(z.max(), 3.7)
