import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.display_awnings import draw_display_awnings
from outshine.architecture.buildings.entrances import Frontage
from outshine.architecture.buildings.facade import draw_facade
from outshine.architecture.buildings.facade_layout import OFFICE, SCHOOL, FacadeView
from outshine.architecture.buildings.facade_site import FacadeSite
from outshine.architecture.buildings.street_facade import draw_street_storey
from outshine.architecture.transport.bus_platforms import PEDESTRIAN_HEADROOM_M
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.wall_ground import WallGround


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

    def test_only_public_displays_receive_canvas(self):
        for use in ("shop", None):
            mesh = MeshBuffers()
            entry = Frontage(0, 6, 0, shapely.box(5, -3, 7, 0), False, public_use=use)
            draw_street_storey(
                mesh,
                np.zeros(2),
                np.array([8, 0]),
                0,
                3.35,
                "wall",
                FacadeView((4, -7)),
                None,
                entry,
                facade_site=FacadeSite(
                    shapely.STRtree([]), 1, entry.station, latitude=48
                ),
                wall_ground=self.ground(0),
            )
            mesh.pack()
            self.assertEqual("awning canvas" in mesh, use == "shop")

    def ground(self, level):
        return WallGround(
            {
                "ground": (
                    [(-1, -3, level), (8, -3, level), (8, 0, 0), (-1, 0, 0)],
                    [[0, 1, 2], [0, 2, 3]],
                )
            }
        )

    def display(self, *, obstacles=(), entrance=None, level=0, latitude=48, top=3.35):
        mesh = MeshBuffers()
        ground = self.ground(level)
        site = FacadeSite(shapely.STRtree(obstacles), 1, entrance, latitude=latitude)
        draw_display_awnings(
            mesh,
            site,
            ground,
            {(1, 0.32, 4, 2.63): "restaurant"},
            shapely.box(0, 0, 5, top),
            np.zeros(2),
            np.array([1, 0]),
            np.array([0, -1]),
            0,
        )
        mesh.pack()
        return mesh

    def test_display_shade_follows_sun_and_leaves_door_and_return_clear(self):
        self.assertIn("ochre canvas", self.display())
        self.assertFalse(self.display(latitude=-48))
        self.assertFalse(self.display(entrance=4.5))
        self.assertFalse(self.display(obstacles=[shapely.box(3, -2, 6, -1)]))
        self.assertFalse(self.display(top=2.9))

    def test_display_shade_clears_rising_ground_or_stays_off_the_wall(self):
        self.assertFalse(self.display(level=1.2))
        mesh = self.display(level=0.6, top=4)
        for name in ("painted iron", "ochre canvas", "awning canvas"):
            points = mesh[name][0]
            clearance = points[:, 2] + points[:, 1] * 0.2
            self.assertGreaterEqual(clearance.min(), PEDESTRIAN_HEADROOM_M - 1e-6)
