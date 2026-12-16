import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import (
    building_form,
    station_envelope,
)
from outshine.architecture.buildings.facade import bay_frames
from outshine.architecture.buildings.facade_coverage import FacadeRepeat
from outshine.architecture.buildings.facade_layout import RIBBON, FacadeView
from outshine.architecture.buildings.rail_station import StationHall
from outshine.geometry.mesh_buffers import MeshBuffers


def station_wing(depth, upper):
    shell = shapely.box(0, 0, 36, 18)
    opening = shapely.box(0, depth, 36, 18)
    source = SimpleNamespace(height=lambda xy: np.zeros(len(xy)))
    form = building_form(
        shell, 0, 8 + upper, source, None, (), "wall", None, windows=RIBBON
    )
    form = replace(form, station=StationHall(opening, opening, 0, 8, roof=shell))
    meshes = MeshBuffers()
    station_envelope(meshes, form, FacadeView((18, -9)), [], None, None)
    meshes.pack()
    return meshes


class StationFrontageTest(unittest.TestCase):
    def test_street_rooms_stop_before_the_platform(self):
        meshes = station_wing(3, 0.5)
        for finish in ("window glazing", "interior floor", "frame"):
            points, _ = meshes[finish]
            self.assertLess(points[:, 1].max(), 3)
        windows, _ = meshes["window glazing"]
        self.assertLess(windows[:, 1].max(), 0.5)

    def test_narrow_support_stays_solid_below_an_occupied_upper_floor(self):
        meshes = station_wing(0.6, 4)
        for finish in ("frame", "glass"):
            points, _ = meshes[finish]
            self.assertGreater(points[:, 2].min(), 8)
        self.assertNotIn("frame", station_wing(0.6, 0.5))

    def test_station_bays_frame_the_glass_without_blocking_the_openings(self):
        meshes = station_wing(3, 0.5)
        windows, faces = meshes["window glazing"]
        panes = shapely.union_all(shapely.polygons(windows[faces][:, :, [0, 2]]))
        for name in ("street trim", "painted iron"):
            vertices, faces = meshes[name]
            self.assertLessEqual(vertices[:, 1].max(), 0.02)
            panels = shapely.polygons(vertices[faces][:, :, [0, 2]])
            elevation = shapely.union_all(panels[shapely.area(panels) > 0])
            self.assertTrue(elevation.disjoint(panes))
            self.assertGreater(len(shapely.get_parts(elevation)), 1)

    def test_slope_masks_the_lower_head_and_attached_wing_masks_the_pier(self):
        repeat = FacadeRepeat(18, 6, 6, 2, 0.6, 0.5)
        exposed = shapely.box(0, 0, 17, 6)
        clear = exposed.difference(shapely.box(0, 0, 8, 2))
        detail = np.full(6, 2)
        frame = dict(bay_frames(repeat, detail, exposed, clear))
        piers, _ = frame["street trim"]
        self.assertLess(piers[:, 0].max(), 17)
        headers, _ = frame["painted iron"]
        self.assertGreater(headers[:, 1].min(), 3)
        self.assertFalse(list(bay_frames(repeat, detail - 1, exposed, clear)))
