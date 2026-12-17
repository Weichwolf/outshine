import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.buildings.platform_passages import (
    _trim_toe_soil,
    draw_platform_passages,
    trim_platform_contacts,
)
from outshine.architecture.buildings.station_sidewalks import (
    continuations,
    extend_sidewalk,
)
from outshine.architecture.buildings.station_tunnel import support_station_tunnels
from outshine.architecture.buildings.station_walks import _descent_landing
from outshine.architecture.buildings.surface_platforms import SurfacePlatform
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.mesh_buffers import MeshBuffers, add_polygon_cap
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble


def scene(reverse=False, gap=0.12, obstacle=False, rise=0.0, outlet=None, street=None):
    def path(xy, kind="footway", **tags):
        return (
            "transportation",
            shapely.LineString(xy[::-1] if reverse else xy),
            {"class": "path", "subclass": kind, **tags},
        )

    features = [
        (
            "transportation",
            shapely.LineString([(-48, 0), (48, 0)]),
            {"class": "rail", "subclass": "rail"},
        ),
        (
            "transportation",
            shapely.box(-36, 1.72, 36, 10),
            {"class": "path", "subclass": "platform"},
        ),
        path([(-2, 8), (-2, 6), (0, 6)]),
        path([(0, 6), (12, 6)], "steps"),
        path([(12, 6), (19 - gap, 6)], level=-1),
        path([(19, 2), (19, 17)], level=-1, brunnel="tunnel", indoor=1),
        path([(14, 12), (24, 12)], level=-1),
    ]
    if outlet is not None:
        features.extend(
            [
                path([(19, 17), (19, 40)], layer=-1, brunnel="tunnel", access=outlet),
                path([(19, 40), (19, 46)]),
                (
                    "transportation",
                    shapely.LineString([(2, 17), (35, 17)]),
                    {"class": "busway", "layer": 1},
                ),
            ]
        )
    if street is not None:
        features.append(path([(6, 41.3), (32, 41.3)], access=street))
    if obstacle:
        features.append(path([(11, 11), (23, 11)]))

    def height(xy):
        x, y = xy.T
        z = 0.012 * x + 1.7 * np.clip(5 - y, 0, 2) + rise * np.clip(y - 10, 0, 2)
        if outlet is not None:
            z -= 0.2 * np.maximum(0, y - 20)
            if street is not None:
                z += 0.11 * np.maximum(0, y - 40)
        return z

    return assemble(SimpleNamespace(datum=0.0, height=height, features=features), 48)


class PlatformPassageTest(unittest.TestCase):
    def test_stair_turn_and_outdoor_mouth_share_a_walk(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                world = scene(reverse)
                (plan,) = world.architecture.platform_passages
                (stair,) = world.architecture.platform_descents
                self.assertEqual(len(plan.luminaires), 4)
                np.testing.assert_allclose(
                    plan.axis.coords, [[12, 6], [19, 6], [19, 12]]
                )
                station = shapely.get_coordinates(
                    shapely.line_interpolate_point(
                        plan.axis, np.linspace(0.001, 12.999, 301)
                    )
                )
                floor = indexed_surface_elevations(world["station terrazzo"])(station)
                self.assertTrue(np.isfinite(floor).all())
                self.assertAlmostEqual(floor[0], stair.ports[0].elevation, places=4)
                self.assertLess(np.max(abs(np.diff(floor))), 0.004)
                mouth = np.column_stack(
                    (np.linspace(18.25, 19.75, 11), np.full(11, 12.0))
                )
                outside = indexed_surface_elevations(world["ground"])(
                    mouth + [0, 0.001]
                )
                inside = indexed_surface_elevations(world["station terrazzo"])(
                    mouth - [0, 0.001]
                )
                np.testing.assert_allclose(outside, inside, atol=0.001)
                roof = indexed_surface_elevations(world["paving"])(np.array([[19, 9]]))
                self.assertGreater(roof[0], plan.ceiling)
                # Sweep the inner walk around the bend, including the platform rim.
                area = plan.axis.buffer(0.6, cap_style="flat").buffer(-0.001)
                triangles = shapely.get_coordinates(
                    shapely.constrained_delaunay_triangles(area)
                ).reshape(-1, 4, 2)[:, :3]
                base = np.dstack(
                    (triangles, np.full(triangles.shape[:2], floor.max() + 0.02))
                )
                clearance = ClearanceCut(base, 2.10)
                for material, (vertices, faces) in world.items():
                    self.assertFalse(
                        clearance.intersects_surface(vertices, faces), material
                    )

    def test_rejects_a_missing_connection_blocked_exit_or_excessive_rise(self):
        for options in ({"gap": 0.8}, {"obstacle": True}, {"rise": 1.0}):
            with self.subTest(options=options):
                world = scene(**options)
                self.assertEqual(len(world.architecture.platform_descents), 1)
                self.assertFalse(world.architecture.platform_passages)
                self.assertNotIn("station terrazzo", world)

    def _tunnel_clearance(self, tunnel, floor):
        # Check the traversed strip, keeping the lining out of the probe.
        strip = tunnel.floor.copy()
        strip[:, :, 0] = [19.6, 18.4]
        strip[:, :, 2] = floor(strip[:, :, :2].reshape(-1, 2)).reshape(-1, 2)
        self.assertTrue(np.isfinite(strip).all())
        return ClearanceCut(strip.reshape(-1, 3)[tunnel.faces] + [0, 0, 0.04], 2.06)

    def test_station_excavation_crosses_a_soil_material_boundary(self):
        def split_soil(meshes, *args, **kwargs):
            vertices, faces = map(np.asarray, meshes.pop("ground"))
            north = vertices[faces, 1].mean(axis=1) > 9
            meshes["forest floor"] = vertices, faces[north]
            meshes["grass"] = vertices, faces[~north]
            return draw_platform_passages(meshes, *args, **kwargs)

        with patch("outshine.world.mesh.draw_platform_passages", split_soil):
            world = scene(outlet="yes")
        (plan,) = world.architecture.platform_passages
        self.assertIsNotNone(plan.tunnel)
        clearance = self._tunnel_clearance(
            plan.tunnel, indexed_surface_elevations(world["station terrazzo"])
        )
        for name in ("forest floor", "grass"):
            self.assertTrue(len(world[name][1]))
            self.assertFalse(clearance.intersects_surface(*world[name]), name)

    def test_lower_extension_connects_across_a_change_in_level_tags(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                world = scene(reverse, outlet="yes")
                (plan,) = world.architecture.platform_passages
                tunnel = plan.tunnel
                self.assertIsNotNone(tunnel)
                self.assertAlmostEqual(tunnel.axis.length, 28)
                self.assertGreater(len(tunnel.luminaires), 1)
                upper, lower = tunnel.flight.ports
                self.assertAlmostEqual(
                    upper.elevation,
                    world.architecture.platform_descents[0].ports[0].elevation,
                )
                self.assertLess(lower.elevation, upper.elevation - 2)
                floor = indexed_surface_elevations(world["station terrazzo"])
                walk = indexed_surface_elevations(world["sidewalk"])
                x, y = np.meshgrid(
                    np.linspace(18.4, 19.6, 13), np.linspace(6.01, 40.5, 701)
                )
                xy = np.c_[x.ravel(), y.ravel()]
                z = np.maximum(floor(xy), walk(xy)).reshape(x.shape)
                self.assertTrue(np.isfinite(z).all())
                self.assertLess(np.max(abs(np.diff(z, axis=0))), 0.015)
                self.assertAlmostEqual(z[0, 6], lower.elevation, places=5)
                self.assertAlmostEqual(
                    z[-1, 6], walk(np.array([[19.0, 40.5]]))[0], places=5
                )
                road = indexed_surface_elevations(world["road"])(
                    np.array([[19.0, 17.0]])
                )[0]
                self.assertGreater(road - floor(np.array([[19.0, 17.0]]))[0], 2.58)
                clearance = self._tunnel_clearance(tunnel, floor)
                for material in (
                    "road",
                    "ground",
                    "bridge deck",
                    "painted iron",
                    "bridge structural concrete",
                    "station passage ceiling",
                ):
                    if material in world:
                        self.assertFalse(
                            clearance.intersects_surface(*world[material]), material
                        )

    def test_only_trim_partition_remnants_at_passage_contact(self):
        platform = SimpleNamespace(footprint=shapely.box(0, 0, 20, 10))
        axis = shapely.LineString([(2, -3), (2, 3), (6, 3)])
        sliver = np.array([[1, 0, 0], [3, 0, 0], [2, 1e-6, 0]])
        points = np.vstack(
            [
                sliver,
                sliver + [12, 0, 0],
                sliver + [0, 0.1, 0],
                sliver * [1, 10, 1],
                [[1, 0, 0], [3, 0, 0], [2, 0, 1]],
            ]
        )
        faces = np.arange(len(points)).reshape(-1, 3)
        kept = trim_platform_contacts(points, faces, [(None, platform, axis)])
        np.testing.assert_array_equal(kept, faces[1:])

    def test_oblique_descent_keeps_the_stair_edge_level_and_the_boarding_edge_fixed(
        self,
    ):
        axis = np.array([1.0, 0.0])
        side = np.array([0.0, 1.0])
        area = shapely.box(-4, -3, 4, 3)
        edge = np.array([[0, -0.9], [0, 0.9]])
        path = shapely.LineString([(0, 0), (-1.5, 0)])

        def fit(deck):
            return _descent_landing(deck, area, edge, 0.0, axis, path)

        for sign in (-1, 1):
            along = np.array([np.cos(0.1), sign * np.sin(0.1)])
            platform = SurfacePlatform(
                area,
                np.zeros(2),
                along,
                along[::-1] * [-1, 1],
                np.array([-5.0, 5.0]),
                np.array([0.125, -0.125]),
                -0.02 * sign,
                boarding_edges=(shapely.LineString([(-4, 2), (4, 2)]),),
            )

            landing = fit(platform)
            self.assertIsNotNone(landing.fan)
            revised = replace(platform, landings=(landing,))
            np.testing.assert_allclose(
                revised.heights(np.linspace(*edge, 31)), 0, atol=1e-9
            )
            stations = np.linspace(0, 3, 61)
            xy = -np.outer(stations, axis)[:, None] + np.outer(
                np.linspace(-0.6, 0.6, 25), side
            )
            z = revised.heights(xy.reshape(-1, 2)).reshape(xy.shape[:2])
            self.assertLessEqual(abs(np.diff(z, axis=0)).max() / 0.05, 0.08)
            self.assertLessEqual(abs(np.diff(z, axis=1)).max() / 0.05, 0.02)
            lip = np.linspace([-4, 2], [4, 2], 81)
            np.testing.assert_array_equal(revised.heights(lip), platform.heights(lip))
            self.assertIsNone(fit(replace(platform, crossfall=0.0)).fan)
            retained = fit(replace(platform, boarding_edges=(path,)))
            self.assertIsNone(retained.fan)
            self.assertEqual(retained.approach, path)
            self.assertEqual(retained.run, 1.5)

    def test_soil_at_the_shared_stair_toe(self):
        foot = SimpleNamespace(edge=np.array([[0, 0], [2, 0]]), elevation=0.0)
        sliver = np.array([[0, 0, 0], [2, 0, 0.01], [1, 0.000001, 0.005]])
        points = np.vstack(
            [
                sliver,
                sliver + [0, 0, -0.5],
                sliver + [0, 0, 3],
                sliver + [0, 0.01, 0],
                sliver * [1, 10, 1],
                [[0, 0, 0], [2, 0, 0], [1, 0, 1]],
                [[0, 0, 0], [2, 0, 0], [1, 0.000001, 1]],
            ]
        )
        faces = np.arange(len(points)).reshape(-1, 3)
        _, kept = _trim_toe_soil(points, faces, foot, 2.4)
        np.testing.assert_array_equal(kept, faces[1:])

    def test_station_arm_follows_only_its_own_public_sidewalk(self):
        arm = shapely.LineString([(0, 0), (6, 0)])
        street = shapely.LineString([(-2, 0), (20, 0), (35, 3)])
        domain = shapely.box(-50, -50, 50, 50)
        tags = {"class": "path", "subclass": "footway"}
        for route in (street, street.reverse()):
            ((line, width),) = continuations(arm, [(route, tags)], domain)
            np.testing.assert_allclose(line.coords[0], (0.0, 0.0), atol=1e-12)
            self.assertEqual(line.coords[-1], (35.0, 3.0))
            self.assertGreater(width, 1.6)
        for extra in (
            {"access": "private"},
            {"foot": "no"},
            {"brunnel": "tunnel"},
            {"layer": 1},
        ):
            self.assertFalse(continuations(arm, [(street, tags | extra)], domain))
        shortcut = shapely.LineString([(0, 0), (2, 1), (6, 0), (40, 0)])
        self.assertFalse(continuations(arm, [(shortcut, tags)], domain))

    def test_station_arm_keeps_both_seams_and_never_fills_a_gap(self):
        course = shapely.LineString([(0, 0), (42, 0)])
        arm = shapely.LineString([(0, 0), (6, 0)])
        stations = np.arange(-1.0, 44.0)
        xy = np.array([(x, y) for x in stations for y in (-0.9, 0.9)])
        faces = np.vstack(
            [[[i, i + 2, i + 3], [i, i + 3, i + 1]] for i in range(0, len(xy) - 2, 2)]
        )
        level = np.c_[xy, np.zeros(len(xy))]
        _, kept, patch = extend_sidewalk(arm, course, 1.8, (level, faces))
        self.assertIsNone(patch)
        self.assertIs(kept[0], level)
        slope = level.copy()
        slope[:, 2] = 0.04 * xy[:, 1] * ((xy[:, 0] > 8) & (xy[:, 0] < 22))
        guide, revised, patch = extend_sidewalk(arm, course, 1.8, (slope, faces))
        self.assertGreater(guide.length, 30)
        self.assertGreater(patch.bounds[0], 0)
        self.assertLess(patch.bounds[2], guide.length)
        self.assertIsNot(revised[0], slope)
        gap = faces[abs(xy[faces, 0].mean(axis=1) - 15) > 1]
        self.assertIsNone(extend_sidewalk(arm, course, 1.8, (slope, gap)))

    def test_turn_from_station_threshold_to_both_sidewalk_arms(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                world = scene(reverse, outlet="yes", street="yes")
                tunnel = world.architecture.platform_passages[0].tunnel
                self.assertEqual(len(tunnel.exit_walks), 2)
                for guide in tunnel.exit_walks:
                    for path in (guide, guide.reverse()):
                        route = world.paved_walk_route(
                            path.coords[0],
                            path.coords[-1],
                            path.buffer(0.8),
                            width=0.8,
                            maximum_grade=0.08,
                            maximum_crossfall=0.02,
                            maximum_traces=3,
                        )
                        self.assertIsNotNone(route)
                        self.assertAlmostEqual(route.length, path.length)
        private = scene(outlet="yes", street="private")
        self.assertFalse(private.architecture.platform_passages[0].tunnel.exit_walks)

    def test_private_tunnel_does_not_extend_the_platform_stair(self):
        world = scene(outlet="private")
        (plan,) = world.architecture.platform_passages
        self.assertIsNone(plan.tunnel)

    def test_tunnel_side_walls_bear_on_lower_room_floor(self):
        (plan,) = scene(outlet="yes").architecture.platform_passages
        room = MeshBuffers()
        add_polygon_cap(
            room, "interior floor", shapely.box(10, 20, 28, 42), lambda xy: -6.0
        )
        support_station_tunnels(room, [plan])
        points, faces = room["bridge structural concrete"]
        walls = np.asarray(points)[np.asarray(faces)]
        self.assertAlmostEqual(walls[:, :, 2].min(), -6.0)
        self.assertGreaterEqual(walls[:, :, 1].min(), 20.0)
        self.assertTrue(np.all(np.min(walls[:, :, 2], axis=1) == -6.0))
        self.assertTrue(np.all(np.max(walls[:, :, 2], axis=1) > -6.0))
        self.assertGreater(np.min(abs(walls[:, :, 0] - 19)), 0.75)
