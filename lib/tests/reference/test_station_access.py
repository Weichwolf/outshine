"""Station revisions retain their owners through late pavement fitting."""

import unittest
from dataclasses import FrozenInstanceError
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.architecture import station_access
from outshine.architecture.station_access import StationAccess


class StationAccessTest(unittest.TestCase):
    def test_empty_fit_keeps_pavement_and_rejects_an_unrelated_owner(self):
        platform = SimpleNamespace(stops=())
        plan = StationAccess((platform,), (), (), ())
        points, faces = np.empty((0, 3)), np.empty((0, 3), dtype=int)
        same, (vertices, triangles) = plan.fit_boarding(platform, points, faces)
        self.assertIs(same, plan)
        self.assertIs(vertices, points)
        self.assertIs(triangles, faces)
        with self.assertRaises(ValueError):
            plan.fit_boarding(SimpleNamespace(stops=()), points, faces)
        with self.assertRaises(FrozenInstanceError):
            plan.platforms = ()

    def test_only_the_owner_is_revised_and_prior_mesh_is_stale(self):
        first, second = SimpleNamespace(stops=()), SimpleNamespace(stops=())
        plan = StationAccess((first, second), (), (), ())
        fitted, pavement = object(), object()
        with patch.object(
            station_access, "fit_boarding_walks", return_value=(fitted, pavement)
        ) as fit:
            updated, mesh = plan.fit_boarding(second, (), ())
            self.assertIs(mesh, pavement)
            self.assertIs(updated.platforms[0], first)
            self.assertIs(updated.platforms[1], fitted)
            self.assertIs(plan.platforms[1], second)
            with self.assertRaises(ValueError):
                updated.fit_boarding(second, (), ())
            fit.assert_called_once()

    def test_failed_ramp_fit_cannot_publish_an_intermediate_platform(self):
        original = SimpleNamespace(on_tunnel_approach=True)
        new = SimpleNamespace(on_tunnel_approach=True)
        apron, ramp, existing = object(), object(), object()
        plan = StationAccess((original,), (), (), (apron,))
        aprons = [existing]
        with (
            patch.object(
                station_access, "connect_open_platforms", return_value=((new,), (ramp,))
            ),
            patch.object(station_access, "fit_crossing_walks", return_value=(new,)),
            patch.object(
                station_access, "fit_platform_descents", side_effect=ValueError
            ) as fit,
            self.assertRaises(ValueError),
        ):
            plan.fit_approaches((), (), None, {}, None, (), aprons, ())
        self.assertEqual(fit.call_args.args[2], [existing, apron, ramp])
        self.assertEqual(aprons, [existing])
        self.assertIs(plan.platforms[0], original)
        self.assertEqual(plan.aprons, (apron,))
