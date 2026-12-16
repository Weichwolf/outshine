"""Whole-face height bounds, fixed contacts and bounded failure behaviour."""

import unittest

import numpy as np
from outshine.architecture.transport import HeightBudget, fit_surface_heights
from outshine.contracts import Mesh


class TransportHeights(unittest.TestCase):
    def setUp(self):
        self.vertices = np.array([[0., 0., 0.], [1, 0, .08], [0, 1, .08]])
        self.faces = np.array([[0, 1, 2]])
        self.frames = np.array([np.eye(2) / .08])

    def check(self, mesh, frames):
        p = mesh.vertices[mesh.triangles]
        normal = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
        gradient = -normal[:, :2] / normal[:, 2:3]
        self.assertLessEqual(np.linalg.norm(np.einsum("fki,fi->fk", frames, gradient), axis=1).max(), 1.0000001)

    def test_analytic_triangle_shared_buffers_and_immutable_result(self):
        source = Mesh(self.vertices, self.faces)
        result = fit_surface_heights(source, self.frames)
        self.assertIsNotNone(result.mesh)
        self.check(result.mesh, self.frames)
        self.assertAlmostEqual(result.report["maximum_height_change_m"], (.08 - .08 / np.sqrt(2)) * .5, places=7)
        np.testing.assert_array_equal(source.vertices, self.vertices)
        np.testing.assert_array_equal(result.mesh.vertices[:, :2], self.vertices[:, :2])
        np.testing.assert_array_equal(result.mesh.triangles, source.triangles)
        with self.assertRaises(TypeError):
            result.report["valid"] = False
        with self.assertRaises(ValueError):
            result.mesh.vertices[0] = 0

    def test_prior_feasible_does_no_solver_work(self):
        source = Mesh(self.vertices * [1, 1, .1], self.faces)
        result = fit_surface_heights(source, self.frames)
        self.assertIs(result.mesh, source)
        self.assertEqual(result.report["solver_status"], "prior_feasible")
        self.assertEqual(result.report["iterations"], 0)

    def test_anisotropy_and_rotation_translation_preserve_the_bound(self):
        frame = np.array([[[1 / .08, 0.], [0., 1 / .025]]])
        for rotation in (np.eye(2), np.array([[0., -1], [1, 0]])):
            vertices = self.vertices.copy()
            vertices[:, :2] = vertices[:, :2] @ rotation.T + [1e6, -7e5]
            vertices[:, 2] += 163.
            frames = frame @ rotation.T
            source = Mesh(vertices, self.faces)
            result = fit_surface_heights(source, frames)
            self.assertIsNotNone(result.mesh)
            self.check(result.mesh, frames)
            np.testing.assert_array_equal(result.mesh.vertices[:, :2], source.vertices[:, :2])

    def test_fixed_and_infeasible_contacts(self):
        source = Mesh(self.vertices, self.faces)
        feasible = fit_surface_heights(source, self.frames, fixed={0: 0.})
        self.assertAlmostEqual(feasible.mesh.vertices[0, 2], 0., places=7)
        failed = fit_surface_heights(source, self.frames, fixed={0: 0., 1: 2.})
        self.assertIsNone(failed.mesh)
        self.assertFalse(failed.report["valid"])
        self.assertEqual(failed.report["solver_status"], "PrimalInfeasible")

    def test_thin_bank_face_preserves_fixed_edge_under_load(self):
        xy = np.indices((5, 5)).reshape(2, -1).T.astype(float)
        xy[0] = [0.997, 0.02]
        origins = np.arange(25).reshape(5, 5)[:-1, :-1].ravel()
        faces = origins[:, None, None] + np.array([[0, 5, 6], [0, 6, 1]])
        source = Mesh(np.c_[xy, np.full(25, 25.0)], faces.reshape(-1, 3))
        frames = np.repeat(self.frames, len(source.triangles), axis=0)
        pins = dict.fromkeys(range(0, 25, 5), 0.1)
        fit = fit_surface_heights(source, frames, fixed=pins, area_weighted=True)
        self.check(fit.mesh, frames)
        np.testing.assert_array_equal(fit.mesh.vertices[::5, 2], 0.1)

    def test_fixed_edge_with_bending_and_an_off_vertex_ceiling(self):
        from scipy.sparse import csc_matrix

        vertices = np.array([[0, 0, 5.0], [1, 0, 5.0], [0, 1, 5.0], [1, 1, 5.0]])
        source = Mesh(vertices, np.array([[0, 1, 2], [1, 3, 2]]))
        frames = np.repeat(self.frames, 2, axis=0)
        fit = fit_surface_heights(
            source,
            frames,
            fixed={2: 4.95, 0: 4.95},
            ranges={1: (4.94, 5.02)},
            ceiling=(csc_matrix([[0.5, 0.5, 0, 0]]), np.array([4.965])),
            area_weighted=True,
            bend_length_m=2.0,
        )
        self.check(fit.mesh, frames)
        z = fit.mesh.vertices[:, 2]
        np.testing.assert_array_equal(z[[0, 2]], 4.95)
        self.assertAlmostEqual(z[1], 4.98, places=6)
        self.assertLess(abs(z[3] - z[1]), 0.001)

    def test_preferred_grade_keeps_the_forced_slope_at_the_fixed_edge(self):
        from scipy.sparse import csc_matrix

        source = Mesh(self.vertices * [1, 1, 0.5] + [0, 0, 163], self.faces)
        slopes = csc_matrix([[-1, 1, 0], [-1, 0, 1]])
        for weighted in (False, True):
            result = fit_surface_heights(
                source,
                self.frames,
                fixed={0: 163, 1: 163.04},
                ceiling=(slopes, [0.05, 0.05]),
                preferred_ceiling=(0.02, [2, 2]),
                area_weighted=weighted,
            )
            self.check(result.mesh, self.frames)
            np.testing.assert_allclose(
                result.mesh.vertices[:, 2], [163, 163.04, 163.02], atol=1e-7, rtol=0
            )

    def test_fully_fixed_surface_still_checks_grade_and_contact_ranges(self):
        source = Mesh(self.vertices, self.faces)
        pins = {2: 0.04, 0: 0.0, 1: 0.03}
        for weighted in (True, False):
            fit = fit_surface_heights(
                source, self.frames, fixed=pins, area_weighted=weighted
            )
            np.testing.assert_array_equal(fit.mesh.vertices[:, 2], [0.0, 0.03, 0.04])
            self.assertEqual(fit.report["iterations"], 0)
        steep = fit_surface_heights(source, self.frames, fixed={**pins, 1: 1.0})
        self.assertIsNone(steep.mesh)
        conflict = fit_surface_heights(
            source, self.frames, fixed=pins, ranges={2: (1.0, 2.0)}
        )
        self.assertIsNone(conflict.mesh)

    def test_untimed_fit_still_obeys_iteration_limit(self):
        source = Mesh(self.vertices, self.faces)
        budget = HeightBudget(time_limit_s=float("inf"), max_iterations=1)
        result = fit_surface_heights(source, self.frames, budget=budget)
        self.assertEqual(result.report["solver_status"], "MaxIterations")
        self.assertEqual(result.report["iterations"], 1)
        self.assertNotIn("solver_time_limit_s", result.report)
        with self.assertRaises(ValueError):
            HeightBudget(time_limit_s=float("nan"))

    def test_budgets_produce_explained_absence(self):
        source = Mesh(self.vertices, self.faces)
        for budget, reason in ((HeightBudget(max_vertices=2), "input_budget_exhausted"),
                               (HeightBudget(time_limit_s=0), "time_budget_exhausted")):
            result = fit_surface_heights(source, self.frames, budget=budget)
            self.assertIsNone(result.mesh)
            self.assertFalse(result.report["valid"])
            self.assertEqual(result.report["reason"], reason)
        expired = fit_surface_heights(source, self.frames, budget=HeightBudget(time_limit_s=1e-12))
        if expired.mesh is not None:
            self.check(expired.mesh, self.frames)
            self.assertTrue(expired.report["valid"])

    def test_bad_frames_contacts_and_projected_geometry_are_rejected(self):
        source = Mesh(self.vertices, self.faces)
        for frames in (np.zeros((1, 2, 2)), np.ones((2, 2, 2)), self.frames * float("nan")):
            with self.subTest(frames=frames.tolist()), self.assertRaises(ValueError):
                fit_surface_heights(source, frames)
        for fixed in ({3: 0.}, {0: float("inf")}, {-1: 0.}):
            with self.assertRaises(ValueError):
                fit_surface_heights(source, self.frames, fixed=fixed)
        vertices = self.vertices.copy()
        vertices[:, 1] = 0
        with self.assertRaises(ValueError):
            fit_surface_heights(Mesh(vertices, self.faces), self.frames)
        for budget in ({"time_limit_s": -1}, {"max_iterations": 0}, {"max_faces": 2.5}):
            with self.assertRaises(ValueError):
                HeightBudget(**budget)


if __name__ == "__main__":
    unittest.main()
