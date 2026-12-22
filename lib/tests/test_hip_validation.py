"""Counterexamples for the metric roof certificate, independent of solver choice."""

import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.modelling import prepare_hip
from outshine.architecture.buildings.modelling.hip_plan import (
    SkeletonLimits,
    input_data,
)
from outshine.architecture.buildings.modelling.hip_validation import (
    face_boundaries,
    validate,
)


class HipValidation(unittest.TestCase):
    def setUp(self):
        _, self.local, rings, self.boundaries = input_data(shapely.box(0, 0, 4, 4), SkeletonLimits())
        self.nodes = np.vstack([rings[0], self.local.centroid.coords[0]])
        self.distances = np.array([0., 0., 0., 0., 2.])
        self.faces = tuple((i, (i + 1) % 4, 4) for i in range(4))
        self.owners = face_boundaries(self.nodes, self.faces, self.boundaries)

    def test_contour_contacts_preserve_concave_and_courtyard_facets(self):
        court = shapely.box(0, 0, 10, 8) - shapely.box(2, 2, 7, 6)
        elbow = shapely.box(0, 0, 10, 8) - shapely.box(5, 3, 11, 9)
        for polygon, count, rise in ((court, 8, 1.5), (elbow, 6, 2.5)):
            roof = prepare_hip(polygon, "contour")
            self.assertEqual(len(roof.facets), count)
            self.assertAlmostEqual(roof.distances_m.max(), rise)
            cover = shapely.union_all([facet.polygon for facet in roof.facets])
            self.assertLess(cover.symmetric_difference(roof.footprint).area, 1e-7)

    def test_a_source_edge_cannot_replace_another(self):
        with self.assertRaisesRegex(ValueError, "every source edge"):
            face_boundaries(self.nodes, (*self.faces[:3], self.faces[0]), self.boundaries)

    def test_rejects_incorrect_height_without_repair(self):
        self.distances[4] += 0.01
        with self.assertRaisesRegex(ValueError, "height planes"):
            validate(self.local, self.nodes, self.distances, self.faces, self.owners)
        self.assertEqual(self.distances[4], 2.01)

    def test_valid_planes_cannot_fill_a_courtyard(self):
        facets = validate(self.local, self.nodes, self.distances, self.faces, self.owners)
        self.assertEqual(len(facets), 4)
        hole = self.local.centroid.buffer(0.1)
        with self.assertRaisesRegex(ValueError, "courtyard"):
            validate(self.local - hole, self.nodes, self.distances, self.faces, self.owners)
