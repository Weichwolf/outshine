"""Street-level dining fits the available frontage and circulation space."""

import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.entrances import STREET_STOREY_M, Frontage
from outshine.architecture.buildings.facade import FacadeView
from outshine.architecture.buildings.street_facade import (
    draw_street_storey,
    street_openings,
)
from outshine.geometry.mesh_buffers import MeshBuffers


def frontage(use):
    return Frontage(0, 8.5, 0, shapely.box(7, -2, 10, 0), False, public_use=use)


def storey(depth, use):
    mesh = MeshBuffers()
    draw_street_storey(
        mesh,
        np.array([0.0, 0]),
        np.array([17.0, 0]),
        0,
        STREET_STOREY_M,
        "wall",
        FacadeView((8, -6)),
        None,
        frontage(use),
        footprint=shapely.box(0, 0, 17, depth),
    )
    mesh.pack()
    return mesh


class DiningTests(unittest.TestCase):
    def test_window_seating_leaves_the_entrance_and_back_aisle_clear(self):
        mesh = storey(9, "cafe")
        wood = mesh["timber louvre"][0]
        door = mesh["entrance door"][0]
        self.assertGreater(np.min(abs(wood[:, 0] - 8.5)), np.max(abs(door[:, 0] - 8.5)))
        counter, faces = mesh["balustrade limestone"]
        spans = counter[faces, 0]
        self.assertTrue(
            np.all(
                (spans.max(axis=1) <= door[:, 0].min())
                | (spans.min(axis=1) >= door[:, 0].max())
            )
        )
        tables = mesh["interior joinery"][0]
        tables = tables[tables[:, 1] < counter[:, 1].min()]
        self.assertGreaterEqual(counter[:, 1].min() - tables[:, 1].max(), 0.95)
        shallow = storey(2.5, "cafe")
        self.assertIn("timber louvre", shallow)
        self.assertNotIn("balustrade limestone", shallow)
        self.assertNotIn("timber louvre", storey(1.9, "cafe"))
        self.assertNotIn("timber louvre", storey(9, "shop"))

    def test_only_the_entrance_room_gets_coffee_equipment(self):
        mesh = storey(9, "cafe")
        counters = mesh["balustrade limestone"][0]
        steel = mesh["stainless steel"][0]
        equipment = steel[steel[:, 1] > 1]
        door = mesh["entrance door"][0][:, 0].mean()
        self.assertLess(counters[:, 0].min(), door)
        self.assertGreater(counters[:, 0].max(), door)
        self.assertTrue(len(equipment))
        self.assertTrue(
            np.all(equipment[:, 0] < door) or np.all(equipment[:, 0] > door)
        )

    def test_restaurant_only_opens_the_bays_near_its_door(self):
        def glass(use):
            return [
                rect
                for rect, material, _ in street_openings(
                    34, STREET_STOREY_M, [2] * 10, frontage(use), 0
                )
                if material == "glass"
            ]

        residential, restaurant = glass(None), glass("restaurant")
        self.assertEqual(residential[-1], restaurant[-1])
        self.assertLess(restaurant[1][1], residential[1][1])
        self.assertGreater(restaurant[1][2], residential[1][2])
