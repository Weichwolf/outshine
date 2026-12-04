import unittest

import numpy as np
import shapely
from outshine.architecture.transport.bridge_passages import route_sections
from outshine.architecture.transport.crossing_profiles import (
    ProfileCrossing,
    ProfileJoin,
    fit_crossing_profiles,
)
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.passage_pavement import profile_triangles
from outshine.architecture.transport.profile_junction_surface import (
    ProfileJunctionWindow,
    fit_crossing_profiles_with_junctions,
    fit_profile_junction,
    junction_window_at_join,
)
from outshine.architecture.transport.rail_profiles import ballast_profile
from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import face_height, surface_overlay


def ribbon(points, widths, rise):
    station, sections, _, _ = route_sections(shapely.LineString(points), widths)
    return Mesh(
        np.c_[sections.reshape(-1, 2), np.repeat(rise(station), 2)],
        profile_triangles(len(station), width=2)[:, ::-1],
    )


class ProfileJunctionSurfaceTest(unittest.TestCase):
    def test_join_window_covers_its_overlap_and_leaves_an_unrelated_crossing(self):
        profiles = []
        for points in (
            [(-10, 0), (25, 0)],
            [(0, 0), (2, 6), (9, 6), (16, 0), (19, -6)],
        ):
            station, sections, _, _ = route_sections(
                shapely.LineString(points), 3.0, spread_miters=True
            )
            profiles.append(
                ballast_profile(
                    station,
                    sections,
                    np.zeros(len(station)),
                    np.full(len(station), -np.inf),
                )
            )
        contact = ProfileJoin(0, 1, shapely.Point(0, 0))
        window = junction_window_at_join(profiles, contact, maximum_grade=0.08)
        self.assertIsNotNone(window)
        self.assertEqual(window.approaches, (0, 1))
        self.assertTrue(window.footprint.covers(contact.contact))
        self.assertFalse(window.footprint.covers(shapely.Point(16, 0)))
        fit = fit_crossing_profiles_with_junctions(
            profiles, (), (window,), joins=(contact,)
        )
        self.assertIsNotNone(fit)
        _, (patch,) = fit
        self.assertTrue(patch.footprint.covers(contact.contact))
        self.assertFalse(patch.footprint.covers(shapely.Point(16, 0)))
        self.assertIsNone(
            junction_window_at_join(
                profiles, contact, maximum_grade=0.08, spacing_m=20.0
            )
        )
        no_overlap = ProfileJoin(0, 1, shapely.Point(8, 0))
        self.assertIsNone(
            junction_window_at_join(profiles, no_overlap, maximum_grade=0.08)
        )

    def test_replacement_keeps_the_cycle_approach_grade_inside_the_junction(self):
        profiles = []
        outlines = []
        for points, width, grade, target, ends in (
            ([(-30, 0), (30, 0)], 6.0, 0.10, lambda xy: 0.085 * xy[:, 0], (0, -1)),
            ([(4, 0), (4, 24)], 3.0, 0.04, lambda xy: 0.34 - 0.004 * xy[:, 1], (-1,)),
        ):
            station, sections, _, outline = route_sections(
                shapely.LineString(points), width
            )
            prior = target(sections.mean(axis=1))
            profiles.append(
                ballast_profile(
                    station,
                    sections,
                    prior,
                    np.full(len(station), -np.inf),
                    fixed_stations=[(i % len(station), prior[i]) for i in ends],
                    maximum_grade=grade,
                )
            )
            outlines.append(outline)
        window = ProfileJunctionWindow(
            (0, 1),
            shapely.box(-10, -4, 10, 10),
            0.10,
            approach_grade_limits=((1, 0.04),),
        )
        result = fit_crossing_profiles_with_junctions(profiles, (), (window,))
        self.assertIsNotNone(result)
        _, (patch,) = result
        v, f = patch.mesh.vertices, patch.mesh.triangles
        triangles = shapely.polygons(v[f, :2])
        cycle = shapely.area(shapely.intersection(triangles, outlines[1])) > 0.0
        grade = np.linalg.norm(_face_gradients(v[:, :2], f, v[:, 2]), axis=1)
        self.assertTrue(cycle.any())
        self.assertLessEqual(grade[cycle].max(), 0.04 + 1e-8)
        self.assertGreater(grade[~cycle].max(), 0.06)

    def test_joint_fit_moves_ports_and_keeps_clearance_under_the_replacement(self):
        profiles = []
        for axis, width, height, anchor_ends in (
            ([(-50, 0), (50, 0)], 6.0, 0.5, (0, -1)),
            ([(0, 0), (0, 45)], 4.0, 3.0, (-1,)),
            ([(0, -30), (0, 30)], 3.0, -2.5, (0, -1)),
        ):
            station, sections, _, _ = route_sections(shapely.LineString(axis), width)
            anchors = [(end % len(station), height) for end in anchor_ends]
            if len(profiles) == 2:
                anchors = list(enumerate(np.full(len(station), height)))
            profiles.append(
                ballast_profile(
                    station,
                    sections,
                    np.full(len(station), height),
                    np.full(len(station), -np.inf),
                    fixed_stations=anchors,
                    maximum_grade=0.10,
                )
            )
        window = shapely.box(-8, -8, 8, 8)
        crossing = ProfileCrossing(0, 2, shapely.box(-1.4, -2.7, 1.4, 2.7), 3.25)
        independent = fit_crossing_profiles(profiles, (crossing,))
        self.assertTrue(independent)
        self.assertIsNone(
            fit_profile_junction(independent[:2], window, maximum_grade=0.10)
        )
        result = fit_crossing_profiles_with_junctions(
            profiles, (crossing,), (ProfileJunctionWindow((0, 1), window, 0.10),)
        )
        self.assertIsNotNone(result)
        (main, branch, rail), (patch,) = result
        xy, a, b = surface_overlay(patch.mesh, rail, crossing.area)
        self.assertGreater(len(xy), 0)
        gap = face_height(patch.mesh, a, xy) - face_height(rail, b, xy)
        self.assertGreaterEqual(gap.min(), 3.25 - 1e-7)
        np.testing.assert_allclose(main.vertices[[0, -1], 2], 0.5, atol=1e-7)
        self.assertAlmostEqual(branch.vertices[-1, 2], 3.0)
        v, f = patch.mesh.vertices, patch.mesh.triangles
        grade = np.linalg.norm(_face_gradients(v[:, :2], f, v[:, 2]), axis=1)
        self.assertLessEqual(grade.max(), 0.10 + 1e-8)

        fixed = ProfileCrossing(0, rail, crossing.area, 3.25)
        fixed_fit = fit_crossing_profiles_with_junctions(
            profiles[:2], (fixed,), (ProfileJunctionWindow((0, 1), window, 0.10),)
        )
        self.assertIsNotNone(fixed_fit)
        _, (fixed_patch,) = fixed_fit
        xy, a, b = surface_overlay(fixed_patch.mesh, rail, crossing.area)
        self.assertGreater(len(xy), 0)
        gap = face_height(fixed_patch.mesh, a, xy) - face_height(rail, b, xy)
        self.assertGreaterEqual(gap.min(), 3.25 - 1e-7)

    def test_overlapping_ports_are_coupled_before_fitting_the_surface(self):
        profiles = []
        for points, width, height in (
            ([(-18, 0), (18, 0)], 6.0, 0.0),
            ([(0, 0), (18, 4)], 3.0, 0.5),
        ):
            station, sections, _, _ = route_sections(shapely.LineString(points), width)
            profiles.append(
                ballast_profile(
                    station,
                    sections,
                    np.full(len(station), height),
                    np.full(len(station), -np.inf),
                    maximum_grade=0.08,
                )
            )
        window = shapely.box(-8, -8, 8, 8)
        independent = fit_crossing_profiles(profiles, ())
        self.assertIsNone(fit_profile_junction(independent, window, maximum_grade=0.08))
        result = fit_crossing_profiles_with_junctions(
            profiles, (), (ProfileJunctionWindow((0, 1), window, 0.08),)
        )
        self.assertIsNotNone(result)
        approaches, (surface,) = result
        points = np.c_[np.full(15, 8.0), np.linspace(0.8, 2.9, 15)]
        expected = SurfaceSampler(surface.mesh).partition_heights(points)
        self.assertTrue(np.isfinite(expected).all())
        for approach in approaches:
            np.testing.assert_allclose(
                SurfaceSampler(approach).partition_heights(points), expected, atol=2e-6
            )

    def test_three_approaches_share_one_pavement_and_keep_their_ports(self):
        main = ribbon([(-18, 0), (18, 0)], 6.0, lambda s: 1.0 + 0.035 * (s - 18))
        arm = ribbon([(0, 0), (4, 18)], 4.0, lambda s: 1.0 + 0.045 * s)
        stage = fit_profile_junction(
            (main, arm), shapely.box(-10, -10, 10, 10), maximum_grade=0.08
        )
        self.assertIsNotNone(stage)
        surface = stage.mesh
        xy, faces = surface.vertices[:, :2], surface.triangles
        self.assertTrue(shapely.coverage_is_valid(shapely.polygons(xy[faces])))
        grade = _face_gradients(xy, faces, surface.vertices[:, 2])
        self.assertLessEqual(np.linalg.norm(grade, axis=1).max(), 0.08 + 1e-8)
        sample = SurfaceSampler(surface, xy_tolerance_m=2e-6)
        for edge, approach in (
            (np.c_[np.full(15, -10.0), np.linspace(-2.9, 2.9, 15)], main),
            (np.c_[np.full(15, 10.0), np.linspace(-2.9, 2.9, 15)], main),
            (np.c_[np.linspace(1.0, 3.4, 15), np.full(15, 10.0)], arm),
        ):
            inherited = SurfaceSampler(approach, xy_tolerance_m=2e-6)
            np.testing.assert_allclose(
                sample.partition_heights(edge),
                inherited.partition_heights(edge),
                atol=2e-6,
            )

    def test_declines_to_join_a_port_that_cannot_fit_the_grade(self):
        first = ribbon([(-18, 0), (18, 0)], 6.0, lambda s: np.zeros(len(s)))
        second = ribbon([(0, 0), (0, 18)], 4.0, lambda s: np.full(len(s), 3.0))
        self.assertIsNone(
            fit_profile_junction(
                (first, second), shapely.box(-8, -8, 8, 8), maximum_grade=0.08
            )
        )

    def test_contained_link_carries_pavement_between_close_junctions(self):
        west = ribbon([(-18, 0), (-3, 0)], 4.0, lambda s: np.full(len(s), 1.0))
        east = ribbon([(3, 0), (18, 0)], 4.0, lambda s: np.full(len(s), 1.3))
        link = ribbon([(-4, 0), (4, 0)], 4.0, lambda s: 1.0 + s * 0.3 / 8)
        branch = ribbon([(3, 0), (3, 18)], 3.0, lambda s: np.full(len(s), 1.3))
        result = fit_profile_junction(
            (west, east, link, branch),
            shapely.box(-12, -8, 12, 12),
            maximum_grade=0.08,
        )
        self.assertIsNotNone(result)
        mesh = result.mesh
        sample = SurfaceSampler(mesh, xy_tolerance_m=2e-6)
        stations = np.c_[np.linspace(-12, 12, 97), np.zeros(97)]
        heights = sample.partition_heights(stations)
        self.assertTrue(np.isfinite(heights).all())
        np.testing.assert_allclose(heights[[0, -1]], [1.0, 1.3], atol=2e-6)
        grade = _face_gradients(
            mesh.vertices[:, :2], mesh.triangles, mesh.vertices[:, 2]
        )
        self.assertLessEqual(np.linalg.norm(grade, axis=1).max(), 0.08 + 1e-8)

    def test_two_junctions_share_the_same_fitted_trunk(self):
        profiles = []
        for axis in (
            [(-25, 0), (25, 0)],
            [(-12, 0), (-12, 15)],
            [(12, 0), (12, 15)],
        ):
            station, sections, _, _ = route_sections(shapely.LineString(axis), 4.0)
            prior = sections.mean(axis=1) @ [0.02, 0.01]
            profiles.append(
                ballast_profile(
                    station, sections, prior, np.full(len(station), -np.inf)
                )
            )
        windows = (
            ProfileJunctionWindow((0, 1), shapely.box(-18, -5, -6, 7), 0.08),
            ProfileJunctionWindow((0, 2), shapely.box(6, -5, 18, 7), 0.08),
        )
        result = fit_crossing_profiles_with_junctions(profiles, (), windows)
        self.assertIsNotNone(result)
        (trunk, _, _), patches = result
        self.assertEqual(len(patches), 2)
        surfaces = SurfaceSampler(trunk)
        for endpoints, patch in zip(([-18, -6], [6, 18]), patches, strict=True):
            coords = np.c_[endpoints, [0.0, 0.0]]
            np.testing.assert_allclose(
                SurfaceSampler(patch.mesh).partition_heights(coords),
                surfaces.partition_heights(coords),
                atol=2e-6,
            )
