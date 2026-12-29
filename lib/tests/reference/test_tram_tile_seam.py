import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.sources.tiles import tile_geography
from outshine.terrain.lattice import lattice, terrain_height
from outshine.world.road_terrain import (
    CELLS_PER_TILE,
    RoadTerrain,
    TerrainTile,
    _geography,
    _shifted_lattice,
)


class TramTileSeamTest(unittest.TestCase):
    def test_fits_a_shared_rail_bed_across_a_terrain_tile_boundary(self):
        self.check_rail_grade_at_tile_boundary("tram")

    def test_fits_embedded_light_rail_across_a_pedestrian_plaza_tile_boundary(self):
        self.check_rail_grade_at_tile_boundary("light_rail")

    def check_rail_grade_at_tile_boundary(self, mode):
        parent = (14, 8192, 8191)
        left = (16, 4 * parent[1] + 1, 4 * parent[2] + 2)
        right = (16, left[1] + 1, left[2])
        tags = {"class": "transit", "subclass": mode}
        course = [(1988, 2060), (2108, 2060)]
        feature = {
            "id": 1,
            "properties": tags,
            "geometry": {"type": "LineString", "coordinates": course},
        }
        layer = {"extent": 4096, "features": [feature]}
        lat, lon = tile_geography(course, 4096, parent)

        def features(receipt, names, data, *, project):
            axis = shapely.LineString(project(lon, lat))
            yield "transportation", axis, tags
            if mode == "light_rail":
                yield (
                    "transportation",
                    axis.buffer(20),
                    {"class": "path", "subclass": "pedestrian"},
                )

        terrain = RoadTerrain(
            SimpleNamespace(metric_features=features),
            {parent: {"transportation": layer}},
        )
        project = terrain._parent(parent)[0]

        def grade(key):
            longitude, latitude = _geography(key)
            xy = project(longitude, latitude)
            height = np.broadcast_to(xy[:, 1, None] * 0.12, (len(xy), len(xy)))
            return TerrainTile(longitude, latitude, height)

        terrain._surface_grades = grade
        west, east = grade(left), grade(right)
        heights_east = terrain._tram_seam_heights(right, east.height)
        heights_west = terrain._tram_seam_heights(left, west.height)
        np.testing.assert_array_equal(heights_west[:, -1], heights_east[:, 0])
        self.assertTrue(np.any(heights_east[:, 0] != east.height[:, 0]))
        np.testing.assert_array_equal(heights_west[:, 0], west.height[:, 0])

        longitude = np.r_[west.longitude[:-1], east.longitude]
        xy = project(longitude, np.full_like(longitude, west.latitude[0]))
        north = project(west.longitude, west.latitude)[:, 1]
        heights = np.hstack((heights_west[:, :-1], heights_east))
        terrain_vertices, _ = lattice(xy[:, 0], north, heights)
        centre = project(*tile_geography([(2048, 2060)], 4096, parent)[::-1])[0]
        rail_points = centre + [[0, -0.7535], [0, 0.7535]]
        self.assertLessEqual(
            abs(np.diff(terrain_height(terrain_vertices, rail_points)))[0], 0.07501
        )

    def test_road_and_tram_remove_a_ridge_at_the_middle_of_a_shared_edge(self):
        for vertical in (False, True):
            with self.subTest(vertical=vertical):
                self.check_midpoint_profile(vertical)

    def test_corner_fit_reads_only_inner_edges_and_preserves_later_full_grades(self):
        keys = tuple((16, x, y) for y in (40, 41) for x in (20, 21))
        size = CELLS_PER_TILE + 1
        patch = np.arange((size // 2 + 1) ** 2).reshape((size // 2 + 1,) * 2)
        terrain = RoadTerrain(None, {})
        for key in keys:
            terrain.raw_grades[key] = TerrainTile(
                *_geography(key), np.zeros((size, size)), key == keys[0]
            )
        terrain._edge_profile = lambda a, b, axis: patch + a[1] + b[2] + axis
        inner = terrain._seam_grades(keys)
        self.assertEqual(len(terrain.edge_profiles), 4)
        for a, b, _ in terrain.edge_profiles:
            self.assertIn(a, keys)
            self.assertIn(b, keys)
        self.assertFalse(terrain.grades)
        full = tuple(terrain._grade_tile(key) for key in keys)
        self.assertEqual(len(terrain.edge_profiles), 12)
        for a, b in zip(inner, full, strict=True):
            self.assertTrue((a.height != b.height).any())

        def project(x, y):
            return np.column_stack((x, y))

        np.testing.assert_array_equal(
            _shifted_lattice(inner, project)[0], _shifted_lattice(full, project)[0]
        )

    def test_outer_edge_can_be_the_only_street_adjustment(self):
        terrain, _, (zoom, x, y), _ = self.midpoint_terrain(False)
        keys = tuple((zoom, x + i, y + j) for j in (0, 1) for i in (0, 1))
        self.assertFalse(any(terrain._initial_grade(k).street_adjusted for k in keys))
        self.assertTrue(terrain._seam_grades(keys)[0].street_adjusted)

    def test_parallel_tracks_request_grades_only_if_the_bed_reaches_a_seam_cell(self):
        # The last focused cell ends 48 vector units from this seam. One
        # more unit is within the bed half-width, two are outside it.
        for vertical in (False, True):
            for offset in (49, 50):
                with self.subTest(vertical=vertical, offset=offset):
                    terrain, first, second, _ = self.midpoint_terrain(vertical, offset)
                    terrain._edge_profile(first, second, int(not vertical))
                    expected = {first, second} if offset == 49 else set()
                    self.assertEqual(set(terrain.raw_grades), expected)

    def midpoint_terrain(self, vertical, offset=None):
        parent = (14, 8192, 8191)
        first = (16, 4 * parent[1] + 1, 4 * parent[2] + 2)
        if vertical:
            second = (16, first[1], first[2] - 1)
            centre = (1536, 2048)
        else:
            second = (16, first[1] + 1, first[2])
            centre = (2048, 2560)
        layer = {"extent": 4096, "features": []}
        for i, tags in enumerate(
            ({"class": "transit", "subclass": "tram"}, {"class": "service"})
        ):
            axis = (
                [(d, 10 * i) for d in (-400, 400)]
                if offset is None else [(offset + 10 * i, d) for d in (-200, 200)]
            )
            points = [
                (centre[0] + y, centre[1] + x)
                if vertical
                else (centre[0] + x, centre[1] + y)
                for x, y in axis
            ]
            layer["features"].append(
                {
                    "id": i + 1,
                    "properties": tags,
                    "geometry": {"type": "LineString", "coordinates": points},
                }
            )

        def features(receipt, names, data, *, project):
            for feature in layer["features"]:
                lat, lon = tile_geography(
                    feature["geometry"]["coordinates"], 4096, parent
                )
                yield (
                    "transportation",
                    shapely.LineString(project(lon, lat)),
                    feature["properties"],
                )

        terrain = RoadTerrain(
            SimpleNamespace(metric_features=features),
            {parent: {"transportation": layer}},
        )
        project = terrain._parent(parent)[0]
        mid = project(*tile_geography([centre], 4096, parent)[::-1])[0]

        def grade(key):
            longitude, latitude = _geography(key)
            station = project(longitude, latitude) - mid
            ridge = np.maximum(0, 12 - 0.4 * abs(station[:, int(vertical)]))
            height = np.broadcast_to(
                ridge[:, None] if vertical else ridge, (len(ridge), len(ridge))
            )
            return TerrainTile(longitude, latitude, height, key == first)

        terrain._surface_grades = grade
        return terrain, first, second, project

    def check_midpoint_profile(self, vertical):
        terrain, first, second, project = self.midpoint_terrain(vertical)
        after, before = (terrain._grade_tile(key) for key in (second, first))
        a, b = (item.height if vertical else item.height.T for item in (before, after))
        np.testing.assert_array_equal(a[-1], b[0])
        profile = np.r_[a[:-1, 64], b[:, 64]]
        xy = project(before.longitude, before.latitude)
        step = xy[1, int(vertical)] - xy[0, int(vertical)]
        self.assertLess(np.max(abs(np.diff(profile))) / step, 0.061)
