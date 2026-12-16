import unittest

import numpy as np
import shapely
from outshine.architecture.building_sites import survey_buildings
from outshine.architecture.buildings.walk_shelters import draw_walk_shelters
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import route_area


class WalkShelters(unittest.TestCase):
    def setUp(self):
        self.outline = shapely.box(0, 0, 14, 6)
        self.walk = shapely.LineString([(-1, 1.25), (15, 1.25)])
        self.steps = shapely.LineString([(2, 4.5), (12, 4.5)])

    def survey(self, building=None, walk=None, steps=None, poi=False, extra=()):
        paths = [
            (self.walk, {"class": "path", "subclass": "footway"} | (walk or {})),
            (self.steps, {"class": "path", "subclass": "steps"} | (steps or {})),
        ]
        paths.extend(extra)
        features = [("transportation", line, tags) for line, tags in paths]
        features.append(
            ("building", self.outline, {"render_height": 4} | (building or {}))
        )
        if poi:
            features.append(("poi", self.outline.centroid, {"class": "shop"}))
        return survey_buildings(
            features, [], transport=paths, extent=shapely.box(-5, -5, 20, 20)
        )

    def test_stair_roof_has_clear_walks_and_seated_posts_on_sloping_ground(self):
        survey = self.survey()
        self.assertEqual(survey.footprints, ())
        (shelter,) = survey.walk_shelters
        routes = shapely.union_all(
            [route_area(line, 1.8) for line in (self.walk, self.steps)]
        )
        self.assertEqual(len(shelter.frames), 2)
        for post, _ in shelter.frames:
            self.assertTrue(post.disjoint(routes))
        meshes = MeshBuffers()
        meshes.add(
            "ground",
            [[-1, -1, -0.1], [15, -1, 1.5], [15, 7, 1.5], [-1, 7, -0.1]],
            [[0, 1, 2], [0, 2, 3]],
        )
        draw_walk_shelters(meshes, survey.walk_shelters)
        meshes.pack()
        self.assertGreater(meshes["roof"][0][:, 2].min(), 1.4 + 3)
        steel = meshes["painted iron"][0]
        for post, _ in shelter.frames:
            points = steel[shapely.dwithin(shapely.points(steel[:, :2]), post, 1e-6)]
            self.assertTrue(np.any(points[:, 2] <= 0.1 * points[:, 0]))
        self.assertFalse(
            np.any(shapely.contains_xy(routes, *steel[steel[:, 2] < 3, :2].T))
        )

    def test_lower_stair_is_protected_without_contributing_to_classification(self):
        passage = shapely.LineString([(3.5, 1), (3.5, 5)])
        lower = (passage, {"class": "path", "subclass": "steps", "layer": -1})
        (shelter,) = self.survey(extra=[lower]).walk_shelters
        for post, _ in shelter.frames:
            self.assertTrue(post.disjoint(route_area(passage, 1.8)))
        self.assertFalse(self.survey(extra=[lower], walk={"width": 0.5}).walk_shelters)

    def test_keep_enclosed_uses_and_unrelated_routes(self):
        for options in (
            {"building": {"building": "office"}},
            {"building": {"render_height": 12}},
            {"walk": {"access": "private"}},
            {"steps": {"layer": -1}},
            {"walk": {"brunnel": "bridge"}},
            {"walk": {"width": 0.5}},
            {"poi": True},
        ):
            with self.subTest(options=options):
                survey = self.survey(**options)
                self.assertFalse(survey.walk_shelters)
                self.assertEqual(survey.geometries, (self.outline,))

    def test_keep_open_space_instead_of_floating_frame_without_support(self):
        meshes = MeshBuffers()
        draw_walk_shelters(meshes, self.survey().walk_shelters)
        self.assertFalse(meshes)
