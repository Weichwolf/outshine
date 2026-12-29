import unittest

import numpy as np
import shapely
from outshine.architecture.transport.grade_constraints import ROAD_CROSSFALL_LIMIT
from outshine.architecture.transport.rail_parameters import TRAM_GRADE_LIMIT
from outshine.architecture.transport.road_grades import SHOULDER_GRADE
from outshine.architecture.transport.street_relief import _fit_profile, street_datum
from outshine.terrain.lattice import lattice, terrain_height
from scipy import sparse


class StreetReliefTest(unittest.TestCase):
    def setUp(self):
        axis = np.arange(-96, 97, 4, dtype=float)
        self.vertices, self.quads = lattice(axis, axis, lambda xy: xy @ [0.01, 0.56])
        self.track = shapely.LineString([(-72, 0), (72, 0)])
        self.road = shapely.LineString([(-72, 6), (72, 6)])

    def fit(self, vertices, track, road, water=()):
        return street_datum(vertices, self.quads, (track,), ((road, 3.4, 0.17),), water)

    def test_levelling_a_track_can_transfer_grade_to_a_flat_bank(self):
        # Two free heights at one metre spacing between fixed rail and water.
        gradients = sparse.csc_matrix([[1, 0], [-1, 1], [0, -1]], dtype=float)
        limits = np.array([TRAM_GRADE_LIMIT, SHOULDER_GRADE, SHOULDER_GRADE])
        for rise in (-0.85, 0.85):
            prior = np.array([rise, 0.0, 0.0])
            shift = _fit_profile(
                sparse.eye(2, format="csc"),
                np.zeros(2),
                gradients,
                prior,
                limits,
                1,
                1,
                8,
            )
            self.assertIsNotNone(shift)
            grade = abs(gradients @ shift + prior)
            np.testing.assert_array_less(grade, limits + 1e-4)
            self.assertGreater(grade[2], 0.23)

    def test_parallel_street_and_tram_share_the_hillside(self):
        bank = shapely.box(-96, -96, 96, -64)
        fit = self.fit(self.vertices, self.track, self.road, [bank])
        x, y, _ = self.vertices.T
        fixed = (abs(x) == 96) | (abs(y) == 96) | (y <= -64)
        np.testing.assert_array_equal(fit[fixed], self.vertices[fixed])
        np.testing.assert_array_equal(fit[:, :2], self.vertices[:, :2])
        for centre in (0, 6):
            xy = np.array([[0, centre - 1.5], [0, centre + 1.5]])
            self.assertLess(np.ptp(terrain_height(fit, xy)) / 3, ROAD_CROSSFALL_LIMIT)
        reverse = self.fit(
            self.vertices, self.track.reverse(), self.road.reverse(), [bank]
        )
        np.testing.assert_allclose(fit, reverse, atol=1e-8)

    def test_only_at_grade_footways_reduce_crossfall(self):
        walk = shapely.LineString([(-52, 12), (52, 12)])
        tags = {"class": "path", "subclass": "footway"}
        ground = self.fit(self.vertices, self.track, self.road)

        def profile(properties):
            return street_datum(
                self.vertices,
                self.quads,
                (self.track,),
                ((self.road, 3.4, 0.17),),
                (),
                features=(("transportation", walk, properties),),
            )

        x = np.arange(-44, 45)

        def crossfall(fit):
            left, right = (
                terrain_height(fit, np.column_stack((x, np.full(len(x), y))))
                for y in (11.3, 12.7)
            )
            return np.max(abs(left - right)) / 1.4

        self.assertGreater(crossfall(ground), ROAD_CROSSFALL_LIMIT)
        self.assertLess(crossfall(profile(tags)), ROAD_CROSSFALL_LIMIT)
        self.assertLess(
            crossfall(profile(tags | {"subclass": "steps"})), ROAD_CROSSFALL_LIMIT
        )
        for extra in ({"brunnel": "tunnel"}, {"brunnel": "bridge", "layer": 1}):
            np.testing.assert_allclose(profile(tags | extra), ground)

    def test_only_connected_approaches_extend_the_bank(self):
        axis = np.arange(-280, 281, 8, dtype=float)
        vertices, quads = lattice(axis, axis, lambda xy: np.clip(xy[:, 1] * 0.9, 0, 55))
        street = (self.road, 6, 0.12)
        stations = np.arange(160, 225, dtype=float)
        points = np.column_stack((np.zeros_like(stations), stations))

        def approach(start):
            ramp = shapely.LineString([(0, start), (0, 224)])
            fitted = street_datum(
                vertices, quads, (self.track,), (street, (ramp, 6, 0.12)), ()
            )
            return terrain_height(fitted, points)

        # A continuous uphill approach must not flatten at a patch boundary.
        self.assertTrue(np.all(np.diff(approach(0)) > 0))
        np.testing.assert_array_equal(approach(104), 55)

    def test_unconnected_steep_track_has_no_earthworks_from_distant_street(self):
        axis = np.arange(-200, 201, 4, dtype=float)
        vertices, quads = lattice(axis, axis, lambda xy: xy[:, 1] * 0.65)
        other = shapely.LineString([(-72, 172), (72, 172)])
        both = street_datum(
            vertices, quads, (self.track, other), ((self.road, 3.4, 0.17),), ()
        )
        far = vertices[:, 1] >= 160
        np.testing.assert_array_equal(both[far], vertices[far])

    def test_shared_slope_retains_the_hill_while_easing_the_tram_approach(self):
        vertices = self.vertices.copy()
        x, y = vertices[:, :2].T
        vertices[:, 2] = np.clip(x, -20, 20) * 0.11 + np.clip(y, -12, 12) * 0.10
        # The parallel street occupies separate terrain faces.
        self.assertIs(self.fit(vertices, self.track, self.road), vertices)
        shared = self.fit(vertices, self.track, self.track)
        approach = (y == 0) & (abs(x) <= 72)
        profile = shared[approach, 2]
        grade = np.diff(profile) / np.diff(x[approach])
        self.assertLessEqual(np.max(abs(grade)), TRAM_GRADE_LIMIT + 1e-4)
        self.assertGreater(
            profile[-1] - profile[0], 0.75 * np.ptp(vertices[approach, 2])
        )
        edge = (abs(x) == 96) | (abs(y) == 96)
        np.testing.assert_array_equal(shared[edge], vertices[edge])

    def test_shared_crest_spreads_the_grade_reversal_across_track_panels(self):
        vertices = self.vertices.copy()
        x, y = vertices[:, :2].T
        vertices[:, 2] = 0.09 * (np.clip(y, -8, 8) - np.minimum(abs(x), 40))
        fitted = self.fit(vertices, self.track, self.track)
        section = (y == 0) & (abs(x) <= 56)
        profile = fitted[section, 2]
        grade = np.diff(profile) / np.diff(x[section])
        self.assertGreater(profile.max(), max(profile[0], profile[-1]))
        self.assertLess(np.max(abs(np.diff(grade))), TRAM_GRADE_LIMIT)
        self.assertGreater(grade.max(), 0)
        self.assertLess(grade.min(), 0)

    def test_no_regrading_for_a_distant_road_or_longitudinal_slope(self):
        far = shapely.LineString([(-72, 72), (72, 72)])
        self.assertIs(self.fit(self.vertices, self.track, far), self.vertices)
        grade = self.vertices.copy()
        grade[:, 2] = grade[:, 0] * 0.26
        self.assertIs(self.fit(grade, self.track, self.road), grade)
