"""Proposed station cuts must survive isolated contact checks before site fitting."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import BuildingForm
from outshine.architecture.buildings.building_foundations import BuildingFoundation
from outshine.architecture.buildings.station_branches import ConcourseRevision
from outshine.architecture.buildings.station_earthworks import EarthworkFaces
from outshine.architecture.buildings.surface_platforms import SurfacePlatform
from outshine.architecture.site_plan import AccessPlan
from outshine.architecture.station_access import (
    finish_station_access,
    prepare_station_access,
)
from outshine.geometry.mesh_buffers import MeshBuffers, add_polygon_cap

from lib.tests.fixtures.infrastructure.hall_approach_review import _transfer_trial


def block(footprint, top=10.0):
    pad = BuildingFoundation(footprint, 0.5, -0.1, 0.0)
    return BuildingForm(
        footprint, 1.0, top, pad, (), "wall", 0.0, shapely.Polygon(), (), 1.0, None
    )


class HallTransfers(unittest.TestCase):
    def setUp(self):
        self.forms = (
            block(shapely.box(-3, -4, 9, 4)),
            block(shapely.box(9, -4, 20, 4)),
        )
        self.extent = shapely.box(-6, -10, 50, 10)
        self.platform = SurfacePlatform(
            shapely.box(20, -4, 45, 4),
            np.zeros(2),
            np.array([1.0, 0.0]),
            np.array([0.0, 1.0]),
            np.array([20.0, 45.0]),
            np.array([4.0, 4.0]),
            0.01,
        )
        link = SimpleNamespace(route=shapely.LineString([(-2, 0), (0, 0)]))
        self.hall = SimpleNamespace(link=link, elevation=0.0, source_layer=1, ceiling=3.0)
        self.access = AccessPlan(
            covered_walks=(link,),
            hall_concourses=(self.hall,),
            surface_platforms=(self.platform,),
        )
        self.transport = [
            (
                shapely.LineString([(0, 0), (25, 0)]),
                {"class": "path", "subclass": "footway", "level": 1},
            )
        ]
        self.meshes = MeshBuffers()
        add_polygon_cap(
            self.meshes, "paving", self.platform.footprint, self.platform.heights
        )
        self.meshes.pack()

    def prepare(self, forms=None, rails=(), platform=None, pavement=()):
        access = (
            self.access
            if platform is None
            else replace(self.access, surface_platforms=(platform,))
        )
        return prepare_station_access(
            access,
            self.forms if forms is None else forms,
            self.transport,
            self.extent,
            shapely.STRtree(rails),
            pavement=pavement,
        )

    def finish(self, trials):
        revision = finish_station_access(self.meshes, trials, {}, shapely.Polygon())
        self.assertIs(self.meshes, revision.meshes)
        self.assertFalse(trials.access.hall_searches)
        return revision.access.hall_searches[0].approaches[0]

    def test_shared_openings_and_a_seated_stair_remain_unpublished(self):
        before = [v.copy() for v in self.meshes["paving"]]
        plans = self.prepare()
        route = plans.plans[0].routes[0]
        trial = self.finish(plans)
        self.assertIs(trial.route, route)
        self.assertIs(trial.platform, self.platform)
        self.assertIsNotNone(trial.seated_platform)
        self.assertFalse(self.platform.landings)
        self.assertEqual(len(trial.seated_platform.landings), 1)
        fit = route.transfers[-1].transfer
        self.assertEqual(len(fit.openings), 2)
        self.assertTrue(any(o.sole < o.owner.foundation.sole_m for o in fit.openings))
        self.assertTrue(all(o.soffit > o.owner.soffit for o in fit.openings))
        for form in self.forms:
            self.assertTrue(form.corridor.is_empty)
            self.assertEqual(form.foundation.sole_m, -0.1)
        for actual, original in zip(self.meshes["paving"], before, strict=True):
            np.testing.assert_array_equal(actual, original)
        self.assertTrue(_transfer_trial(self.hall, trial)["seated"])
        broken = replace(fit, openings=(replace(fit.openings[0], soffit=0.0),))
        last = replace(route.transfers[-1], transfer=broken)
        with self.assertRaises(AssertionError):
            _transfer_trial(
                self.hall, replace(trial, route=replace(route, transfers=(last,)))
            )

    def test_rehearsal_keeps_foreign_faces_and_live_products(self):
        self.hall.footprint = shapely.box(-2, -2, 0.5, 2)
        plans = self.prepare()
        route = plans.plans[0].routes[0]
        transfer = route.transfers[-1].transfer
        soil = MeshBuffers()
        add_polygon_cap(soil, "ground", shapely.box(1, -2, 5, 2), lambda xy: 1.0)
        soil.pack()
        v, f = soil["ground"]
        own = EarthworkFaces.record("ground", v, f)
        self.meshes.add("ground", v, f)
        self.meshes.pack()
        # Later grading may reorder faces while retaining their exact geometry.
        self.meshes["ground"] = v, f[::-1]
        plans = replace(plans, earthworks=(own,))
        draft = plans.draft(route)
        for form, opening in zip(draft.forms, transfer.openings, strict=True):
            self.assertIs(form.corridor, opening.corridor)
            self.assertEqual(form.foundation.sole_m, opening.sole)
            self.assertEqual(form.soffit, opening.soffit)
            self.assertEqual(form.piers, opening.piers)
            self.assertTrue(form.passages)
            self.assertFalse(opening.owner.passages)
        before = {k: (v.copy(), f.copy()) for k, (v, f) in self.meshes.items()}
        result = draft.rehearse(self.meshes, {})
        self.assertFalse(result.obstructions)
        self.assertTrue(result.platform.landings)
        self.assertFalse(self.platform.landings)
        self.assertIn("station terrazzo", result.meshes)
        self.assertEqual(set(before), set(self.meshes))
        for name, original_pair in before.items():
            for actual, original in zip(self.meshes[name], original_pair, strict=True):
                np.testing.assert_array_equal(actual, original)
        # Same material and position, different owner. Keep this second panel.
        self.meshes.add("ground", v, f)
        self.meshes.pack()
        self.assertEqual(draft.rehearse(self.meshes, {}).obstructions, ("ground",))
        self.meshes["ground"] = v.copy(), f
        self.meshes["ground"][0][0, 2] += 0.01
        self.assertEqual(draft.rehearse(self.meshes, {}).obstructions, ("ground",))
        self.assertNotIn("station terrazzo", self.meshes)

    def test_foreign_revisions_and_ground_paving_cannot_supply_a_landing(self):
        plans = self.prepare()
        route = plans.plans[0].routes[0]
        with self.assertRaisesRegex(ValueError, "different station"):
            plans.draft(replace(route))
        with self.assertRaisesRegex(ValueError, "different building"):
            replace(plans, forms=(self.forms[0], replace(self.forms[1]))).draft(route)
        ground = {"paving": (slice(None),)}
        self.assertIsNone(plans.draft(route).rehearse(self.meshes, ground))
        review = finish_station_access(self.meshes, plans, ground, shapely.Polygon())
        self.assertIsNone(review.access.hall_searches[0].approaches[0].seated_platform)

    def test_shared_rest_extends_only_as_far_as_needed(self):
        self.hall.footprint = shapely.box(-2, -2, 0.5, 2)
        route = self.prepare().plans[0].routes[0]
        initial = route.transfers[-1].transfer.stair
        rises = np.flatnonzero(np.diff(initial.heights)) + 1
        middle = np.flatnonzero(np.diff(rises) > 1).item()
        lower, upper = rises[middle : middle + 2]
        x = initial.sections[:, 0, 0]
        z = initial.heights[lower]
        surface = MeshBuffers()
        add_polygon_cap(
            surface,
            "sidewalk",
            shapely.box(x[lower] - 0.1215, -2, x[upper] + 0.0555, 2),
            lambda xy: z - 0.02 + 0.004 * xy[:, 1],
        )
        surface.pack()
        v, f = surface["sidewalk"]
        self.meshes.add("sidewalk", v, f)
        self.meshes.pack()
        plans = self.prepare(pavement=((v, f),))
        revised = plans.plans[0].routes[0]
        trial = revised.transfers[-1]
        stair = trial.transfer.stair
        self.assertIsNone(trial.profile_failure)
        self.assertEqual(trial.extensions_mm, (122, 56))
        # Reducing either extension by a millimetre leaves a corner outside.
        rest = shapely.union_all(stair.treads[lower:upper])
        self.assertAlmostEqual(rest.bounds[0], x[lower] - 0.122, places=6)
        self.assertAlmostEqual(rest.bounds[2], x[upper] + 0.056, places=6)
        self.assertLess(x[lower] - 0.1215, rest.bounds[0] + 0.001)
        self.assertGreater(x[upper] + 0.0555, rest.bounds[2] - 0.001)
        self.assertAlmostEqual(stair.heights[lower], z - 0.0136)
        np.testing.assert_array_equal(
            stair.sections[[0, -1]], initial.sections[[0, -1]]
        )
        for run in (rises[: middle + 1], rises[middle + 1 :]):
            np.testing.assert_allclose(
                np.diff(stair.sections[run], axis=0),
                np.diff(initial.sections[run], axis=0),
                atol=1e-6,
            )
            self.assertLess(np.ptp(np.diff(stair.heights)[run - 1]), 1e-12)
        other = self.prepare(pavement=((v, f[::-1]),)).plans[0].routes[0]
        np.testing.assert_array_equal(
            stair.sections, other.transfers[-1].transfer.stair.sections
        )
        draft = plans.draft(revised)
        spans = {"sidewalk": (slice(None),)}
        result = draft.rehearse(self.meshes, spans)
        self.assertFalse(result.obstructions)
        np.testing.assert_array_equal(result.meshes["sidewalk"][0], v)
        self.assertIsNone(draft.rehearse(self.meshes, {}))
        self.meshes["sidewalk"][0][:, 2] -= 0.002
        self.assertIsNone(draft.rehearse(self.meshes, spans))

    def test_unfit_walk_does_not_replace_the_original_flight(self):
        base = self.prepare().plans[0].routes[0].transfers[-1].transfer.stair
        for area, slope, reason in (
            (shapely.box(0, -1, 25, 1), 0.0, "insufficient end tread"),
            (shapely.box(0, -1, 25, 1), 0.01, "walk exceeds finish allowance"),
        ):
            mesh = MeshBuffers()
            add_polygon_cap(
                mesh, "sidewalk", area, lambda xy, slope=slope: 2 + slope * xy[:, 1]
            )
            mesh.pack()
            route = self.prepare(pavement=mesh.values()).plans[0].routes[0]
            trial = route.transfers[-1]
            self.assertEqual(trial.profile_failure, reason)
            np.testing.assert_array_equal(trial.transfer.stair.sections, base.sections)
            np.testing.assert_array_equal(trial.transfer.stair.heights, base.heights)

    def test_impossible_second_block_leaves_no_partial_cut(self):
        for other, reason in (
            (replace(self.forms[1], top=2.0), "insufficient roof depth"),
            (block(shapely.box(9, -1, 20, 1)), "lost pier"),
            (replace(self.forms[1], foundation=None), "unsupported foundation"),
            (replace(self.forms[1], minimum_height=1.0), "reserved storey"),
        ):
            trials = self.prepare((self.forms[0], other))
            attempts = trials.plans[0].routes[0].transfers
            self.assertEqual(len(attempts), 20)
            self.assertTrue(all(t.transfer is None for t in attempts))
            self.assertIn(reason, {t.reason for t in attempts})
            self.assertIsNone(self.finish(trials).seated_platform)

    def test_boarding_and_surface_rail_reservations(self):
        edge = shapely.LineString([(20, 1.1), (45, 1.1)])
        protected = replace(self.platform, boarding_edges=(edge,))
        for trials, reason in (
            (self.prepare(platform=protected), "boarding edge"),
            (self.prepare(rails=[shapely.box(19, -2, 21, 2)]), "rail corridor"),
        ):
            self.assertEqual(trials.plans[0].routes[0].transfers[-1].reason, reason)
            self.assertIsNone(self.finish(trials).seated_platform)

    def test_window_order_and_surface_revision(self):
        def signature(plans):
            trials = plans.plans[0].routes[0].transfers
            return [(t.advance, t.reason) for t in trials], [
                (o.owner.polygon, o.sole, o.soffit, o.piers)
                for o in trials[-1].transfer.openings
            ]

        plans = self.prepare()
        self.assertEqual(signature(plans), signature(self.prepare(self.forms[::-1])))
        revised = replace(self.platform, footprint=shapely.box(22, -4, 45, 4))
        gallery = ConcourseRevision(
            self.meshes,
            replace(self.access, surface_platforms=(revised,)),
            shapely.Polygon(),
        )
        with patch(
            "outshine.architecture.station_access.fit_concourse", return_value=gallery
        ):
            trial = self.finish(plans)
        self.assertIs(trial.platform, revised)
        self.assertEqual(trial.axis.length, 22)
        self.assertEqual(plans.plans[0].routes[0].axis.length, 20)

    def test_absent_paving_and_incomplete_treads_cannot_pass(self):
        plans = self.prepare()
        with patch("outshine.architecture.buildings.hall_draft.draw_suspended_stair"):
            self.assertIsNone(self.finish(plans).seated_platform)
        self.meshes["paving"][0][:, 2] += 0.001
        self.assertIsNone(self.finish(plans).seated_platform)
        self.meshes.clear()
        self.assertIsNone(self.finish(plans).seated_platform)
