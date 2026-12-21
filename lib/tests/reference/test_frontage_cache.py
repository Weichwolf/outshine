"""Reuse fitted entrances only across unchanged building and ground contacts."""

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.buildings import (
    entrance_walks,
    entrances,
    frontage_cache,
    plinth_grade_contacts,
)
from outshine.architecture.buildings.building_envelope import BuildingVolume
from outshine.architecture.buildings.building_form import BuildingForm
from outshine.architecture.buildings.building_foundations import BuildingFoundation
from outshine.architecture.buildings.entrance_walks import EntranceWalk
from outshine.architecture.buildings.entrances import Frontage, pave_entrances
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.wall_ground import WallGround


class FrontageCacheTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        home = shapely.orient_polygons(shapely.box(-7, 0, 7, 15))
        self.form = BuildingForm(
            home, .05, 4.05, BuildingFoundation(home, 0., -.5, 6.), (), "wall",
            0., shapely.Polygon(), (), 0., None,
        )
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        soil = np.array([(-12., -10, 0), (12., -10, 0), (12., 0, 0), (-12., 0, 0)])
        walk = np.array([(-8, -8.9, 0), (8, -8.9, 0), (8, -7.1, 0), (-8, -7.1, 0)])
        self.args = {
            "forms": [self.form], "neighbours": [[]], "features": [], "water": shapely.Polygon(),
            "ground": {"ground": (soil, faces)}, "pavement": {"sidewalk": (walk, faces)},
            "wall_ground": WallGround({"ground": (soil, faces)}),
        }

    def build(self):
        return frontage_cache.fitted_frontages(**self.args, cache=self.directory)

    def test_stair_repairs_share_pavement_only_within_one_fit(self):
        with (
            patch.object(entrances, "_level_stair_contacts") as level,
            patch.object(entrances, "_shared_stair_walks") as shared,
        ):
            entrances.frontages(**self.args)
            first = level.call_args.args[4]()
            self.assertIs(first, shared.call_args.args[3]())
            points, faces = self.args["pavement"]["sidewalk"]
            self.args["pavement"]["sidewalk"] = (points + [0, 0, .1], faces)
            entrances.frontages(**self.args)
            second = level.call_args.args[4]()
        site = np.array([[0., -8.]])
        self.assertEqual(first.heights(site)[0], 0.)
        self.assertEqual(second.heights(site)[0], .1)

    def test_grading_reuses_only_unchanged_entrance_supports(self):
        contacts = plinth_grade_contacts.PlinthGradeContacts(
            [self.form], [self.form.polygon], [], self.args["water"], cache=self.directory,
        )
        surfaces = self.args["ground"] | self.args["pavement"]
        area = shapely.box(-1, -8, 1, -7)
        with (
            patch.object(frontage_cache, "frontages", wraps=frontage_cache.frontages) as fit,
            patch.object(plinth_grade_contacts, "added_ponding_depth", return_value=0) as drainage,
        ):
            self.assertTrue(contacts.accepts(surfaces, surfaces, area, {}, {}))
            self.assertEqual(fit.call_count, 1)
            points, faces = surfaces["sidewalk"]
            raised = surfaces | {"sidewalk": (points + [0, 0, .01], faces)}
            contacts.accepts(surfaces, raised, area, {}, {})
            self.assertEqual(fit.call_count, 2)
            drainage.return_value = 1
            self.assertFalse(contacts.accepts(surfaces, surfaces, area, {}, {}))
            self.assertEqual(drainage.call_count, 3)

    def test_fitted_ramp_is_reusable_and_corrupt_record_is_rebuilt(self):
        original = self.build()
        self.assertTrue(original[0].ramp)
        with patch.object(frontage_cache, "frontages", side_effect=AssertionError):
            warm = self.build()
        self.assertEqual(frontage_cache._encode(original), frontage_cache._encode(warm))
        key = frontage_cache._key(**self.args)
        path = self.directory / f"{key}.npz"
        path.write_bytes(path.read_bytes()[:100])
        with patch.object(frontage_cache, "frontages", wraps=frontage_cache.frontages) as fit:
            self.build()
            self.build()
            self.assertEqual(fit.call_count, 1)

    def test_plan_depends_on_current_levels_neighbours_occupants_and_barriers(self):
        key = frontage_cache._key(**self.args)
        volume = BuildingVolume(shapely.box(7, 0, 9, 5), 0, 3)
        for name, value in (
            ("forms", [replace(self.form, bottom=.15)]),
            ("forms", [replace(self.form, group=1)]),
            ("forms", [replace(self.form, foundation=None)]),
            ("neighbours", [[(volume, True)]]),
            ("water", shapely.box(-2, -5, 2, -4)),
            ("features", [("poi", shapely.Point(0, 1), {"class": "shop"})]),
            ("features", [("transportation", shapely.LineString([(0, 0), (1, 0)]), {"foot": "no"})]),
            ("wall_ground", WallGround(self.args["pavement"])),
        ):
            with self.subTest(name=name):
                self.assertNotEqual(key, frontage_cache._key(**(self.args | {name: value})))
        for layer in ("ground", "pavement"):
            points, _ = next(iter(self.args[layer].values()))
            points[0, 2] += .02
            self.assertNotEqual(key, frontage_cache._key(**self.args))
            points[0, 2] -= .02

    def test_shared_court_keeps_precision_and_emits_once(self):
        footprint = shapely.set_precision(shapely.box(0, 0, 1, 1), 1e-6)
        mesh = Mesh(np.array([[0., 0., 0.], [1., 0., 0.], [1., 1., 0.]]), np.array([[0, 1, 2]]))
        walk = EntranceWalk(
            footprint, mesh, shapely.LineString([(0, 0), (1, 0)]),
            (np.empty((0, 2, 3)), np.empty((0, 2))),
        )
        front = Frontage(1, np.float64(.5), .0, footprint, True, walk=walk)
        original = {3: front, 1: replace(front, side=2)}
        restored = frontage_cache._decode(frontage_cache._encode(original))
        self.assertEqual(list(restored), [3, 1])
        self.assertIs(restored[3].walk, restored[1].walk)
        self.assertEqual(shapely.get_precision(restored[3].walk.footprint), 1e-6)
        meshes = MeshBuffers()
        pave_entrances(meshes, restored)
        self.assertEqual(len(meshes["paving"][1]), 1)

    def test_solver_timeout_cannot_freeze_a_fallback(self):
        def interrupted(*args, **kwargs):
            entrance_walks._fit_heights()
            return {0: Frontage(0, .5, .0, shapely.box(0, 0, 1, 1), True)}

        status = SimpleNamespace(report={"solver_status": "MaxTime"})
        with (
            patch.object(entrance_walks, "fit_surface_heights", return_value=status),
            patch.object(frontage_cache, "frontages", side_effect=interrupted) as fit,
        ):
            self.build()
            self.build()
            self.assertEqual(fit.call_count, 2)
        self.assertFalse(entrance_walks.walk_timeout.get())
