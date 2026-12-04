import unittest

import numpy as np
import shapely
from outshine.architecture.transport.bridge_passages import route_sections
from outshine.architecture.transport.crossing_profiles import fit_crossing_profiles
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.passage_pavement import profile_triangles
from outshine.architecture.transport.profile_junction_surface import (
    ProfileJunctionWindow,
    fit_crossing_profiles_with_junctions,
    fit_profile_junction,
)
from outshine.architecture.transport.rail_profiles import ballast_profile
from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler


def ribbon(points, widths, rise):
    station, sections, _, _ = route_sections(shapely.LineString(points), widths)
    return Mesh(
        np.c_[sections.reshape(-1, 2), np.repeat(rise(station), 2)],
        profile_triangles(len(station), width=2)[:, ::-1],
    )


class ProfileJunctionSurfaceTest(unittest.TestCase):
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
