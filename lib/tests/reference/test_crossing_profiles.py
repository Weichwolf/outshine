import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.crossing_grades import walk_needs_fit
from outshine.architecture.transport.crossing_profiles import (
    ProfileCrossing,
    ProfileJoin,
    fit_crossing_profiles,
)
from outshine.architecture.transport.pavement_crossing_fit import _local_panels
from outshine.architecture.transport.rail_ballast import overpass_ballast_limits
from outshine.architecture.transport.rail_profiles import ballast_profile
from outshine.contracts import Mesh
from outshine.geometry import surface_overlay as overlay
from outshine.geometry.face_windows import MeshFaceWindows, scan_window_faces
from outshine.geometry.route_sections import route_sections
from outshine.geometry.surface_overlay import face_height, surface_overlay


def profile(axis, width, grade, change, *, pin_all=False, open_start=False):
    station, sections, _, _ = route_sections(shapely.LineString(axis), width)
    pins = range(len(station)) if pin_all else (len(station) - 2, len(station) - 1)
    if not pin_all and not open_start:
        pins = (0, 1, *pins)
    return ballast_profile(
        station,
        sections,
        np.zeros(len(station)),
        np.full(len(station), -np.inf),
        fixed_stations=[(i, 0.0) for i in pins],
        maximum_grade=grade,
        maximum_grade_change=change,
    )


class CrossingProfilesTest(unittest.TestCase):
    def test_walk_grade_screen_checks_only_steep_overlapping_panels(self):
        xyz = np.array([
            [0., 0., 0.], [1., 0., .04], [0., 1., 0.],
            [1., 0., 0.], [2., 0., 0.], [1., 1., .08],
        ])
        faces = np.arange(6).reshape(2, 3)
        panels = shapely.polygons(xyz[faces, :2])
        limits = (.05, .02)
        forward = np.eye(2)
        turned = np.array([[0., 1.], [-1., 0.]])
        left = shapely.box(0., 0., 1., 1.)
        both = shapely.box(0., 0., 2., 1.)
        with patch.object(shapely, "intersection", side_effect=AssertionError):
            self.assertFalse(walk_needs_fit([(xyz, faces[:1], panels[:1])], [(left, forward)], limits))
        surfaces = [(xyz, faces, panels)]
        self.assertFalse(walk_needs_fit(surfaces, [(left, forward)], limits))
        self.assertTrue(walk_needs_fit(surfaces, [(left, forward), (left, turned)], limits))
        self.assertTrue(walk_needs_fit(surfaces, [(both, forward)], limits))

    def test_window_scan_matches_closed_face_bounds(self):
        vertices = np.array(
            [(-2, 0), (2, 0), (0, 2), (1, 1), (2, 2), (np.nan, 0), (0, -2)]
        )
        triangles = np.array(
            [[0, 1, 2], [1, 3, 4], [1, 4, 1], [0, 5, 1], [0, 1, -1]]
        )
        for points, faces in (
            (vertices, triangles[::-1]),
            (np.tile(vertices, (20, 1)), triangles),
            (vertices, np.array([[0, 1, 2, 3], [1, 4, 4, 1]])),
            (vertices, triangles[:0]),
        ):
            corners = points[faces]
            for bounds in ((-1, -1, 1, 1), (0, 0, 0, 0), (3, 3, 4, 4)):
                expected = (corners.max(axis=1) >= bounds[:2]) & (
                    corners.min(axis=1) <= bounds[2:]
                )
                np.testing.assert_array_equal(
                    scan_window_faces(points, faces, bounds),
                    np.flatnonzero(expected.all(axis=1)),
                )

    def test_crossing_windows_follow_replaced_meshes_and_preserve_face_order(self):
        x, y = np.meshgrid(np.arange(20.0), np.arange(20.0))
        vertices = np.c_[x.ravel(), y.ravel(), (0.01 * x + 0.02 * y).ravel()]
        cells = (np.arange(19)[:, None] + 20 * np.arange(19)[None, :]).ravel()
        corners = cells[:, None] + [0, 1, 20, 21]
        faces = corners[:, [[0, 1, 3], [0, 3, 2]]].reshape(-1, 3)[::-1]
        windows = MeshFaceWindows()
        origin, axes = np.array([2, -3]), np.array([[0, 1], [-1, 0]])
        for surface in (
            (vertices, faces),
            (vertices + [8, 0, 0], faces),
            (vertices, faces[::-1]),
        ):
            for area in (shapely.box(2, 3, 6, 7), shapely.box(19, 4, 24, 9)):
                inputs = {"road": surface}, origin, axes, area
                ((_, (xyz, indices, panels)),) = _local_panels(*inputs, windows=windows)
                ((_, (expected_xyz, expected_indices, expected_panels)),) = (
                    _local_panels(*inputs)
                )
                np.testing.assert_array_equal(xyz, expected_xyz)
                np.testing.assert_array_equal(indices, expected_indices)
                np.testing.assert_array_equal(
                    shapely.get_coordinates(panels),
                    shapely.get_coordinates(expected_panels),
                )

    def test_surface_match_checks_the_area_between_seams(self):
        xy = np.array([(0, 0), (2, 0), (2, 1), (0, 1)])
        design = Mesh(np.c_[xy, np.zeros(len(xy))], [[0, 1, 2], [0, 2, 3]])
        area = shapely.box(0, 0, 2, 1)
        xy = np.array(
            [(0, 0), (1, 0), (1, 1), (0, 1), (1, 0), (2, 0), (2, 1), (1, 1)],
            dtype=float,
        )
        faces = [[0, 1, 3], [1, 2, 3], [4, 5, 7], [5, 6, 7]]
        fitted = Mesh(np.c_[xy, np.zeros(len(xy))], faces)
        self.assertTrue(overlay.has_matching_surface(fitted, design, area, 0.006))
        xyz = fitted.vertices.copy()
        xyz[4:, 0] += 0.01
        cracked = Mesh(xyz, faces)
        self.assertFalse(overlay.has_matching_surface(cracked, design, area, 0.006))
        xyz = fitted.vertices.copy()
        xyz[4:, 2] = 0.01
        raised = Mesh(xyz, faces)
        self.assertFalse(overlay.has_matching_surface(raised, design, area, 0.006))

    def test_ballast_constraints_follow_soffit_facets_inside_a_wider_outline(self):
        deck = SimpleNamespace(
            footprint=shapely.box(0, 0, 8, 3),
            soffit_triangles=np.array([[[0, 0, 7], [0, 3, 7], [4, 0, 8]]], dtype=float),
        )
        panels = shapely.STRtree([shapely.box(1, 1, 5, 2), shapely.box(5, 1, 6, 2)])
        [(faces, xy, heights)] = overpass_ballast_limits((deck,), panels)
        np.testing.assert_array_equal(faces, np.zeros(len(xy)))
        self.assertGreater(len(heights), 0)
        self.assertTrue(np.isfinite(heights).all())
        self.assertTrue(np.all(xy[:, 0] < 4))

    def test_local_batched_overlay_matches_uncropped_face_pairs(self):
        grid = np.arange(-5.0, 6.0)
        x, y = np.meshgrid(grid, [-1.0, 1.0])
        xy = np.c_[x.ravel(), y.ravel()]
        cells = np.arange(len(grid) - 1)[:, None] + [0, 1, len(grid), len(grid) + 1]
        faces = cells[:, [[0, 1, 3], [0, 3, 2]]].reshape(-1, 3)
        high = Mesh(np.c_[xy, 5.0 + 0.1 * xy[:, 0]], faces)
        moved = xy + [0.3, 0.4]
        other_faces = cells[:, [[0, 1, 2], [1, 3, 2]]].reshape(-1, 3)
        low = Mesh(np.c_[moved, -0.2 * moved[:, 1]], other_faces)
        opening = shapely.box(-0.8, -0.3, 1.2, 0.9)
        first = shapely.polygons(high.vertices[high.triangles, :2])
        second = shapely.polygons(low.vertices[low.triangles, :2])
        expected = []
        for j, below in enumerate(second):
            for i, above in enumerate(first):
                contact = below.intersection(above).intersection(opening)
                if contact.area > 1e-9:
                    expected.extend(
                        (i, j, *point) for point in shapely.get_coordinates(contact)
                    )

        with (
            patch.object(overlay, "OVERLAY_PAIR_BATCH", 2),
            patch.object(overlay, "FACE_SCAN_BATCH", 3),
        ):
            xy, upper, lower = surface_overlay(high, low, opening)
        self.assertGreater(len(xy), 0)
        np.testing.assert_array_equal(np.c_[upper, lower, xy], expected)
        np.testing.assert_allclose(
            face_height(high, upper, xy) - face_height(low, lower, xy),
            5.0 + 0.1 * xy[:, 0] + 0.2 * xy[:, 1],
        )

    def test_routes_fit_together_over_the_full_crossing(self):
        rail = profile([(-50, 0), (50, 0)], 4.0, 0.03, 0.002)
        road = profile([(-18, -46), (18, 46)], 6.0, 0.08, 0.006)
        contact = ProfileCrossing(1, 0, shapely.box(-8, -8, 8, 8), 3.2)
        fixed_rail = profile([(-50, 0), (50, 0)], 4.0, 0.03, 0.002, pin_all=True)
        fixed_road = profile([(-18, -46), (18, 46)], 6.0, 0.08, 0.006, pin_all=True)
        self.assertEqual(fit_crossing_profiles((fixed_rail, road), (contact,)), ())
        self.assertEqual(fit_crossing_profiles((rail, fixed_road), (contact,)), ())
        rail_mesh, road_mesh = fit_crossing_profiles((rail, road), (contact,))
        xy, above, below = surface_overlay(road_mesh, rail_mesh, contact.area)
        clearance = face_height(road_mesh, above, xy) - face_height(
            rail_mesh, below, xy
        )
        self.assertGreaterEqual(clearance.min(), contact.clearance_m - 1e-7)
        self.assertLess(rail_mesh.vertices[:, 2].min(), 0)
        self.assertGreater(road_mesh.vertices[:, 2].max(), 0)
        for mesh, layout, maximum in ((rail_mesh, rail, 0.03), (road_mesh, road, 0.08)):
            height = mesh.vertices[::2, 2]
            np.testing.assert_allclose(height[[0, 1, -2, -1]], 0)
            self.assertLessEqual(
                abs(np.diff(height) / np.diff(layout.station)).max(), maximum + 1e-8
            )

    def test_rejects_a_clearance_impossible_at_fixed_grades(self):
        rail = profile([(-50, 0), (50, 0)], 4.0, 0.03, 0.002, pin_all=True)
        road = profile([(0, -30), (0, 30)], 6.0, 0.08, 0.006, pin_all=True)
        crossing = ProfileCrossing(1, 0, shapely.box(-8, -8, 8, 8), 4.7)
        self.assertEqual(fit_crossing_profiles((rail, road), (crossing,)), ())

    def test_grade_separated_crossing_carries_its_connected_road(self):
        rail = profile([(-55, -1), (55, -1)], 4.0, 0.03, 0.002)
        road = profile([(0, -60), (0, 60)], 6.0, 0.08, 0.006)
        branch = profile([(0, 2), (60, 8)], 3.0, 0.08, 0.006, open_start=True)
        short = profile([(0, 2), (12, 3.2)], 3.0, 0.08, 0.006, open_start=True)
        crossing = ProfileCrossing(1, 0, shapely.box(-6, -5, 6, 5), 3.9)
        edge = shapely.LineString([(0.15, 0.75), (-0.1, 3.2)])
        join = ProfileJoin(1, 2, edge)
        meshes = fit_crossing_profiles((rail, road, branch), (crossing,), joins=(join,))
        self.assertEqual(len(meshes), 3)
        _, road_mesh, branch_mesh = meshes
        xy, a, b = surface_overlay(road_mesh, branch_mesh, edge, boundary=True)
        self.assertGreater(len(xy), 2)
        np.testing.assert_allclose(
            face_height(road_mesh, a, xy), face_height(branch_mesh, b, xy), atol=1e-7
        )
        self.assertGreater(branch_mesh.vertices[:, 2].max(), 0.5)
        self.assertEqual(
            fit_crossing_profiles((rail, road, short), (crossing,), joins=(join,)), ()
        )

    def test_rejects_a_partially_owned_seam(self):
        first = profile([(-40, 0), (0, 0)], 4.0, 0.08, 0.006)
        second = profile([(0, 0), (40, 0)], 6.0, 0.08, 0.006)
        good = ProfileJoin(0, 1, shapely.LineString([(0, -2), (0, 2)]))
        bad = ProfileJoin(0, 1, shapely.LineString([(0, -2), (0, 2.1)]))
        self.assertEqual(
            len(fit_crossing_profiles((first, second), (), joins=(good,))), 2
        )
        self.assertEqual(fit_crossing_profiles((first, second), (), joins=(bad,)), ())

    def test_point_join_resolves_station_rounding_without_bridging_a_gap(self):
        first = profile([(-40, 0), (-1e-6, 0)], 4.0, 0.08, 0.006)
        second = profile([(1e-6, 0), (40, 0)], 6.0, 0.08, 0.006)
        self.assertEqual(
            len(
                fit_crossing_profiles(
                    (first, second), (), joins=(ProfileJoin(0, 1, shapely.Point(0, 0)),)
                )
            ),
            2,
        )
        self.assertEqual(
            fit_crossing_profiles(
                (first, second), (), joins=(ProfileJoin(0, 1, shapely.Point(1e-3, 0)),)
            ),
            (),
        )
