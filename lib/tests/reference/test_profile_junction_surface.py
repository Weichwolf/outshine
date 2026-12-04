import unittest

import numpy as np
import shapely
from outshine.architecture.transport.bridge_passages import route_sections
from outshine.architecture.transport.crossing_profiles import fit_crossing_profiles
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.passage_pavement import profile_triangles
from outshine.architecture.transport.profile_junction_surface import (
    fit_crossing_profiles_with_junction,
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
        result = fit_crossing_profiles_with_junction(
            profiles, (), (0, 1), window, maximum_grade=0.08
        )
        self.assertIsNotNone(result)
        approaches, surface = result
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
