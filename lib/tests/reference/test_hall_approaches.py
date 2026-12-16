"""Bounded exit trials and exact grade contradictions on emitted surfaces."""

import unittest
from dataclasses import replace
from fractions import Fraction
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.surface_platforms import SurfacePlatform
from outshine.architecture.site_plan import AccessPlan
from outshine.architecture.station_access import (
    finish_station_access,
    prepare_station_access,
)
from outshine.architecture.transport.grade_bounds import contact_bound, upper_mm
from outshine.architecture.transport.road_grade_contacts import surface_index
from outshine.architecture.transport.walk_clearance import headroom_conflicts
from outshine.architecture.transport.walk_graph import (
    MAXIMUM_LOCAL_WALK_VERTICES,
    local_walk_graph,
    walk_detour_path,
)
from outshine.contracts import Mesh
from outshine.geometry.face_windows import box_faces
from outshine.geometry.mesh_buffers import MeshBuffers

from lib.tests.fixtures.infrastructure.hall_approach_review import (
    _check_obstruction,
    _check_platform_level,
)

WALK = {"class": "path", "subclass": "footway", "level": 1}


class HallApproaches(unittest.TestCase):
    def setUp(self):
        link = SimpleNamespace(route=shapely.LineString([(-2, 0), (0, 0)]))
        hall = SimpleNamespace(link=link, elevation=0.0, source_layer=1)
        # The centreline reaches the platform at x=15. Its outer edge
        # meets a projecting wing ten metres earlier.
        footprint = shapely.box(5, 0.25, 17, 3).union(shapely.box(15, -1, 17, 2))
        self.platform = SurfacePlatform(
            footprint,
            np.zeros(2),
            np.array([1.0, 0.0]),
            np.array([0.0, 1.0]),
            np.array([5.0, 17.0]),
            np.ones(2),
            0.0,
        )
        self.access = AccessPlan(
            covered_walks=(link,),
            hall_concourses=(hall,),
            surface_platforms=(self.platform,),
        )
        self.transport = [
            (shapely.LineString([(0, 0), (3, 0)]), WALK),
            (shapely.LineString([(3, 0), (19, 0)]), WALK),
        ]
        self.meshes = MeshBuffers()
        self.meshes.add(
            "paving", [[5.0, 0.25, 1.0], [6.0, 1.0, 1.0], [5.0, 1.0, 1.0]], [[0, 1, 2]]
        )
        self.meshes.pack()

    def finish(self):
        revision = finish_station_access(
            self.meshes,
            prepare_station_access(
                self.access,
                (),
                self.transport,
                shapely.box(-20, -20, 20, 20),
                shapely.STRtree([]),
            ),
            {},
            None,
        )
        self.assertIs(self.meshes, revision.meshes)
        self.assertFalse(self.access.hall_searches)
        return revision.access

    def test_fixed_corner_excludes_only_this_strip(self):
        access = self.finish()
        (trial,) = access.hall_searches[0].approaches
        self.assertEqual(trial.axis.length, 15)
        self.assertEqual(trial.status, "fixed strip excluded")
        self.assertEqual(trial.contact, (5.0, 0.25, 1.0))
        self.assertEqual(trial.bound.run_upper_mm, 5250)
        self.assertGreater(trial.bound.minimum_run_mm, trial.bound.run_upper_mm)
        self.assertIs(trial.platform, self.platform)
        with self.assertRaisesRegex(ValueError, "different platform"):
            replace(access, surface_platforms=(replace(self.platform),))
        with self.assertRaisesRegex(ValueError, "different floor"):
            replace(access, hall_concourses=())

    def test_rim_quantization_and_input_order_keep_the_witness(self):
        points, faces = self.meshes["paving"]
        points[0, 0] -= 0.0000005
        trial = self.finish().hall_searches[0].approaches[0]
        self.assertEqual(trial.status, "fixed strip excluded")
        self.transport.reverse()
        self.meshes["paving"] = points[::-1], 2 - faces
        reverse = self.finish().hall_searches[0].approaches[0]
        self.assertEqual(
            (trial.axis, trial.bound, trial.contact),
            (reverse.axis, reverse.bound, reverse.contact),
        )

    def test_unsupported_corners_cannot_supply_a_grade_bound(self):
        points, faces = self.meshes["paving"]
        for delta in ([0.0, 0.0, 0.01], [-0.001, 0.0, 0.0], [0.0, 0.2, 0.0]):
            moved = points.copy()
            moved[0] += delta
            self.meshes["paving"] = moved, faces
            trial = self.finish().hall_searches[0].approaches[0]
            self.assertIsNone(trial.bound)
            # A floating slab can still block the body of the strip.
            self.assertEqual(not trial.obstructions, delta[1] > 0)
        self.meshes["paving"] = points, np.array([[0, 1, 0]])
        self.assertIsNone(self.finish().hall_searches[0].approaches[0].contact)
        self.meshes.clear()
        self.assertIsNone(self.finish().hall_searches[0].approaches[0].bound)

    def test_vertical_panel_with_no_vertex_inside_the_strip(self):
        self.meshes.clear()
        # Every vertex is outside. A section through the triangle still
        # blocks the path after the second graph node.
        wall = np.array([[4.0, -2.0, -1.0], [4.0, 2.0, -1.0], [4.0, 0.0, 4.0]])
        self.meshes["wall"] = (
            np.vstack([wall + [2.0, 0.0, 0.0], wall]),
            np.arange(6).reshape(2, 3),
        )
        trial = self.finish().hall_searches[0].approaches[0]
        self.assertEqual(trial.status, "retained surface obstructs strip")
        (hit,) = trial.obstructions
        self.assertEqual(hit.material, "wall")
        self.assertGreater(hit.intrusion_mm, 600)
        self.assertGreaterEqual(hit.run_upper_mm, 4000)
        self.assertLessEqual(hit.run_upper_mm, 4401)
        self.meshes["wall"] = self.meshes["wall"][0], self.meshes["wall"][1][::-1]
        self.assertEqual(
            (hit,), self.finish().hall_searches[0].approaches[0].obstructions
        )

    def test_full_width_and_uncertain_ceiling(self):
        self.meshes.clear()
        face = np.array([[1.0, 0.31, 1.0], [1.2, 0.39, 1.0], [1.0, 0.38, 1.0]])
        for offset in (
            [0.0, 0.0, 0.0],
            [0.0, 0.1, 0.0],
            [0.0, 0.0, 1.1],
            [0.0, 0.0, -0.99],
            [12.0, 0.0, 0.0],
        ):
            self.meshes["soffit"] = face + offset, np.array([[0, 1, 2]])
            trial = self.finish().hall_searches[0].approaches[0]
            self.assertEqual(bool(trial.obstructions), not any(offset))
        self.meshes["soffit"] = face, np.array([[0, 0, 1]])
        self.assertFalse(self.finish().hall_searches[0].approaches[0].obstructions)

    def test_flush_wall_preserves_clear_width(self):
        self.meshes.clear()
        wall = np.array([[1.0, 0.4, 0.0], [2.0, 0.4, 0.0], [1.0, 0.4, 2.0]])
        self.meshes["wall"] = wall, np.array([[0, 1, 2]])
        self.assertFalse(self.finish().hall_searches[0].approaches[0].obstructions)
        wall[:, 1] -= 0.001
        self.assertTrue(self.finish().hall_searches[0].approaches[0].obstructions)

    def test_independent_obstacles_survive_removing_a_single_panel(self):
        wall = np.array([[1.0, -1.0, 0.0], [1.0, 1.0, 0.0], [1.0, 0.0, 3.0]])
        self.meshes["wall"] = wall, np.array([[0, 1, 2]])
        self.meshes["lining"] = wall + [0.15, 0.0, 0.0], np.array([[0, 1, 2]])
        trial = self.finish().hall_searches[0].approaches[0]
        self.assertGreater(trial.bound.deficit_mm, 0)
        self.assertEqual(
            {h.material for h in trial.obstructions}, {"wall", "lining", "paving"}
        )
        del self.meshes["wall"]
        revised = self.finish().hall_searches[0].approaches[0]
        self.assertEqual(
            revised.obstructions,
            tuple(h for h in trial.obstructions if h.material != "wall"),
        )

    def test_platform_wall_can_block_only_the_far_end(self):
        self.meshes.clear()
        wall = np.array([[14.8, -1.0, 1.0], [14.8, 1.0, 1.0], [14.8, 0.0, 4.0]])
        self.meshes["wall"] = wall, np.array([[0, 1, 2]])
        trial = self.finish().hall_searches[0].approaches[0]
        self.assertFalse(trial.obstructions)
        (hit,) = trial.platform_obstructions
        self.assertEqual(hit.material, "wall")
        self.assertLess(hit.run_upper_mm, 300)
        self.assertGreater(hit.intrusion_mm, 700)
        self.assertEqual(trial.status, "retained surface obstructs strip")
        wall[:, 2] -= 4.0
        self.assertEqual(
            self.finish().hall_searches[0].approaches[0].status, "unresolved"
        )

    def test_replay_rejects_stale_or_overstated_witnesses(self):
        search = self.finish().hall_searches[0]
        (trial,) = search.approaches
        (hit,) = trial.obstructions
        args = self.meshes, search, trial.axis, search.hall.elevation
        _check_obstruction(*args, hit)
        for wrong in (
            replace(hit, intrusion_mm=hit.intrusion_mm + 5),
            replace(hit, run_upper_mm=0),
            replace(hit, weights=(0.7, 0.7)),
        ):
            with self.assertRaises(AssertionError):
                _check_obstruction(*args, wrong)
        self.meshes["paving"][0][0, 2] += 0.01
        with self.assertRaises(AssertionError):
            _check_obstruction(*args, hit)

    def test_replay_requires_emitted_paving_at_the_proposed_level(self):
        pavement = Mesh(*self.meshes["paving"])
        index = surface_index(pavement)
        _check_platform_level(pavement, index, (5.0, 0.25), 1.0)
        for point, level in (((5.0, 0.25), 1.001), ((5.0, 0.24), 1.0)):
            with self.assertRaisesRegex(AssertionError, "No emitted support"):
                _check_platform_level(pavement, index, point, level)

    def test_exclude_unrelated_paths_and_restricted_links(self):
        line, _ = self.transport[-1]
        for tag in (
            {"level": 2},
            {"layer": -1},
            {"access": "private"},
            {"foot": "no"},
            {"brunnel": "tunnel"},
            {"subclass": "steps"},
        ):
            self.transport[-1] = line, WALK | tag
            search = self.finish().hall_searches[0]
            self.assertFalse(search.approaches)
            self.assertEqual(search.reason, "no mapped platform entry")

    def test_local_graph_budget_and_bounded_detour(self):
        graph = local_walk_graph([line for line, _ in self.transport], 0.8)
        self.assertIsNone(walk_detour_path(graph, (0, 0), (19, 0), 18))
        self.assertEqual(walk_detour_path(graph, (0, 0), (19, 0), 19).length, 19)
        line = shapely.LineString(
            [(i, 0) for i in range(MAXIMUM_LOCAL_WALK_VERTICES + 1)]
        )
        self.assertFalse(local_walk_graph([line], 0.8))

    def test_exact_limiting_grade_never_becomes_a_contradiction(self):
        self.assertEqual(upper_mm(Fraction(9, 10**6)), 3)
        self.assertEqual(upper_mm(Fraction(9, 10**6) + Fraction(1, 10**25)), 4)
        axis = shapely.LineString([(0, 0), (3, 4), (8, 4)])
        for z in (0.8, -0.8, 0.800001):
            bound = contact_bound(axis, 0, (8, 4, z), 0.8, 0.08, 0.0)
            self.assertEqual(bound.run_upper_mm, 10000)
            self.assertEqual(bound.deficit_mm, 0)
        for point in ((8.0001, 4, 2), (8, 4.4001, 2), (-1, -1, 2)):
            self.assertIsNone(contact_bound(axis, 0, point, 0.8, 0.08, 0.02))
        with self.assertRaises(ValueError):
            contact_bound(axis, 0, (8, 4, 2), 0.8, 0.0, 0.0)


class WalkClearance(unittest.TestCase):
    def test_window_matches_triangle_boxes_including_shared_planes(self):
        rng = np.random.default_rng(17)
        vertices = rng.integers(-6, 7, size=(100, 3))
        faces = rng.integers(0, len(vertices), size=(2000, 3))
        for low, high in (
            ([-1, 0, -1], [1, 0, 1]),
            ([1, 2, 3], [7, 6, 5]),
            ([-8] * 3, [-7] * 3),
        ):
            expected = faces[
                (
                    (vertices[faces].max(axis=1) >= low)
                    & (vertices[faces].min(axis=1) <= high)
                ).all(axis=1)
            ]
            np.testing.assert_array_equal(
                box_faces(vertices, faces, low, high), expected
            )

    def test_opposite_directions_share_a_window_only_at_a_common_origin(self):
        wall = np.array([[1.0, -1.0, 0.0], [1.0, 1.0, 0.0], [1.0, 0.0, 3.0]])
        meshes = {"wall": (wall, np.array([[0, 1, 2]]))}
        a, b = (shapely.LineString([(0, 0), (x, 0)]) for x in (-4, 4))
        left, right = headroom_conflicts(meshes, [a, b], 0.0, 0.8, 0.08, 0.02)
        self.assertFalse(left)
        self.assertEqual(len(right), 1)
        with self.assertRaisesRegex(ValueError, "fixed start"):
            tuple(headroom_conflicts(meshes, [a, b.reverse()], 0.0, 0.8, 0.08, 0.02))
        with self.assertRaisesRegex(ValueError, "limits"):
            tuple(headroom_conflicts(meshes, [a], 0.0, 0.8, 0.0, 0.0))

    def test_clearance_margin_after_a_turn_uses_the_entire_run(self):
        axis = shapely.LineString([(0, 0), (3, 4), (7, 4)])
        face = np.array([[5.0, 3.0, 0.0], [5.0, 5.0, 0.0], [5.0, 4.0, 3.0]])
        meshes = {"panel": (face, np.array([[0, 1, 2]]))}
        ((hit,),) = headroom_conflicts(meshes, [axis], 0.0, 0.8, 0.08, 0.02)
        self.assertGreaterEqual(hit.run_upper_mm, 7000)
        self.assertLess(hit.intrusion_mm, 470)
