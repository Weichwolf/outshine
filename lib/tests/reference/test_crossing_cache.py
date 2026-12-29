"""A retained crossing must match the current ground, traffic and access."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import building_form
from outshine.architecture.buildings.rail_station import StationHall
from outshine.architecture.transport import heights
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.world import crossing_contacts
from outshine.world.mesh import assemble

from lib.tests.reference.test_pavement_assembly import retained_walk_crossing


class CrossingCacheTest(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name)
        self.grade = 0.05
        self.road = {"class": "minor", "surface": "paved", "id": 11}
        self.source = SimpleNamespace(
            partition_cache=self.cache,
            height=lambda xy: self.grade * xy[:, 0] - 0.01 * xy[:, 1],
            features=[
                ("transportation", shapely.LineString([(-30, 0), (30, 0)]), self.road),
                (
                    "transportation",
                    shapely.LineString([(0, -12), (0, 12)]),
                    {"class": "path", "subclass": "footway", "footway": "crossing"},
                ),
            ],
        )

    def draw(self):
        return assemble(self.source, 25)

    def compare(self, first, second):
        self.assertEqual(first.architecture.ground_crosswalks, second.architecture.ground_crosswalks)
        self.assertEqual(first.support.ground_pavement_faces, second.support.ground_pavement_faces)
        self.assertEqual(list(first), list(second))
        for name in first:
            for a, b in zip(first[name], second[name], strict=True):
                np.testing.assert_array_equal(a, b, strict=True)

    def test_reuse_and_invalidation(self):
        with patch.object(crossing_contacts, "store_crossings", wraps=crossing_contacts.store_crossings) as save:
            first = self.draw()
        path = save.call_args.args[0]
        self.assertTrue(path.is_file())
        self.assertGreater(first.architecture.ground_crosswalks[0].profile_change_m, 0)
        with patch.object(crossing_contacts, "_fit_crossings", side_effect=AssertionError):
            self.compare(first, self.draw())
        path.write_bytes(b"truncated")
        with patch.object(crossing_contacts, "_fit_crossings", wraps=crossing_contacts._fit_crossings) as fit:
            self.compare(first, self.draw())
            self.assertEqual(fit.call_count, 1)
            self.road["maxspeed"] = "20"
            self.draw()
            self.assertEqual(fit.call_count, 2)
            self.grade = 0.047
            changed = self.draw()
            self.assertEqual(fit.call_count, 3)
        self.source.partition_cache = None
        self.compare(changed, self.draw())

    def test_walk_and_retaining_walls_are_reused_together(self):
        self.source.height = lambda xy: 0.04 * xy[:, 0] + 0.025 * xy[:, 1]
        self.source.features[1:] = [
            (
                "transportation",
                shapely.LineString([(0, -4), (0, 4)]),
                {"class": "path", "subclass": "footway", "id": 12},
            ),
            (
                "transportation",
                shapely.LineString([(-6, 11), (18, 11)]),
                {"class": "path", "subclass": "pedestrian", "id": 13},
            ),
        ]
        first = assemble(self.source, 20)
        self.assertIsNotNone(first.architecture.ground_crosswalks[0].connected_course)
        self.assertGreater(len(first["retaining wall"][1]), 0)
        with patch.object(
            crossing_contacts, "_fit_crossings", side_effect=AssertionError
        ):
            self.compare(first, assemble(self.source, 20))

    def test_bent_terminal_survives_a_cache_hit_beyond_the_road_span(self):
        self.grade = 0.04
        self.source.features[1] = (
            "transportation",
            shapely.LineString([(-15, 12), (0, 12), (0, -15)]),
            {"class": "path", "subclass": "footway", "footway": "crossing", "id": 12},
        )
        first = self.draw()
        with patch.object(crossing_contacts, "_fit_crossings", side_effect=AssertionError):
            restored = self.draw()
        self.compare(first, restored)
        course = restored.architecture.ground_crosswalks[0].connected_course
        self.assertIsNotNone(course)
        start, end = (-14.1, 12), (0, -14.1)
        for a, b in ((start, end), (end, start)):
            walk = restored.paved_walk_route(
                a, b, course.buffer(4), width=0.8, maximum_grade=0.08, maximum_crossfall=0.02
            )
            self.assertIsNotNone(walk)
            self.assertGreater(walk.length, 40)

    def test_restored_wall_indices_follow_existing_walls(self):
        meshes = MeshBuffers()
        vertices = np.array([[0, 0, 0], [0, 0, 1], [1, 0, 0]], dtype=float)
        faces = np.array([[0, 1, 2]])
        meshes.add("retaining wall", vertices, faces)
        edits = {"retaining wall": (vertices + [0, 1, 0], faces)}
        crossing_contacts._publish_crossing_edits(meshes, {}, edits, {})
        points, triangles = meshes["retaining wall"]
        np.testing.assert_array_equal(triangles, [[0, 1, 2], [3, 4, 5]])
        np.testing.assert_array_equal(np.asarray(points)[:, 1], [0, 0, 0, 1, 1, 1])

    def test_reuse_extended_landings_and_both_retaining_panels(self):
        def draw():
            return retained_walk_crossing(np.eye(2), neighbouring_crossing=True, cache=self.cache)

        key = crossing_contacts.crossing_key
        with patch.object(crossing_contacts, "crossing_key", wraps=key) as capture:
            first = draw()
        with patch.object(crossing_contacts, "_fit_crossings", side_effect=AssertionError):
            second = draw()
        self.compare(first, second)
        self.assertEqual(first.architecture.relative_walk_approaches, second.architecture.relative_walk_approaches)
        original = capture.call_args.kwargs["ramps"]
        restored = second.architecture.relative_walk_ramps
        self.assertEqual(len(restored), 2)
        for (start, _), fitted, saved in zip(original, first.architecture.relative_walk_ramps, restored, strict=True):
            self.assertGreater(fitted.route.line.length, start.route.line.length)
            self.assertEqual(saved.route.line, fitted.route.line)
            self.assertEqual(saved.footprint, fitted.footprint)
            self.assertEqual(saved.retaining_edge, fitted.retaining_edge)
            np.testing.assert_array_equal(saved.route.sections, fitted.route.sections)
            np.testing.assert_array_equal(saved.surface.mesh.vertices, fitted.surface.mesh.vertices)
            np.testing.assert_array_equal(saved.breaks, fitted.breaks)
        route = second.paved_walk_route(
            (0, -25.25), (0, 25.25), shapely.box(-2, -27, 2, 27),
            width=0.8, maximum_grade=0.08, maximum_crossfall=0.02,
        )
        self.assertIsNotNone(route)
        self.assertAlmostEqual(route.length, 50.5)

        args, options = capture.call_args
        expected = key(*args, **options)
        self.assertIsNotNone(expected)
        (floor, walls), other = original
        (edge, bank), *rest = walls
        moved = (floor, ((edge, bank + 0.01), *rest))
        approach, *others = options["approaches"]
        for update in (
            {"ramps": (moved, other)},
            {"ramps": ((replace(floor, joined_edge=floor.route.line), walls), other)},
            {"approaches": (replace(approach, width=approach.width + 0.1), *others)},
            {"ramp_approaches": ()},
            {"service_walks": ((floor.route.line, 1.8),)},
        ):
            self.assertNotEqual(key(*args, **(options | update)), expected)

    def test_interrupted_search_is_not_retained(self):
        original = crossing_contacts._fit_crossings

        def interrupted(*args):
            with patch("scipy.optimize.linprog", return_value=SimpleNamespace(status=1)):
                heights.grade_linprog(np.zeros(1))
            return original(*args)

        with (
            patch.object(crossing_contacts, "_fit_crossings", side_effect=interrupted),
            patch.object(crossing_contacts, "store_crossings", side_effect=AssertionError),
        ):
            first = self.draw()
        self.assertIsNone(heights.fit_timeout.get())
        with patch.object(crossing_contacts, "_fit_crossings", wraps=original) as fit:
            self.compare(first, self.draw())
            fit.assert_called_once()

    def test_station_rail_connections_are_unordered_but_affect_the_key(self):
        key = crossing_contacts.crossing_key
        with patch.object(crossing_contacts, "crossing_key", wraps=key) as capture:
            self.draw()
        args = capture.call_args.args
        shed = shapely.box(5, 6, 22, 16)
        block = building_form(shed, 0, 10, self.source, None, (), "wall", None)
        rail = shapely.box(5, 9, 22, 13)
        station = StationHall(rail, rail, 0, 6, ceiling_limit=9)

        def with_joints(*points):
            form = replace(block, station=replace(station, surface_joints=frozenset(points)))
            with patch.object(args[-1], "forms", (form,)):
                return key(*args)

        empty = with_joints()
        self.assertIsNotNone(empty)
        first = with_joints((5, 11), (22, 11))
        self.assertIsNotNone(first)
        self.assertNotEqual(first, empty)
        self.assertEqual(first, with_joints((22, 11), (5, 11)))
        self.assertNotEqual(first, with_joints((22, 11), (5, 12)))

    def test_crossing_key_tracks_water_access_reservations_and_rail_heights(self):
        with patch.object(crossing_contacts, "crossing_key", wraps=crossing_contacts.crossing_key) as key:
            self.draw()
        args = list(key.call_args.args)
        crossings, _, _, _, meshes, _, _, reserved, _, plinths = args
        initial = crossing_contacts.crossing_key(*args)
        self.assertIsNotNone(initial)
        args[7] = reserved.union(shapely.box(1, 2, 3, 4))
        self.assertNotEqual(initial, crossing_contacts.crossing_key(*args))
        args[7] = reserved
        args[8] = {crossings[0].source}
        self.assertNotEqual(initial, crossing_contacts.crossing_key(*args))
        args[8] = set()
        with patch.object(plinths, "water", shapely.box(-5, -5, -3, 5)):
            self.assertNotEqual(initial, crossing_contacts.crossing_key(*args))
        rail = np.array([[0., 0., 0.], [0., 1., 0.], [1., 0., 0.]])
        meshes["tram slab"] = rail, np.array([[0, 1, 2]])
        prior = crossing_contacts.crossing_key(*args)
        rail[1, 2] = 0.01
        self.assertNotEqual(prior, crossing_contacts.crossing_key(*args))
