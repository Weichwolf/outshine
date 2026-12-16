"""Fit lower station branches without disturbing unrelated paving."""

import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.station_branches import install_concourse
from outshine.architecture.buildings.surface_platforms import SurfacePlatform
from outshine.architecture.site_plan import ArchitecturePlan
from outshine.geometry.mesh_buffers import MeshBuffers, add_polygon_cap, vertical_faces
from outshine.terrain.wall_ground import WallGround


def scene(*, blocked=False, access="yes", reverse=False):
    # The existing lower turn is open to the west, with an unserved island
    # to the east. A separate pavement must retain its original indices.
    platform = SurfacePlatform(
        shapely.box(10, -18, 16, 36),
        np.zeros(2),
        np.array([0.0, 1.0]),
        np.array([1.0, 0.0]),
        np.array([-18.0, 36.0]),
        np.full(2, 4.8),
        0,
    )
    anchors = np.array([[10.15, 16, 4.8], [10.15, 30, 4.8]])
    platform = replace(
        platform,
        stops=(SimpleNamespace(landings=anchors, doors=anchors - [0.4, 0, 0]),),
    )
    wall = np.array([[[0.9, 6, 0], [0.9, -0.9, 0]]])
    port = SimpleNamespace(elevation=0.0)
    passage = SimpleNamespace(
        axis=shapely.LineString([(0, 6), (0, 0), (-4, 0)]),
        walls=wall,
        tunnel=SimpleNamespace(flight=SimpleNamespace(ports=(port,))),
    )
    architecture = ArchitecturePlan(
        platform_passages=(passage,), surface_platforms=(platform,)
    )
    meshes = MeshBuffers()
    add_polygon_cap(meshes, "paving", shapely.box(-7, -7, -6, -6), lambda xy: 1)
    add_polygon_cap(meshes, "paving", platform.footprint, lambda xy: 4.8)
    vertical_faces(meshes, "station wall panel", wall, 2.5)
    if blocked:
        add_polygon_cap(meshes, "bridge deck", shapely.box(5, -3, 6, 3), lambda xy: 2.0)
    meshes.pack()
    support = SimpleNamespace(
        ground_pavement_faces={"paving": (slice(0, 2),)},
        transport_openings=shapely.Polygon(),
    )
    route = shapely.LineString([(-4, 0), (0, 0), (18, 0)])
    tags = {"subclass": "footway", "level": -1, "brunnel": "tunnel", "access": access}
    return (
        meshes,
        architecture,
        support,
        [(route.reverse() if reverse else route, tags)],
        shapely.box(-50, -50, 50, 50),
    )


class StationBranchTest(unittest.TestCase):
    def test_opening_keeps_the_stair_and_paving_contacts(self):
        for reverse in (True, False):
            args = scene(reverse=reverse)
            meshes, architecture, support = args[:3]
            vertices, faces = meshes["paving"]
            install_concourse(*args)
            (plan,) = architecture.station_concourses
            (branch,) = plan.branches
            self.assertEqual(len(branch.platform.boarding_walks), 2)
            (seat,) = branch.platform.landings
            np.testing.assert_allclose(seat.edge, branch.stair.ports[1].edge)
            v, f = meshes["paving"]
            np.testing.assert_array_equal(v[f[:2]], vertices[faces[:2]])
            stair = branch.stair
            self.assertTrue(support.transport_openings.covers(stair.footprint))
            floor = WallGround.from_triangles(v[f])
            self.assertTrue(
                np.isneginf(floor.heights(stair.sections.mean(axis=1)[1:-1])).all()
            )
            np.testing.assert_allclose(
                floor.heights(stair.ports[-1].edge), 4.8, atol=1e-5
            )

    def test_paving_on_a_higher_storey_survives_the_shaft_cut(self):
        args = scene()
        meshes, architecture = args[:2]
        add_polygon_cap(
            meshes,
            "paving",
            architecture.surface_platforms[0].footprint,
            lambda xy: 10.0,
        )
        v, f = meshes["paving"]
        deck = v[f[-2:]].copy()
        install_concourse(*args)
        self.assertEqual(len(architecture.station_concourses), 1)
        v, f = meshes["paving"]
        np.testing.assert_array_equal(v[f[4:6]], deck)

    def test_obstruction_or_restricted_tunnel_leaves_site_unchanged(self):
        for args in (scene(blocked=True), scene(access="private")):
            meshes, architecture, support = args[:3]
            before = dict(meshes)
            install_concourse(*args)
            self.assertFalse(architecture.station_concourses)
            self.assertTrue(support.transport_openings.is_empty)
            self.assertEqual(before.keys(), meshes.keys())
            for name, value in before.items():
                self.assertIs(value, meshes[name])
