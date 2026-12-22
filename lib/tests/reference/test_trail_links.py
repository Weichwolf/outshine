import unittest

import numpy as np
import shapely
from outshine.architecture.transport.trail_links import trail_links
from outshine.terrain.ground_surface import at_grade_routes
from outshine.terrain.open_trails import OPEN_SOIL_FOOTPATH, trail_shoulders


class TrailLinkTest(unittest.TestCase):
    def setUp(self):
        self.extent = shapely.box(-20, -20, 20, 20)
        self.vertices = np.array([
            [-20., -20., 0.], [20., -20., 0.], [20., 20., 0.], [-20., 20., 0.],
        ])
        self.faces = np.array([[0, 1, 2], [0, 2, 3]])
        foot = {"class": "path", "subclass": "footway"}
        self.anchor = shapely.LineString([(-9, -8), (-9, 8)]), foot
        self.spur = shapely.LineString([(-9, 0), (0, 0)]), foot
        self.trail = shapely.LineString([(3, -8), (3, 8)]), dict(foot, surface="unpaved")
        self.features = [self.anchor, self.spur, self.trail]
        self.roads = at_grade_routes(self.features, self.extent)

    def link(self, features=None, reserved=()):
        links = trail_links(
            self.features if features is None else features, self.extent,
            self.roads, reserved, self.vertices, self.faces,
        )
        dirt = self.roads["unpaved path"]
        return dirt if links is None else dirt.union(links)

    def test_full_width_contact_in_both_directions_without_paving_the_trail(self):
        self.vertices[:, 2] = 0.05 * self.vertices[:, 0]
        result = self.link()
        self.assertTrue(result.covers(shapely.box(0, -0.8, 3, 0.8)))
        self.assertEqual(result.intersection(self.roads["sidewalk"]).area, 0)
        self.assertTrue(result.covers(self.roads["unpaved path"]))
        reverse = [(line.reverse(), tags) for line, tags in reversed(self.features)]
        self.assertTrue(result.equals(self.link(reverse)))

    def test_respect_access_and_reject_an_isolated_or_ambiguous_branch(self):
        dirt = self.roads["unpaved path"]
        for i in range(3):
            for tag in ({"access": "private"}, {"foot": "no"}, {"foot": "customers"}, {"layer": 1},
                        {"brunnel": "bridge"}, {"noexit": "yes"}):
                features = self.features.copy()
                axis, tags = features[i]
                features[i] = axis, tags | tag
                self.assertIs(self.link(features), dirt)
        self.assertIs(self.link(self.features[1:]), dirt)
        other = shapely.LineString([(2, -8), (2, 8)]), self.trail[1]
        self.assertIs(self.link([*self.features, other]), dirt)

    def test_no_link_across_obstacles_or_when_a_fitted_end_is_missing(self):
        dirt = self.roads["unpaved path"]
        obstacle = shapely.box(1, 0.65, 2, 1)
        self.assertIs(self.link(reserved=[obstacle]), dirt)
        self.roads["road"] = obstacle
        self.assertIs(self.link(), dirt)
        self.roads["road"] = shapely.Polygon()
        self.roads["sidewalk"] = self.roads["sidewalk"].difference(shapely.box(-1, 0, 1, 1))
        self.assertIs(self.link(), dirt)

    def test_reject_excessive_crossfall_and_missing_terrain(self):
        dirt = self.roads["unpaved path"]
        self.vertices[:, 2] = 0.09 * self.vertices[:, 1]
        self.assertIs(self.link(), dirt)
        self.vertices[:, 2] = 0
        self.faces = self.faces[:1]
        self.assertIs(self.link(), dirt)

    def test_a_nearby_trail_beside_the_branch_is_not_a_target(self):
        side = shapely.LineString([(-6, 2), (6, 2)]), self.trail[1]
        self.features[-1] = side
        self.roads = at_grade_routes(self.features, self.extent)
        self.assertIs(self.link(), self.roads["unpaved path"])

    def test_reject_a_side_road_even_when_its_surface_was_removed(self):
        service = shapely.LineString([(1, -4), (1, 5)]), {"class": "service", "access": "no"}
        self.assertIs(self.link([*self.features, service]), self.roads["unpaved path"])

    def test_oblique_contact_and_multipart_sources(self):
        anchor, tags = self.anchor
        paths = shapely.MultiLineString([self.spur[0].reverse(), anchor])
        trail = shapely.LineString([(-3, -8), (9, 8)])
        self.features = [(paths, tags), (trail, self.trail[1])]
        self.roads = at_grade_routes(self.features, self.extent)
        self.assertTrue(self.link().covers(shapely.box(0, -0.8, 3, 0.8)))

    def test_link_blends_along_both_sides_and_keeps_the_paved_joint(self):
        trail = self.link()
        addition = trail.difference(self.roads["unpaved path"])
        cover = {name: shapely.Polygon() for name in ("grass", "meadow", "forest floor")}
        shoulders = trail_shoulders(
            trail, self.features, self.roads["sidewalk"], cover, links=addition,
        )
        field = shoulders[OPEN_SOIL_FOOTPATH]
        points = np.array([[0.2, -0.81], [0.2, 0.81], [0., 0.], [1., 0.]])
        weights = field.weights(points, np.zeros(len(points)))
        np.testing.assert_allclose(weights, [1., 1., 0., 0.], atol=1e-6)
