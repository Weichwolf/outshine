"""A failed hall fit must leave all earlier ground products available."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.covered_access import PassagePlan
from outshine.architecture.site_plan import ArchitecturePlan, HallRejection
from outshine.architecture.station_access import StationAccess
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.world.ground_contacts import fit_ground_contacts


class HallReplay(unittest.TestCase):
    def test_retry_keeps_route_selection_private(self):
        from outshine.world.mesh import rehearse_hall

        result = object()
        with patch("outshine.world.mesh._assemble", side_effect=(None, result)) as build:
            self.assertIs(rehearse_hall(None, 100, select=next), result)
        first, second = build.call_args_list
        self.assertIs(first.args[-1], next)
        self.assertEqual(first.args, second.args)
        self.assertEqual(second.kwargs, {"try_platform_access": False})


class HallTrials(unittest.TestCase):
    def setUp(self):
        self.walk = SimpleNamespace(ground_branches=(object(), object()))
        self.passages = PassagePlan(walks=(self.walk,))
        self.meshes = MeshBuffers()
        self.meshes.add("stone", np.eye(3), [[0, 1, 2]])
        self.meshes.pack()
        self.vertices = np.eye(3)
        self.stations = {"shed": 5}
        self.rejections = (
            HallRejection(0, 42, shapely.box(1, 0, 3, 1), "missing side pavement"),
            HallRejection(0, 42, None, "missing stair"),
        )

    def fit(self, trial):
        with patch(
            "outshine.world.ground_contacts._fit_ground_contacts", side_effect=trial
        ):
            return fit_ground_contacts(
                self.meshes,
                None,
                None,
                None,
                self.vertices,
                (),
                architecture=ArchitecturePlan(),
                passage_plan=self.passages,
                terrain_lattice=self.vertices,
                surface_stations=self.stations,
            )

    def test_only_successful_ground_and_shed_revision_survives(self):
        def trial(
            meshes,
            *,
            vertices,
            terrain_lattice,
            surface_stations,
            passage_plan,
            **kwargs,
        ):
            self.assertIs(terrain_lattice, vertices)
            self.assertIs(passage_plan.walks, self.passages.walks)
            rejected = passage_plan.rejections
            self.assertEqual(surface_stations, {"shed": 5})
            self.assertFalse(meshes.surface_blends)
            np.testing.assert_array_equal(vertices, np.eye(3))
            np.testing.assert_array_equal(meshes["stone"][0], np.eye(3))
            index = len(rejected)
            vertices[:, 2] += index + 1
            meshes["stone"][0][:] += index + 1
            meshes.surface_blends[index] = True
            surface_stations["shed"] += index + 1
            if index < len(self.rejections):
                return self.rejections[index]
            return SimpleNamespace(
                support=SimpleNamespace(terrain_lattice=terrain_lattice),
                access=StationAccess((), (), (), (), passage_plan).access_plan(()),
            )

        result = self.fit(trial)
        self.assertEqual(result.access.hall_rejections, self.rejections)
        self.assertEqual(result.access.covered_walks, (self.walk,))
        self.assertFalse(self.passages.rejections)
        self.assertIs(result.support.terrain_lattice, self.vertices)
        np.testing.assert_array_equal(self.vertices[:, 2], [3, 3, 4])
        np.testing.assert_array_equal(self.meshes["stone"][0], np.eye(3) + 3)
        self.assertEqual(self.meshes.surface_blends, {2: True})
        self.assertEqual(self.stations, {"shed": 8})

    def test_rejection_applies_only_to_the_current_paired_walk(self):
        with self.assertRaises(ValueError):
            PassagePlan().reject_hall(self.rejections[0])
        ordinary = PassagePlan(walks=(SimpleNamespace(ground_branches=()),))
        with self.assertRaises(ValueError):
            ordinary.reject_hall(self.rejections[0])
        closed = self.passages.reject_hall(self.rejections[-1])
        with self.assertRaisesRegex(RuntimeError, "Repeated"):
            closed.reject_hall(self.rejections[0])

    def test_repeated_candidate_fails_without_committing(self):
        def trial(meshes, *, vertices, surface_stations, **kwargs):
            meshes.clear()
            vertices[:] = 9
            surface_stations["shed"] = 9
            return self.rejections[0]

        with self.assertRaisesRegex(RuntimeError, "Repeated"):
            self.fit(trial)
        self.assertEqual(self.stations, {"shed": 5})
        np.testing.assert_array_equal(self.vertices, np.eye(3))
        np.testing.assert_array_equal(self.meshes["stone"][0], np.eye(3))
