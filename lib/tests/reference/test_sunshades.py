import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.facade import (
    OFFICE,
    SCHOOL,
    FacadeView,
    draw_facade,
)
from outshine.architecture.buildings.facade_site import FacadeSite
from outshine.architecture.buildings.street_facade import draw_street_storey
from outshine.architecture.transport.bus_platforms import PEDESTRIAN_HEADROOM_M
from outshine.geometry.mesh_buffers import MeshBuffers


class Sunshades(unittest.TestCase):
    def elevation(
        self, latitude, *, east=False, obstacles=(), entrance=None, family=OFFICE
    ):
        site = FacadeSite(shapely.STRtree(obstacles), 0, entrance, latitude=latitude)
        meshes = MeshBuffers()
        draw_facade(
            meshes,
            np.zeros(2),
            np.array([0, 10.2] if east else [10.2, 0]),
            3,
            6.2,
            FacadeView((6, -6)),
            grounded=False,
            bays=True,
            windows=family,
            facade_site=site,
        )
        meshes.pack()
        return meshes

    def test_shaded_elevation_keeps_clear_glazing(self):
        for family in (SCHOOL, OFFICE):
            self.assertNotIn("timber louvre", self.elevation(-48, family=family))
            sunny = self.elevation(48, family=family)
            blades = sunny["timber louvre"][0].reshape(-1, 8, 3)
            self.assertGreater(len(blades), 3)
            for blade in blades:
                self.assertLess(blade[4:, 2].max(), blade[:4, 2].max())
                self.assertLessEqual(blade[:, 1].max(), -0.25)
            rails = sunny["painted iron"][0]
            self.assertGreater(rails[:, 2].min(), 5)

    def test_east_fins_flank_the_opening_in_both_hemispheres(self):
        for latitude in (35, -35):
            mesh = self.elevation(latitude, east=True)
            rails = mesh["painted iron"][0].reshape(-1, 8, 3)
            fins = [part for part in rails if part[:, 0].max() > 0.25]
            self.assertEqual(len(fins), 6)
            for fin in fins:
                self.assertGreater(np.ptp(fin[:, 2]), 1.8)
                self.assertLess(fin[:, 0].min(), 0)
                self.assertGreater(fin[:, 0].max(), 0.5)

    def test_adjacent_wing_and_entrance_only_remove_affected_bays(self):
        mesh = self.elevation(48, obstacles=[shapely.box(0, -2, 3, -0.6)], entrance=8.5)
        blades = mesh["timber louvre"][0]
        self.assertGreater(blades[:, 0].min(), 3.4)
        self.assertLess(blades[:, 0].max(), 6.8)

    def test_street_projection_preserves_headroom(self):
        meshes = MeshBuffers()
        draw_street_storey(
            meshes,
            np.zeros(2),
            np.array([10.2, 0]),
            0,
            3.35,
            "wall",
            FacadeView((5, -7)),
            None,
            None,
            windows=OFFICE,
            facade_site=FacadeSite(shapely.STRtree([]), 1, latitude=48),
        )
        meshes.pack()
        for name in ("timber louvre", "painted iron"):
            self.assertGreaterEqual(meshes[name][0][:, 2].min(), PEDESTRIAN_HEADROOM_M)
