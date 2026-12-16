"""Bounded exit trials and exact grade contradictions on emitted surfaces."""

import unittest
from dataclasses import replace
from fractions import Fraction
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.surface_platforms import SurfacePlatform
from outshine.architecture.site_plan import AccessPlan
from outshine.architecture.station_access import finish_station_access
from outshine.architecture.transport.grade_bounds import contact_bound, upper_mm
from outshine.architecture.transport.walk_graph import (
    MAXIMUM_LOCAL_WALK_VERTICES,
    local_walk_graph,
    walk_detour_path,
)
from outshine.geometry.mesh_buffers import MeshBuffers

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
            self.access,
            {},
            None,
            self.transport,
            shapely.box(-20, -20, 20, 20),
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

    def test_unsupported_corners_cannot_supply_a_contradiction(self):
        points, faces = self.meshes["paving"]
        for delta in ([0.0, 0.0, 0.01], [-0.001, 0.0, 0.0], [0.0, 0.2, 0.0]):
            moved = points.copy()
            moved[0] += delta
            self.meshes["paving"] = moved, faces
            self.assertEqual(
                self.finish().hall_searches[0].approaches[0].status, "unresolved"
            )
        self.meshes["paving"] = points, np.array([[0, 1, 0]])
        self.assertIsNone(self.finish().hall_searches[0].approaches[0].contact)
        self.meshes.clear()
        self.assertIsNone(self.finish().hall_searches[0].approaches[0].bound)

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
