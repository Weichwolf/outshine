import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.entrance_walks import EntranceWalk
from outshine.architecture.buildings.entrances import Frontage, pave_entrances
from outshine.architecture.transport.ground_crosswalks import GroundCrosswalk
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.polygons import mesh_footprint
from outshine.terrain.ground_surface import cut_terrain
from outshine.terrain.support_products import SupportProducts
from outshine.world.entrance_connections import connect_entrances


def panel(area, height=0.0):
    xy = shapely.get_coordinates(area)[:4]
    return np.c_[xy, np.broadcast_to(height, 4)], np.array([[0, 1, 2], [0, 2, 3]])


class EntranceConnectionTest(unittest.TestCase):
    def setUp(self):
        self.house = shapely.box(2.4, 6, 12, 14)
        self.stair = shapely.Polygon([(2.4, 9), (2.4, 11), (0.2, 11), (0.2, 9)])
        landing = shapely.box(-1, 9.2, 0.2, 10.8)
        self.front = Frontage(
            0,
            4,
            0.06,
            self.stair.union(landing),
            False,
            stairs=self.stair,
            walk=EntranceWalk(
                landing,
                Mesh(*panel(landing, [0.06, 0.06, 0, 0])),
                shapely.LineString([(-1, 9.2), (-1, 10.8)]),
                (),
            ),
        )
        self.cross = GroundCrosswalk(
            1,
            2,
            shapely.LineString([(-5.8, 0), (0, 0)]),
            shapely.LineString([(-5, 0), (-1, 0)]),
            1.8,
            shapely.box(-5.8, -0.9, 0, 0.9),
            shapely.LineString([(-5, 0, 0), (-1, 0, 0)]),
            "mapped",
            (),
            connected_course=shapely.LineString([(-7, 0), (0, 0)]),
        )
        head = shapely.box(-1, -0.9, 0.6, 0.9)
        self.meshes = MeshBuffers()
        self.meshes.add("sidewalk", *panel(head))
        self.meshes.add("sidewalk", *panel(shapely.box(-9, -4, -5, 14)))
        self.meshes.add(
            "ground", *cut_terrain(*panel(shapely.box(-1, -4, 8, 14)), head)
        )
        self.meshes.add("road", *panel(shapely.box(-5, -4, -1, 14)))
        self.support = SupportProducts(
            ground_pavement_faces={"road": (slice(0, 2),), "sidewalk": (slice(0, 4),)}
        )
        self.site = SimpleNamespace(
            building_entrances={self.house: self.front},
            building_footprints=(self.house,),
            ground_crosswalks=(self.cross,),
            covered_footways=(),
            surface_rail_corridors=(),
            service_access=(),
            parking_stair_access=(),
        )

    def connect(self, water=None):
        if water is None:
            water = shapely.Polygon()
        connect_entrances(self.meshes, self.support, self.site, water)
        return self.site.building_entrances[self.house]

    def test_crossing_reaches_the_stair_toe_and_retains_the_road_and_door(self):
        road = self.meshes["road"]
        front = self.connect()
        self.assertIs(front.stairs, self.stair)
        self.assertIs(road, self.meshes["road"])
        walk = front.walk
        (course,) = walk.courses
        self.assertEqual(course.coords[0], (-7, 0))
        self.assertTrue(front.approach.contains(shapely.get_point(course, -1)))
        floor = self.front.walk.footprint
        levels = walk.mesh.vertices[
            shapely.intersects_xy(floor, *walk.mesh.vertices[:, :2].T), 2
        ]
        self.assertTrue(np.allclose(levels, self.front.ground))
        pave_entrances(self.meshes, self.site.building_entrances)
        self.meshes.pack()
        path = mesh_footprint(self.meshes["paving"])
        self.assertTrue(path.buffer(1e-5).covers(walk.footprint))
        for name in ("ground", "sidewalk"):
            self.assertLess(
                path.intersection(mesh_footprint(self.meshes[name])).area, 1e-5
            )

    def test_water_and_rail_cut_off_the_frontage_without_partial_earthwork(self):
        boundary = shapely.box(-1, 4, 2, 6)
        sidewalk = self.meshes["sidewalk"]
        self.assertIs(self.connect(boundary), self.front)
        self.site.surface_rail_corridors = (boundary,)
        self.assertIs(self.connect(), self.front)
        self.assertIs(self.meshes["sidewalk"], sidewalk)

    def test_existing_through_sidewalk_keeps_its_own_profile(self):
        self.meshes.add("sidewalk", *panel(shapely.box(-1, 0.9, 0.6, 4)))
        self.support.ground_pavement_faces["sidewalk"] = (slice(0, 6),)
        self.assertIs(self.connect(), self.front)

    def test_reverse_source_order_still_meets_the_same_stair(self):
        self.site.ground_crosswalks = (
            replace(
                self.cross,
                course=self.cross.course.reverse(),
                span=self.cross.span.reverse(),
                connected_course=self.cross.connected_course.reverse(),
            ),
        )
        walk = self.connect().walk
        (route,) = walk.courses
        self.assertEqual(route.coords[0], (-7, 0))
        self.assertTrue(self.front.approach.contains(shapely.get_point(route, -1)))

    def test_unmarked_or_already_connected_ports_leave_the_landing_alone(self):
        self.site.ground_crosswalks = (replace(self.cross, marking_evidence=None),)
        self.assertIs(self.connect(), self.front)
        self.site.ground_crosswalks = (
            replace(self.cross, connected_course=shapely.LineString([(-7, 0), (2, 0)])),
        )
        self.assertIs(self.connect(), self.front)
