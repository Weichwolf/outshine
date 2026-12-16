import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.entrances import DOOR_WIDTH_M, Frontage
from outshine.architecture.buildings.facade_layout import FacadeView
from outshine.architecture.buildings.facade_site import FacadeSite
from outshine.architecture.buildings.street_facade import draw_street_storey
from outshine.geometry.mesh_buffers import MeshBuffers


class EntryStations(unittest.TestCase):
    def frontage(self, *, station=4, use=None, exposed=None):
        mesh = MeshBuffers()
        entry = Frontage(
            0,
            station,
            2.36,
            shapely.box(station - 1, -3, station + 1, 0),
            False,
            risers=4,
            public_use=use,
        )
        draw_street_storey(
            mesh,
            np.zeros(2),
            np.array([8, 0]),
            3,
            6.35,
            "wall",
            FacadeView((4, -5)),
            exposed,
            entry,
            facade_site=FacadeSite(shapely.STRtree([]), 0, station),
        )
        mesh.pack()
        return mesh

    def test_station_fits_between_door_and_stair_guard(self):
        mesh = self.frontage()
        casing = mesh["green enamel #375750"][0].reshape(-1, 8, 3)
        edge = 4 + DOOR_WIDTH_M / 2
        left, right, header = casing
        self.assertAlmostEqual(left[:, 0].max(), 4 - DOOR_WIDTH_M / 2)
        self.assertAlmostEqual(right[:, 0].min(), edge)
        self.assertAlmostEqual(header[:, 2].min(), right[:, 2].max())
        guard = mesh["painted iron"][0]
        self.assertLess(right[:, 0].max(), guard[guard[:, 0] > 4, 0].min())
        names = mesh["ivory enamel"][0]
        self.assertGreater(names[:, 0].min(), edge)
        self.assertLess(names[:, 0].max(), right[:, 0].max())
        self.assertGreater(names[:, 2].min(), 4)
        self.assertLess(names[:, 2].max(), 4.3)

    def test_window_return_and_shop_omit_residential_surround(self):
        for mesh in (
            self.frontage(station=0.75),
            self.frontage(use="shop"),
            self.frontage(exposed=shapely.box(0, 3, 4.8, 6.35)),
        ):
            self.assertIn("entrance door", mesh)
            self.assertNotIn("green enamel #375750", mesh)
