"""Grade the promenade and its verge together without moving unrelated terrain."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.promenade_grades import (
    _candidates,
    _obstacles,
    promenade_grades,
)
from outshine.sources.tiles import tile_geography
from outshine.terrain.lattice import lattice, terrain_height
from outshine.water.shore_grade import SHORE_REACH_M, STEEP_BANK_CONTACT_M
from outshine.world.road_terrain import RoadTerrain


def crest(xy):
    return 100 + np.maximum(0, 5 - abs(xy[:, 1]) / 5)


def profiles(
    height=crest,
    *,
    path=None,
    water=None,
    extra=(),
    reverse=False,
    west=-40,
    east=0,
    bounds=None,
):
    tags = {"class": "path", "subclass": "footway", "surface": "paved"}
    line = shapely.LineString([(2, -60), (2, 60)])
    features = (
        ("water", shapely.box(west, -70, east, 70), {"class": "lake"} | (water or {})),
        ("transportation", line.reverse() if reverse else line, tags | (path or {})),
        *extra,
    )
    return tuple(
        promenade_grades(
            features,
            bounds if bounds is not None else shapely.box(-80, -80, 80, 80),
            height,
            cell_diagonal=4.5,
        )
    )


def fitted(plans, xy):
    z = crest(xy)
    corrections = np.zeros(len(z))
    for plan in plans:
        plan.fit(xy, z, corrections)
    return z - corrections


class PromenadeGradeTest(unittest.TestCase):
    def test_clearance_only_buffers_roads_reached_by_the_walk_or_its_departures(self):
        bounds = shapely.box(-300, -300, 300, 300)
        street = shapely.MultiLineString([[(0, -10), (0, 10)], [(0, 10), (10, 10)]])
        branch = shapely.LineString([(70, -20), (70, 20)])
        remote = shapely.LineString([(150, 0), (200, 10)])
        house = shapely.box(-70, -5, -60, 5)
        obstacles = [(street, 8.), (house, None), (branch, 4.), (remote, 5.)]
        limit = SHORE_REACH_M + 4.
        walk = shapely.points([[-limit, 0], [-limit - 1e-7, 0], [-60, 0], [-299, 0]])
        departure = shapely.points([[54., 0], [53.99, 0]])
        with patch.object(shapely, "buffer", wraps=shapely.buffer) as buffer:
            blocked = _obstacles(obstacles, bounds)
            np.testing.assert_array_equal(blocked(walk), [0, 2, 3])
            np.testing.assert_array_equal(blocked(departure), [0])
            np.testing.assert_array_equal(blocked(walk), [0, 2, 3])
            self.assertEqual([call.args[0] for call in buffer.call_args_list], [street, branch])

    def test_obstacles_keep_their_stations_on_a_walk_partly_beside_water(self):
        line = shapely.LineString([(2, -120), (2, 120)])
        lake = shapely.box(-50, -40, 0, 60)
        buildings = shapely.MultiPolygon([shapely.box(8, 0, 12, 5), shapely.box(8, 85, 12, 90)])
        features = [
            ("water", lake, {"class": "lake"}),
            ("building", buildings, {}),
            ("transportation", line, {"class": "path", "subclass": "footway", "surface": "paved"}),
        ]
        runs = list(_candidates(features, shapely.box(-150, -150, 150, 150)))
        self.assertEqual(len(runs), 2)
        stations = np.arange(241)
        points = shapely.line_interpolate_point(line, stations)
        near = shapely.dwithin(lake, points, runs[0][1] + STEEP_BANK_CONTACT_M)
        clear = ~shapely.dwithin(buildings, points, SHORE_REACH_M)
        np.testing.assert_array_equal(np.concatenate([r[2] for r in runs]), stations[near & clear])

    def test_paired_ties_round_the_excess_on_the_walk_and_its_bank(self):
        plans = profiles()
        self.assertEqual(len(plans), 1)
        y = np.arange(-60.0, 61.0)
        points = np.c_[np.full_like(y, 2), y]
        z = fitted(plans, points)
        self.assertLess(z.max(), 102)
        self.assertGreater(z.max(), 100)
        self.assertLessEqual(np.abs(np.diff(z)).max(), MAXIMUM_GRADE)
        self.assertLess(abs(z[60] - z[59]), 0.01)
        np.testing.assert_array_equal(z[abs(y) >= 25], 100.0)
        for dx in (-2.0, -0.9, 0.9):
            np.testing.assert_allclose(fitted(plans, points + [dx, 0]), z)
        np.testing.assert_allclose(fitted(plans, points + [15, 0]), crest(points))
        np.testing.assert_allclose(fitted(profiles(reverse=True), points), z)
        pieces = np.concatenate(
            [fitted(plans, part) for part in np.array_split(points, 3)]
        )
        np.testing.assert_array_equal(pieces, z)

    def test_distant_samples_skip_geometry_and_preserve_other_corrections(self):
        (walk,) = profiles()
        xy = np.array([[300.0, 0.0], [2.0, 0.0], [-300.0, 0.0], [2.0, 1.0]])
        correction = np.array([1.0, 0.0, 2.0, 10.0])
        with patch.object(shapely, "points", wraps=shapely.points) as points:
            walk.fit(xy[::2], crest(xy[::2]), correction[::2])
            points.assert_not_called()
            walk.fit(xy, crest(xy), correction)
            np.testing.assert_array_equal(points.call_args.args[0], xy[1::2])
        self.assertGreater(correction[1], 3.0)
        np.testing.assert_array_equal(correction[[0, 2, 3]], [1.0, 2.0, 10.0])

    def test_adjacent_terrain_tiles_share_the_regional_walk_surface(self):
        parent = (14, 8192, 8192)
        features = (
            ("water", shapely.box(-40, -80, 0, 80), {"class": "pond"}),
            (
                "transportation",
                shapely.LineString([(2, -60), (2, 60)]),
                {"class": "path", "subclass": "footway", "surface": "paved"},
            ),
        )
        source = SimpleNamespace(
            metric_features=lambda *args, **kwargs: features,
            dem=SimpleNamespace(
                sample_with_zoom=lambda lat, lon, **kwargs: (
                    crest(project(lon.ravel(), lat.ravel())).reshape(lat.shape),
                    None,
                )
            ),
        )
        terrain = RoadTerrain(source, {parent: {}})
        project, _, _, _, _ = terrain._parent(parent)
        north = terrain._surface_grades((16, 32770, 32769))
        south = terrain._surface_grades((16, 32770, 32770))
        np.testing.assert_allclose(north.height[0], south.height[-1], atol=1e-9)
        lat, lon = tile_geography([[1, 1]], 2, parent)
        level = terrain.grade_promenades(parent, lon, lat, np.array([105.0]))
        self.assertLess(level[0], 102)
        np.testing.assert_allclose(north.height[0, 0], level[0])

    def test_oblique_pavement_does_not_pick_up_the_steeper_dry_verge(self):
        plans = profiles()
        # Rotate the terrain grid so a triangle can reach through the walk edge.
        rotation = np.array([[0.8, -0.6], [0.6, 0.8]])
        axis = np.arange(-42.0, 43.0, 3.0)
        vertices, _ = lattice(axis, axis, lambda xy: np.zeros(len(xy)))
        xy = vertices[:, :2] @ rotation
        z = crest(xy) + 0.3 * (xy[:, 0] - 2)
        correction = np.zeros_like(z)
        plans[0].fit(xy, z, correction)
        vertices[:, 2] = z - correction
        y = np.arange(-20.0, 20.0, 0.25)
        across = []
        for offset in (-0.8, 0.0, 0.8):
            points = np.c_[np.full_like(y, 2 + offset), y]
            levels = terrain_height(vertices, points @ rotation.T)
            self.assertLessEqual(abs(np.diff(levels)).max() / 0.25, MAXIMUM_GRADE)
            across.append(levels)
        self.assertLess(abs(across[0] - across[-1]).max() / 1.6, 0.025)

    def test_departure_keeps_the_tie_and_returns_to_the_existing_grade(self):
        axis = shapely.LineString([(2, 0), (42, 0), (62, 0)])
        tags = {"class": "path", "subclass": "footway"}
        points = np.c_[np.arange(2.0, 63.0), np.zeros(61)]
        for line in (axis, axis.reverse()):
            plans = profiles(extra=(("transportation", line, tags),))
            (walk,) = plans
            (departure,) = walk.branches
            z = fitted(plans, points)
            self.assertAlmostEqual(z[0], departure.start)
            self.assertAlmostEqual(z[-1], crest(points)[-1])
            self.assertLess(np.max(abs(np.diff(z[:40]))), MAXIMUM_GRADE)
            # A regional batch may include only the continuation of the exit.
            np.testing.assert_allclose(fitted(plans, points[24:]), z[24:])

    def test_bent_departure_has_no_jump_across_the_inside_corner(self):
        line = shapely.LineString([(2, 0), (32, 0), (32, 30)])
        plans = profiles(
            extra=(("transportation", line, {"class": "path", "subclass": "footway"}),)
        )
        (walk,) = plans
        (departure,) = walk.branches
        xy = np.array([[29.0, 3.001], [29.0, 2.999]])
        z = departure.levels(shapely.points(xy))
        self.assertLess(abs(z[1] - z[0]), 0.002 * MAXIMUM_GRADE)

    def test_no_cut_when_a_short_departure_lacks_a_free_return(self):
        side = shapely.LineString([(2, 0), (10, 0)])
        self.assertFalse(
            profiles(
                extra=(
                    ("transportation", side, {"class": "path", "subclass": "footway"}),
                )
            )
        )

    def test_other_routes_and_water_bodies_leave_the_crest_in_place(self):
        for changes in (
            {"brunnel": "bridge"},
            {"subclass": "steps"},
            {"surface": "gravel"},
            {"incline": "12%"},
            {"layer": 1},
        ):
            with self.subTest(path=changes):
                self.assertFalse(profiles(path=changes))
        self.assertFalse(profiles(water={"intermittent": 1}))
        self.assertFalse(profiles(water={"class": "river"}))
        self.assertFalse(profiles(west=-4))
        self.assertFalse(profiles(east=-8))
        self.assertFalse(profiles(east=3))

    def test_protect_cliffs_missing_samples_and_unpaired_grades(self):
        self.assertFalse(profiles(lambda xy: crest(xy) + 1.2 * xy[:, 0]))
        self.assertFalse(profiles(lambda xy: np.where(xy[:, 1] > 0, np.nan, crest(xy))))
        self.assertFalse(profiles(lambda xy: xy[:, 1] / 5))
        self.assertFalse(profiles(lambda xy: 100 - 0.07 * abs(xy[:, 1])))
        self.assertFalse(profiles(lambda xy: 100 + np.maximum(0, 20 - abs(xy[:, 1]))))
        self.assertFalse(profiles(bounds=shapely.box(-80, -80, 80, 8)))

    def test_other_fixed_contacts_exclude_the_cut(self):
        for feature in (
            ("building", shapely.box(8, -4, 18, 6), {}),
            (
                "transportation",
                shapely.LineString([(2, 0), (20, 0)]),
                {"class": "minor"},
            ),
        ):
            self.assertFalse(profiles(extra=(feature,)))
