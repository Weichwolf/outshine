"""Fit lower station branches without disturbing unrelated paving."""

import unittest
from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.buildings.station_branches import fit_concourse
from outshine.architecture.buildings.station_contacts import (
    _seated,
    panel_section,
    verified_stair_contacts,
)
from outshine.architecture.buildings.surface_platforms import SurfacePlatform
from outshine.architecture.site_plan import AccessPlan, ArchitecturePlan
from outshine.architecture.transport.station_lighting import DIRECT_TARGET_LUX
from outshine.geometry.mesh_buffers import MeshBuffers, add_polygon_cap, vertical_faces
from outshine.materials.palette import TUNNEL_LIGHT_LENS
from outshine.terrain.wall_ground import WallGround
from outshine.world.architecture_lights import architecture_spotlights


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
    revision = AccessPlan(platform_passages=(passage,), surface_platforms=(platform,))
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
        revision,
        support,
        [(route.reverse() if reverse else route, tags)],
        shapely.box(-50, -50, 50, 50),
    )


def fit(meshes, access, support, transport, extent):
    return fit_concourse(
        meshes,
        access,
        support.ground_pavement_faces,
        support.transport_openings,
        transport,
        extent,
    )


class StationBranchTest(unittest.TestCase):
    def test_opening_keeps_the_stair_and_paving_contacts(self):
        for reverse in (True, False):
            args = scene(reverse=reverse)
            meshes, architecture, support = args[:3]
            vertices, faces = meshes["paving"]
            revision = fit(*args)
            self.assertIs(vertices, meshes["paving"][0])
            self.assertIs(faces, meshes["paving"][1])
            self.assertTrue(support.transport_openings.is_empty)
            self.assertFalse(architecture.station_concourses)
            meshes = revision.meshes
            (plan,) = revision.access.station_concourses
            (branch,) = plan.branches
            self.assertEqual(len(branch.platform.boarding_walks), 2)
            (seat,) = branch.platform.landings
            np.testing.assert_allclose(seat.edge, branch.stair.ports[1].edge)
            v, f = meshes["paving"]
            np.testing.assert_array_equal(v[f[:2]], vertices[faces[:2]])
            stair = branch.stair
            self.assertTrue(revision.openings.covers(stair.footprint))
            floor = WallGround.from_triangles(v[f])
            self.assertTrue(
                np.isneginf(floor.heights(stair.sections.mean(axis=1)[1:-1])).all()
            )
            np.testing.assert_allclose(
                floor.heights(stair.ports[-1].edge), 4.8, atol=1e-5
            )

    def test_branch_lamp_lands_on_the_ceiling_and_reaches_the_renderer(self):
        revision = fit(*scene())
        (plan,) = revision.access.station_concourses
        (branch,) = plan.branches
        mouth = np.mean(branch.stair.ports[0].edge, axis=0)
        vertices, faces = revision.meshes[TUNNEL_LIGHT_LENS]
        ceiling = np.isclose(
            vertices[faces, 2], plan.luminaires[0].position[2] + 0.01
        ).all(axis=1)
        panels = shapely.polygons(vertices[faces[ceiling], :2])
        self.assertTrue(plan.footprint.buffer(1e-6).covers(shapely.union_all(panels)))
        self.assertAlmostEqual(
            shapely.area(panels).sum(), shapely.union_all(panels).area
        )
        frame = SimpleNamespace(lon=0, lat=0, datum=0, metres=(111000, 111000))
        architecture = ArchitecturePlan().with_access(
            replace(revision.access, platform_passages=())
        )
        lights = architecture_spotlights(frame, architecture)
        self.assertEqual(len(faces), 2 * len(lights))
        self.assertTrue(plan.stair_lights)
        self.assertEqual(len(lights), len(plan.luminaires) + len(plan.stair_lights))
        near = [
            light
            for light in lights
            if np.linalg.norm(
                np.array([light.longitude, light.latitude]) * frame.metres - mouth
            )
            < 0.5
        ]
        (lamp,) = near
        self.assertAlmostEqual(lamp.pitch_deg, -90)
        self.assertAlmostEqual(
            lamp.intensity_cd / (lamp.elevation_m - plan.floor) ** 2, DIRECT_TARGET_LUX
        )
        xy = np.array([lamp.longitude, lamp.latitude]) * frame.metres
        self.assertTrue(shapely.union_all(panels).covers(shapely.Point(xy)))
        self.assertAlmostEqual(
            lamp.elevation_m, vertices[faces[ceiling], 2].min() - 0.01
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
        revision = fit(*args)
        self.assertEqual(len(revision.access.station_concourses), 1)
        meshes = revision.meshes
        v, f = meshes["paving"]
        np.testing.assert_array_equal(v[f[4:6]], deck)

    def test_obstruction_or_restricted_tunnel_leaves_site_unchanged(self):
        for args in (scene(blocked=True), scene(access="private")):
            meshes, architecture, support = args[:3]
            before = dict(meshes)
            self.assertIsNone(fit(*args))
            self.assertFalse(architecture.station_concourses)
            self.assertTrue(support.transport_openings.is_empty)
            self.assertEqual(before.keys(), meshes.keys())
            for name, value in before.items():
                self.assertIs(value, meshes[name])

    def test_unbuilt_stair_rejects_all_cuts_and_preserves_input(self):
        args = scene()
        meshes, access, support = args[:3]
        before = dict(meshes)
        with patch(
            "outshine.architecture.buildings.station_branches.draw_platform_stairs"
        ) as draw:
            self.assertIsNone(fit(*args))
        draw.assert_called_once()
        self.assertTrue(support.transport_openings.is_empty)
        self.assertFalse(access.surface_platforms[0].landings)
        self.assertEqual(before.keys(), meshes.keys())
        for name, value in before.items():
            self.assertIs(value, meshes[name])

    def test_stale_owners_and_individual_publication_are_rejected(self):
        revision = fit(*scene())
        access = revision.access
        (platform,) = access.surface_platforms
        with self.assertRaisesRegex(ValueError, "different platform"):
            replace(access, surface_platforms=(replace(platform),))
        with self.assertRaises(FrozenInstanceError):
            access.surface_platforms = ()
        previous = ArchitecturePlan()
        site = previous.with_access(access)
        self.assertIs(site.access, access)
        self.assertFalse(previous.surface_platforms)
        with self.assertRaises(AttributeError):
            site.access = AccessPlan()
        for name in (
            "surface_platforms",
            "platform_descents",
            "station_concourses",
            "covered_walks",
            "hall_concourses",
            "platform_passages",
        ):
            with self.subTest(name=name), self.assertRaises(AttributeError):
                setattr(site, name, ())
        hall = SimpleNamespace(link=object())
        with self.assertRaisesRegex(ValueError, "Hall link"):
            replace(access, hall_concourses=(hall,))
        joined = replace(access, hall_concourses=(hall,), covered_walks=(hall.link,))
        self.assertIs(joined.hall_concourses[0].link, joined.covered_walks[0])

    def test_oblique_flight_does_not_change_the_side_of_a_landing_corner(self):
        port = SimpleNamespace(point=(0, 0), edge=np.array([[-1., 0.], [1., 0.]]), elevation=0.)
        points = np.array([[-1., 0., 0.], [-0.9, 0., 0.], [1., 0., 0.], [0., 0.1, 0.]])
        faces = np.array([[0, 1, 3], [1, 2, 3]])
        along = np.array([0.2, 1.])
        self.assertTrue(_seated((points, faces), port, along))
        self.assertFalse(_seated((points, faces[1:]), port, along))
        self.assertFalse(_seated((points, faces), port, -along))

    def test_partial_or_displaced_landing_does_not_count_as_a_contact(self):
        revision = fit(*scene())
        (plan,) = revision.access.station_concourses
        (branch,) = plan.branches
        low, high = branch.stair.ports
        meshes = revision.meshes
        self.assertTrue(verified_stair_contacts(meshes, plan))
        # Keep both endpoints and leave an unsupported gap in the middle.
        edge = shapely.LineString(high.edge)
        middle = edge.interpolate(0.5, normalized=True)
        pad = branch.platform.footprint.difference(middle.buffer(0.1))
        for area, height in (
            (pad, high.elevation),
            (branch.platform.footprint, high.elevation + 0.01),
        ):
            candidate = MeshBuffers(meshes)
            del candidate["paving"]
            add_polygon_cap(candidate, "paving", area, lambda xy, z=height: z)
            candidate.pack()
            self.assertFalse(verified_stair_contacts(candidate, plan))
        self.assertGreater(high.elevation, low.elevation)

    def test_gallery_walls_reach_the_opening_without_sealing_it(self):
        revision = fit(*scene())
        (plan,) = revision.access.station_concourses
        (branch,) = plan.branches
        vertices, faces = revision.meshes["station wall panel"]
        cells = vertices[faces]
        for corner in plan.entry:
            section = panel_section(
                (vertices, faces), corner, np.array([1.0, 0.0]), 0, 2e-6
            )
            self.assertTrue(section.buffer(2e-6).covers(shapely.box(0, 0, 0.1, 2.5)))
        low = branch.stair.ports[0]
        mouth = shapely.LineString(low.edge)
        # A cross wall can hide the opening even when both returns are present.
        on = shapely.dwithin(shapely.points(cells[:, :, :2]), mouth, 2e-6)
        across = on.all(axis=1) & (cells[:, :, 2].min(axis=1) < plan.floor + 2)
        self.assertFalse(across.any())
        for corner in low.edge:
            # Recreate a 10 mm jamb gap at one side without changing the landing.
            changed = vertices.copy()
            end = np.linalg.norm(vertices[:, :2] - corner, axis=1) < 2e-6
            changed[end, 1] -= 0.01
            candidate = MeshBuffers(revision.meshes)
            candidate["station wall panel"] = changed, faces
            self.assertFalse(verified_stair_contacts(candidate, plan))

    def test_walls_follow_the_treads_below_the_platform(self):
        revision = fit(*scene())
        (plan,) = revision.access.station_concourses
        (branch,) = plan.branches
        stair = branch.stair
        for side in range(2):
            edge = stair.sections[:, side]
            along = edge[-1] - edge[0]
            along /= np.linalg.norm(along)
            distance = (edge - edge[0]) @ along
            cover = panel_section(
                revision.meshes["retaining wall"], edge[0], along, 0, 2e-6
            ).buffer(2e-6)
            for i, z in enumerate(stair.heights):
                if z < stair.ports[-1].elevation:
                    panel = shapely.box(distance[i], z, distance[i + 1], 4.8)
                    self.assertTrue(cover.covers(panel))

    def test_intact_landings_cannot_hide_a_missing_interior_tread(self):
        revision = fit(*scene())
        (plan,) = revision.access.station_concourses
        stair = plan.branches[0].stair
        vertices, faces = revision.meshes[stair.material]
        middle = len(stair.treads) // 2
        centres = vertices[faces].mean(axis=1)
        missing = shapely.contains_xy(stair.treads[middle], *centres[:, :2].T)
        self.assertTrue(missing.any())
        candidate = MeshBuffers(revision.meshes)
        candidate[stair.material] = vertices, faces[~missing]
        self.assertFalse(verified_stair_contacts(candidate, plan))
