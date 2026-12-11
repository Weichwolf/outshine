import unittest
from time import monotonic
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.path_junction_relocation import (
    relocate_path_junctions,
)
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import at_grade_routes, route_area
from outshine.world.geometry_products import LocalGeometry, SupportProducts
from outshine.world.road_path_relocations import (
    keeps_path_relocations,
    retired_path_floors,
)


def _path(identifier, points, **tags):
    return (
        "transportation",
        shapely.LineString(points),
        {"class": "path", "subclass": "cycleway", "surface": "paved", "id": identifier}
        | tags,
    )


class PathJunctionRelocationTest(unittest.TestCase):
    def setUp(self):
        self.ramp = shapely.box(-20, -2, 20, 2)
        self.paths = (
            _path(1, [(-7, 11), (0, 1)], oneway=1),
            _path(2, [(0, 1), (7, 11)], oneway=1),
            _path(3, [(-9, 8), (-3, 8)]),
            _path(4, [(3, 8), (9, 8)]),
        )

    def candidates(self, paths):
        return tuple(
            relocate_path_junctions(
                paths,
                self.ramp,
                self.ramp,
                shapely.Polygon(),
                lambda _: True,
                monotonic() + 2,
            )
        )

    def test_preserves_two_contacts_and_direction(self):
        ((incoming, outgoing),) = self.candidates(self.paths)
        self.assertEqual(
            (incoming.replacement.source, outgoing.replacement.source), (1, 2)
        )
        self.assertEqual(incoming.properties["oneway"], 1)
        self.assertEqual(outgoing.properties["oneway"], 1)
        self.assertEqual(incoming.course.coords[-1], outgoing.course.coords[0])
        self.assertEqual(
            incoming.course.coords[0], incoming.replacement.axis.coords[-1]
        )
        self.assertEqual(
            outgoing.course.coords[-1], outgoing.replacement.axis.coords[-1]
        )
        for move, old_contact in zip((incoming, outgoing), self.paths[2:], strict=True):
            self.assertLess(move.course.distance(old_contact[1]), 1e-7)
            self.assertEqual(
                route_area(move.course, move.width).intersection(self.ramp).area, 0
            )

    def test_preserves_branch_and_rejects_a_new_crossing(self):
        self.assertFalse(self.candidates((*self.paths, _path(5, [(0, 1), (0, -8)]))))
        self.assertFalse(self.candidates((*self.paths, _path(5, [(0, 2.5), (0, 12)]))))

    def test_requires_emitted_full_width_and_usable_grade(self):
        (moves,) = self.candidates(self.paths)
        updated = tuple((move.course, move.properties) for move in moves)
        observed = tuple((shape, tags) for _, shape, tags in self.paths)
        area = at_grade_routes(
            (*observed, *updated),
            shapely.box(-30, -30, 30, 30),
            carried_routes=tuple(move.replacement for move in moves),
        )["sidewalk"]

        def world(area, grade):
            surface = patch_mesh(area, lambda xy: grade * xy[:, 0], np.zeros(2), 0.75)
            meshes = MeshBuffers()
            meshes.add("sidewalk", surface.vertices, surface.triangles)
            return LocalGeometry(
                meshes,
                support=SupportProducts(
                    ground_pavement_faces={
                        "sidewalk": (slice(0, len(surface.triangles)),),
                    }
                ),
            )

        self.assertTrue(keeps_path_relocations(world(area, 0.02), moves))
        self.assertFalse(keeps_path_relocations(world(area, 0.24), moves))
        self.assertFalse(keeps_path_relocations(world(area.buffer(-0.15), 0.02), moves))

    def test_retirement_keeps_independently_owned_ground_and_raised_paths(self):
        (moves,) = self.candidates(self.paths)
        triangles = np.array([[0, 1, 2], [0, 2, 3]])
        ground = np.c_[np.asarray(self.ramp.exterior.coords)[:4], np.zeros(4)]
        raised_area = shapely.box(-1, 0.1, -0.55, 2)
        raised = np.c_[np.asarray(raised_area.exterior.coords)[:4], np.ones(4) * 4]
        world = SimpleNamespace(
            support=SupportProducts(
                ground_pavement_faces={
                    "sidewalk": (slice(0, 2),),
                }
            )
        )

        class Captured(dict):
            support = world.support

        buffers = Captured(
            sidewalk=(
                np.vstack((ground, raised)),
                np.vstack((triangles, triangles + 4)),
            )
        )
        extra = _path(5, [(0.65, -1), (0.65, 1.7)], width=0.5)
        cuts = retired_path_floors(buffers, (*self.paths, extra), self.ramp, moves)
        self.assertGreater(cuts["sidewalk"].area, 0)
        self.assertLess(cuts["sidewalk"].intersection(raised_area).area, 1e-9)
        self.assertTrue(
            cuts["sidewalk"].intersection(route_area(extra[1], 0.5)).area == 0
        )
