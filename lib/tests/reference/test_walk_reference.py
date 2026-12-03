"""A walk follows mapped centreline and must stay on solved ground between frames."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.terrain.open_trails import TrailObservation
from outshine.terrain.stone_treads import MAX_RISE_M, QUARTZ_TREAD, trail_treads
from outshine.vegetation.woodland_roots import (
    TRAIL_ROOT_MAX_RELIEF_M,
    exposed_trail_roots,
)
from outshine.world.scene import SceneView
from shapely.geometry import LineString, Point, box

from lib.tests.fixtures.vienna.walk_reference import (
    plan_walk,
    walk_keyframes,
    walk_samples,
)


def fixture(mesh):
    path = LineString([(0, 0), (7, 0)])
    world = SceneView.__new__(SceneView)
    world.source = SimpleNamespace(
        features=[("transportation", path, {"class": "path"})],
    )
    world.eye = np.array([1.0, 0.0, 2.0])
    world.fov = 44
    world.regional_terrain_projection = None
    world.support = "unpaved path"
    world.local = {"unpaved path": mesh}
    world.trail_roots = ()
    return world


def strip(start, end):
    return [[x, y, 0.25 * x] for x, y in ((start, -1), (end, -1), (end, 1), (start, 1))]


class WalkReferenceTest(unittest.TestCase):
    def test_samples_height_on_travel_from_the_mapped_station(self):
        world = fixture((strip(0, 7), [[0, 1, 2], [0, 2, 3]]))
        profile = {"station_offsets_m": [3, 0], "step_m": 0.6}
        walk = plan_walk(world, {"eye_height_m": 1.7}, profile)
        np.testing.assert_allclose(walk.eyes[:, 0], np.linspace(4, 1, 6))
        np.testing.assert_allclose(walk.eyes[:, 2], 1.7 + 0.25 * walk.eyes[:, 0])
        self.assertEqual(len(walk.foot_heights), 31)

    def test_anchored_roots_lift_the_footing_on_an_observed_unpaved_path(self):
        world = fixture((strip(0, 7), [[0, 1, 2], [0, 2, 3]]))
        trail = TrailObservation(world.source.features[0][1], Point(3, 0), 9)
        support = (
            np.array([[-3, -4, -0.75], [8, -4, 2], [8, 4, 2], [-3, 4, -0.75]]),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        source = SimpleNamespace(lon=5, lat=46, metres=np.array([77000, 111000]))
        inputs = (source, trail, support, np.array([[1.5, -2.5]]), [0.24], [0.31])
        roots = tuple(exposed_trail_roots(*inputs))
        world.trail_roots = tuple(root for root, _ in roots)
        self.assertEqual(len(world.trail_roots), 4)
        for (points, _), soil in roots:
            self.assertLessEqual(
                (points[:, 2] - 0.25 * points[:, 0]).max(),
                TRAIL_ROOT_MAX_RELIEF_M + 1e-9,
            )
            self.assertTrue(np.less(points[::9, 2], 0.25 * points[::9, 0]).all())
            np.testing.assert_array_equal(soil[::9], 1)
            self.assertLess(soil.min(), 0.6)
        for parent_mesh, fork_mesh in zip(
            world.trail_roots[::2], world.trail_roots[1::2]
        ):
            parent, fork = parent_mesh[0], fork_mesh[0]
            junction = np.linalg.norm(parent[4::9, :2] - fork[4, :2], axis=1)
            self.assertLess(junction.min(), 1e-10)
            self.assertLess(fork[4, 2], 0.25 * fork[4, 0])
            self.assertGreater((fork[:, 2] - 0.25 * fork[:, 0]).max(), 0.012)
        walk = plan_walk(
            world, {"eye_height_m": 1.7}, {"station_offsets_m": [0, 5], "step_m": 0.1}
        )
        raised = walk.eyes[:, 2] - 1.7 - 0.25 * walk.eyes[:, 0]
        self.assertGreater(raised.max(), 0.025)
        self.assertLessEqual(raised.max(), TRAIL_ROOT_MAX_RELIEF_M + 1e-9)
        self.assertEqual(
            tuple(exposed_trail_roots(*inputs, exclusion=box(-3, -0.12, 8, 0.12))),
            (),
        )

    def test_keyframes_keep_absolute_offsets_in_the_capture_frame(self):
        world = fixture((strip(0, 7), [[0, 1, 2], [0, 2, 3]]))
        view = {"id": "View", "offset_east_north_m": [1, 0], "heading_deg": 90, "pitch_deg": -5}
        config = {"eye_height_m": 1.7}
        profile = {"station_offsets_m": [0, 3], "step_m": 0.6}
        with patch(
            "lib.tests.fixtures.vienna.walk_reference.prepare_view",
            return_value=world,
        ):
            frames = list(walk_keyframes(view, config, profile))
            profile["station_offsets_m"].reverse()
            reversed_frames = list(walk_keyframes(view, config, profile))
        self.assertEqual(
            [row["id"] for row in frames], ["View-WalkMiddle", "View-WalkEnd"]
        )
        self.assertEqual(
            [row["offset_east_north_m"] for row in frames], [[2.5, 0], [4, 0]]
        )
        self.assertTrue(
            all(row["terrain_relief_origin_east_north_m"] == [1, 0] for row in frames)
        )
        terrain_camera = {
            "eye_m": [1, 0, 2], "heading_deg": 90, "pitch_deg": -5, "vertical_fov_deg": 44,
        }
        self.assertTrue(
            all(row["regional_terrain_camera"] == terrain_camera for row in frames + reversed_frames)
        )
        self.assertEqual(reversed_frames[0]["id"], "View-WalkStart")
        self.assertEqual(reversed_frames[0]["offset_east_north_m"], [4, 0])
        self.assertEqual(reversed_frames[-1]["offset_east_north_m"], [1, 0])
        np.testing.assert_allclose(
            frames[0]["vegetation_detail_path_m"], reversed_frames[0]["vegetation_detail_path_m"][::-1],
        )
        self.assertEqual(view["offset_east_north_m"], [1, 0])
        self.assertTrue(all(row["heading_deg"] == 90 for row in reversed_frames))

    def test_walk_samples_keep_solved_station_order_and_pose(self):
        world = fixture((strip(0, 7), [[0, 1, 2], [0, 2, 3]]))
        view = {"id": "View", "offset_east_north_m": [1, 0], "heading_deg": 90, "pitch_deg": -5}
        config = {"eye_height_m": 1.7}
        profile = {"station_offsets_m": [0, 3], "step_m": 0.6}
        with patch(
            "lib.tests.fixtures.vienna.walk_reference.prepare_view",
            return_value=world,
        ):
            frames = list(walk_samples(view, config, profile, [5, 2, 5]))
            with self.assertRaisesRegex(ValueError, "between 0 and 5"):
                list(walk_samples(view, config, profile, [6]))
        self.assertEqual([row["id"] for row in frames], ["View-Walk0002", "View-Walk0005"])
        np.testing.assert_allclose(
            [row["offset_east_north_m"] for row in frames], [[2.2, 0], [4, 0]]
        )
        self.assertTrue(
            all(row["terrain_relief_origin_east_north_m"] == [1, 0] for row in frames)
        )
        self.assertTrue(all(row["heading_deg"] == 90 for row in frames))
        along = np.linspace(1, 4, 6)
        np.testing.assert_allclose(
            [row["vegetation_detail_path_m"] for row in frames],
            [np.column_stack((along, np.zeros(6), 1.7 + 0.25 * along))] * 2,
        )

    def test_authored_walk_checks_ground_between_stations_and_keeps_its_origin(self):
        world = fixture((strip(0, 7), [[0, 1, 2], [0, 2, 3]]))
        world.source.features = []
        world.support = "ground"
        world.local = {"ground": world.local["unpaved path"]}
        profile = {"route_east_north_m": [[1, 0], [4, 0]], "step_m": 1}
        view = {"id": "Roadside", "heading_deg": 100, "pitch_deg": -6}
        config = {"eye_height_m": 1.7}
        with patch("lib.tests.fixtures.vienna.walk_reference.prepare_view", return_value=world):
            frames = list(walk_keyframes(view, config, profile))
        self.assertEqual(
            [frame["id"] for frame in frames],
            ["Roadside-WalkStart", "Roadside-WalkMiddle", "Roadside-WalkEnd"],
        )
        detail_path = frames[0]["vegetation_detail_path_m"]
        self.assertTrue(all(frame["vegetation_detail_path_m"] == detail_path for frame in frames))
        world.local["ground"] = (
            strip(0, 2.05) + strip(2.15, 7),
            [[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]],
        )
        with self.assertRaisesRegex(ValueError, "gap in the solved support mesh"):
            plan_walk(world, config, profile)

    def test_inferred_stone_treads_stay_on_the_path_and_supply_the_walking_height(self):
        world = fixture((strip(0, 7), [[0, 1, 2], [0, 2, 3]]))
        trail = TrailObservation(
            world.source.features[0][1], Point(3, 0), 20, tread_rock=QUARTZ_TREAD
        )
        world.stone_treads = trail_treads(world.local, world.eye[:2], (trail,), 2226)
        self.assertIsNotNone(world.stone_treads)
        self.assertTrue(box(0, -1, 7, 1).covers(world.stone_treads.footprints))
        walk = plan_walk(
            world, {"eye_height_m": 1.7}, {"station_offsets_m": [0, 5], "step_m": 0.1}
        )
        rise = walk.eyes[:, 2] - 1.7 - 0.25 * walk.eyes[:, 0]
        self.assertGreater(rise.max(), 0.05)
        self.assertLessEqual(rise.max(), MAX_RISE_M + 1e-9)
        self.assertGreaterEqual(rise.min(), -1e-9)

    def test_detects_a_support_gap_between_frame_and_height_samples(self):
        vertices = strip(0, 2.019) + strip(2.031, 7)
        world = fixture((vertices, [[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]]))
        profile = {"station_offsets_m": [0, 3], "step_m": 0.6}
        with self.assertRaisesRegex(ValueError, "gap in the solved support mesh"):
            plan_walk(world, {"eye_height_m": 1.7}, profile)

    def test_accepts_submicrometre_roundoff_at_a_support_edge(self):
        vertices = strip(0, 2.019) + strip(2.0190005, 7)
        world = fixture((vertices, [[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]]))
        profile = {"station_offsets_m": [0, 3], "step_m": 0.6}
        walk = plan_walk(world, {"eye_height_m": 1.7}, profile)
        self.assertTrue(np.isfinite(walk.eyes).all())
        self.assertTrue(np.isfinite(walk.foot_heights).all())
