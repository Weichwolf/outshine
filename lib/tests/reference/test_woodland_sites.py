import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.buildings.entrances import Frontage
from outshine.architecture.site_plan import AccessPlan, ArchitecturePlan
from outshine.geometry.point_grid import PointGrid
from outshine.terrain.cover_plan import plan_ground_cover
from outshine.terrain.ground_surface import route_strips
from outshine.vegetation import plant_sites
from outshine.vegetation.default_cover import ground_codes
from outshine.vegetation.open_cover import RegionalOpenCover
from outshine.vegetation.plant_sites import plant_windows, tile_sites
from outshine.vegetation.woodland_habitat import (
    WoodlandHabitat,
    WoodlandSample,
    woodland_establishment,
)
from outshine.vegetation.woodland_placement import (
    _nearby_pavement,
    _pavement_hits,
    _StemIndex,
    habitat,
    woodland_stem_filter,
    woodland_surface_reservations,
)
from outshine.vegetation.woodland_prior import (
    atlas_woodland,
    boreal_conifers,
    dated_woodland_openings,
    mapped_woodland_openings,
    standalone_woodland,
    unmapped_woodland,
    woodland_route_reservations,
)
from outshine.vegetation.woodland_sites import (
    DenseCanopy,
    canopy_sites,
    cohort_sites,
    mature_stand,
    spaced_sites,
    stem_spacing,
    woodland_sites,
)
from outshine.world.scene import SceneView
from shapely.affinity import translate


class WoodlandSitesTest(unittest.TestCase):
    def test_tree_roots_reuse_floor_and_keep_occupied_verges_clear(self):
        scene = SceneView.__new__(SceneView)
        scene.local = scene.open_cover = None
        scene.woodland_canopy_domain = shapely.box(0, 0, 4, 2)
        scene.plant_exclusion = shapely.box(3, 0, 5, 2)
        scene.stands = SimpleNamespace(verges=shapely.Polygon())
        self.assertIs(scene._tree_root_domain(), scene.woodland_floor)
        self.assertTrue(scene.woodland_floor.equals(shapely.box(0, 0, 3, 2)))

        scene.stands.verges = shapely.box(2, 0, 6, 2)
        expected = scene.woodland_floor.union(shapely.box(5, 0, 6, 2))
        self.assertTrue(scene._tree_root_domain().equals(expected))
        scene.woodland_floor = None
        scene.stands.verges = shapely.Polygon()
        self.assertTrue(scene._tree_root_domain().is_empty)

    def test_ground_reuses_water_only_when_all_banks_are_inland(self):
        x = np.arange(520) * 8.
        lakes = [SimpleNamespace(water_class="lake", footprint=area) for area in shapely.box(x, 0, x + 3, 4)]
        ocean = SimpleNamespace(water_class="ocean", footprint=shapely.box(-100, -10, -5, 10))
        for coast in ([], [ocean]):
            scene = SceneView.__new__(SceneView)
            scene.water_plan = lakes + coast
            scene.source = SimpleNamespace()
            scene.utc = datetime(2025, 6, 1, tzinfo=UTC)
            scene.canopy_seed = 42
            scene.weather_state = scene.woodland_understory_exclusion = None
            scene.natural_substrate = scene.habitat_elevation = None
            scene.specialized_landscape = object()
            with patch("outshine.world.scene.climate_normals", return_value=None):
                ground = scene.open_ground_habitat
            self.assertEqual(ground.water is ground.inland_water, not coast)
            self.assertEqual(shapely.contains_xy(ground.water, -10, 0), bool(coast))
            self.assertFalse(shapely.contains_xy(ground.inland_water, -10, 0))
            self.assertTrue(shapely.contains_xy(ground.inland_water, x + 1, 2).all())

    def test_finished_platform_excludes_trees_but_keeps_the_adjacent_verge(self):
        scene = SceneView.__new__(SceneView)
        platform = SimpleNamespace(footprint=shapely.box(-20, -2, 20, 2))
        scene.local = SimpleNamespace(
            architecture=ArchitecturePlan().with_access(
                AccessPlan(surface_platforms=(platform,))
            )
        )
        scene.woodland_exclusion = lambda xy, **_: np.zeros(len(xy), dtype=bool)
        scene.sparse_stands = ()
        scene.shoreline_strand = scene.surveyed_woodland = None
        sites = np.array([[0, 0], [10, 2], [10, 3], [21, 0]])
        for regional in (False, True):
            np.testing.assert_array_equal(
                scene.tree_exclusion(sites, regional=regional),
                [True, True, False, False],
            )

    def test_local_cover_follows_moved_and_omitted_buildings(self):
        source = SimpleNamespace(features=[("building", shapely.box(-4, -1, -2, 1), {})])
        prior = shapely.box(-10, -10, 10, 10)
        regional = habitat(source, stems=False, woodland_prior=prior)
        self.assertFalse(shapely.contains_xy(regional, -3, 0))
        for footprints in ((), (shapely.box(2, -1, 4, 1),)):
            scene = SceneView.__new__(SceneView)
            scene.source = source
            scene.woodland_prior = prior
            scene.woodland_openings = None
            scene.local = SimpleNamespace(
                architecture=SimpleNamespace(building_footprints=footprints)
            )
            scene.water_plan = ()
            scene.plant_exclusion = scene.sand_footprint = scene.salt_footprint = None
            domain = scene.woodland_canopy_domain
            self.assertTrue(shapely.contains_xy(domain, -3, 0))
            self.assertEqual(shapely.contains_xy(domain, 1.7, 0), not footprints)
            self.assertTrue(shapely.contains_xy(domain, 1, 0))
            masks = scene.default_cover_exclusion
            self.assertFalse(shapely.contains_xy(masks, -3, 0))
            self.assertEqual(shapely.contains_xy(masks, 3, 0), bool(footprints))

    def test_ground_entrance_reserves_the_fitted_walk_but_not_an_upper_entry(self):
        scene = SceneView.__new__(SceneView)
        walk = SimpleNamespace(footprint=shapely.box(-1, -4, 1, 0))
        front = Frontage(
            0,
            0,
            0,
            shapely.box(-1, 0, 1, 1),
            False,
            stairs=shapely.box(-1, 1, 1, 2),
            walk=walk,
            ramp=(SimpleNamespace(footprint=shapely.box(1, 0, 3, 1)),),
        )
        upper = Frontage(0, 0, 5, shapely.box(4, 0, 6, 2), False, upper=True)
        scene.local = SimpleNamespace(
            architecture=ArchitecturePlan(building_entrances={1: front, 2: upper})
        )
        scene.woodland_canopy_domain = shapely.box(-10, -10, 10, 10)
        scene.plant_exclusion = None
        scene.open_cover = None
        for area in (
            walk.footprint,
            front.approach,
            front.stairs,
            front.ramp[0].footprint,
        ):
            self.assertEqual(scene.woodland_floor.intersection(area).area, 0)
        self.assertTrue(scene.woodland_floor.covers(upper.approach))
        scene.woodland_exclusion = lambda xy, **_: np.zeros(len(xy), dtype=bool)
        scene.sparse_stands = ()
        scene.shoreline_strand = scene.surveyed_woodland = None
        sites = np.array([[0, -3], [1, -2], [0, 1.5], [2, 0.5], [5, 1], [7, 4]])
        for regional in (False, True):
            np.testing.assert_array_equal(
                scene.tree_exclusion(sites, regional=regional),
                [True, True, True, True, False, False],
            )

    def test_grazing_ring_keeps_the_neighbouring_plant_window(self):
        tip = shapely.Polygon([(np.nextafter(10.0, 0), 1), (110, 0), (110, 2)])
        footprint = shapely.MultiPolygon([tip, shapely.box(0, 0, 7, 2)])
        windows = list(
            plant_windows((2, -1), (10, 3), footprint, np.zeros(2), np.ones(2))
        )
        self.assertEqual(len(windows), 1)
        lo, hi = windows[0]
        window = shapely.box(*lo, *hi)
        self.assertTrue(window.covers(shapely.box(2, 0, 7, 2)))
        self.assertTrue(shapely.box(2, -1, 10, 3).covers(window))

    def test_diagonal_stem_queries_keep_contacts_and_bound_candidate_count(self):
        xy = np.mgrid[-100:101, -100:101].reshape(2, -1).T.astype(float)
        grid = PointGrid(xy)
        a = np.array([[-120, -120], [100, -300], [0, -100], [-4, 1], [20, 20]], float)
        b = np.array([[120, 120], [-80, 240], [0, 100], [90, 1], [20, 20]], float)
        pad = np.array([1., 3., 2., 0.5, 1.])
        lower, upper = np.minimum(a, b) - pad[:, None], np.maximum(a, b) + pad[:, None]
        rows, hits = grid.pairs(lower, upper, segments=(a, b, pad))
        self.assertLess(np.count_nonzero(rows == 0), len(xy) // 10)
        points = shapely.points(xy)
        for i, (start, end, radius) in enumerate(zip(a, b, pad, strict=True)):
            line = shapely.LineString([start, end])
            touched = shapely.dwithin(points, line, radius)
            found = hits[rows == i]
            self.assertEqual(len(found), len(np.unique(found)))
            self.assertTrue(np.isin(np.flatnonzero(touched), found).all())

    def test_long_diagonal_stays_inside_point_grid_budget(self):
        xy = np.mgrid[-400:401, -400:401].reshape(2, -1).T.astype(float)
        grid = PointGrid(xy)
        start = np.array([[-450., -450.]])
        end = -start
        pad = np.array([3.6])
        self.assertIsNone(grid.pairs(start - pad, end + pad))
        _, hits = grid.pairs(start - pad, end + pad, segments=(start, end, pad))
        expected = np.flatnonzero(abs(xy[:, 0] - xy[:, 1]) <= np.sqrt(2) * pad)
        self.assertTrue(np.isin(expected, hits).all())

    def test_indexed_stems_match_fitted_clearance_including_boundaries(self):
        woods = shapely.box(-50, -50, 50, 50)
        opening = shapely.box(20, 20, 30, 30)
        axis = shapely.LineString([(-40, 0), (40, 0)])
        features = [
            ("building", shapely.box(-20, -20, -10, -10), {}),
            ("water", shapely.box(-12, -12, 0, 5), {}),
            ("transportation", axis, {"class": "primary", "lanes": 4}),
            ("transportation", translate(axis, yoff=15), {"class": "path"}),
            ("transportation", translate(axis, yoff=-30), {"brunnel": "tunnel"}),
        ]
        domain = habitat(
            None, features=iter(features), woodland_prior=woods, woodland_openings=opening,
        )
        available = woodland_stem_filter(woods, iter(features), opening)
        grid = np.mgrid[-49:50:0.5, -49:50:0.5].reshape(2, -1).T
        points = np.vstack((grid, [[-20.6, -15], [20, 25], [5, -30]]))
        np.testing.assert_array_equal(available(points), shapely.contains_xy(domain, *points.T))
        np.testing.assert_array_equal(available(points[-3:]), [False, False, True])
        self.assertEqual(available(points[:0]).size, 0)

    def test_stem_setback_keeps_exact_grouped_junction_and_building_edges(self):
        woods = shapely.box(-100, -100, 100, 100)
        junction = shapely.MultiLineString([
            [(-20, 2), (0, 0), (4, -10)], [(-9, 6), (2, -1), (14, 3)],
        ])
        house = shapely.box(20, -5, 30, 5)
        for width in (1., 1.6, 8.):
            features = [
                ("transportation", junction, {"class": "path", "width": width}),
                ("building", house, {}),
            ]
            offsets = [
                *woodland_surface_reservations(features, stems=True),
                *woodland_route_reservations(woods, features),
            ]
            edge = shapely.get_coordinates(shapely.union_all(offsets).boundary)
            xy = np.vstack((edge, edge + 1e-7, edge - 1e-7, [[25., 0.], [0., 0.]]))
            expected = ~np.logical_or.reduce([shapely.intersects_xy(g, *xy.T) for g in offsets])
            np.testing.assert_array_equal(woodland_stem_filter(woods, features)(xy), expected)

    def test_disconnected_lines_keep_their_parent_setbacks_and_flat_ends(self):
        woods = shapely.box(-100, -100, 100, 100)
        paths = shapely.MultiLineString([
            [(-30, -10), (0, -10)], [(0, -10), (30, -15)], [(30, 30), (40, 30)],
        ])
        roads = shapely.MultiLineString([
            [(-30, 0), (0, 0)], [(-10, -8), (-10, 8)], [(20, 0), (40, 0)],
        ])
        features = [
            ("transportation", shapely.box(-40, -30, 0, -20), {"class": "path"}),
            ("transportation", paths, {"class": "path", "width": 1}),
            ("transportation", roads, {"class": "primary", "width": 12}),
        ]
        offsets = [
            *woodland_surface_reservations(features, stems=True),
            *woodland_route_reservations(woods, features),
        ]
        xy = np.mgrid[-43:44:.5, -32:34:.5].reshape(2, -1).T
        expected = ~np.logical_or.reduce([shapely.intersects_xy(g, *xy.T) for g in offsets])
        np.testing.assert_array_equal(woodland_stem_filter(woods, features)(xy), expected)

    def test_straight_walk_rejects_stems_in_the_root_margin_without_a_strip(self):
        woods = shapely.box(-100, -100, 100, 100)
        walk = shapely.LineString([(0, 0), (30, 40)])
        features = [("transportation", walk, {"class": "path", "width": 1.8})]
        available = woodland_stem_filter(woods, features)
        normal = np.array([-0.8, 0.6])
        centre = np.array([15., 20.])
        with patch("outshine.vegetation.woodland_placement.route_strips", wraps=route_strips) as strips:
            # Outside the round 1.4 m setback but inside the 1.5 m root margin.
            xy = centre + np.array([[-1.45], [1.45]]) * normal
            np.testing.assert_array_equal(available(xy), [False, False])
            strips.assert_not_called()
            edge = centre + np.array([[1.499], [1.501]]) * normal
            cap = 1.45 * normal - 0.5 * np.array([0.6, 0.8])
            np.testing.assert_array_equal(available(np.vstack((edge, cap))), [False, True, True])
            strips.assert_called_once()

    def test_straight_road_resolves_both_sides_of_margin_before_buffering(self):
        woods = shapely.box(-100, -100, 100, 100)
        road = shapely.LineString([(-40, 0), (40, 0), (50, 25)])
        features = [("transportation", road, {"class": "primary", "width": 12})]
        xy = np.array([[0., 6.55], [0., 6.65], [0., -6.55], [0., -6.65]])
        with patch("outshine.vegetation.woodland_placement.route_strips", wraps=route_strips) as strips:
            keep = woodland_stem_filter(woods, features)(xy)
            strips.assert_not_called()
        np.testing.assert_array_equal(keep, [False, True, False, True])

    def test_short_final_bend_keeps_stem_beyond_flat_cap(self):
        woods = shapely.box(-50, -50, 50, 50)
        road = shapely.LineString([(-12.1, 4), (9, 1.5), (13, 9.6)])
        features = [("transportation", road, {"class": "path", "width": 20.3})]
        # The stem projects onto the long segment. Its nominal lateral
        # margin extends beyond the end of the short, wide approach.
        xy = np.array([[9.3, 12.2], [9.3, 12.]])
        pavement = route_strips(road, 20.3).buffer(.6, quad_segs=2)
        expected = ~shapely.intersects_xy(pavement, *xy.T)
        np.testing.assert_array_equal(expected, [True, False])
        np.testing.assert_array_equal(woodland_stem_filter(woods, features)(xy), expected)

    def test_closed_walk_with_overlapping_returns_keeps_offset_geometry(self):
        woods = shapely.box(-100, -100, 100, 100)
        walk = shapely.LineString([
            (-23.156, 0), (-0.754, 0.049), (10.274, 0), (9.216, -0.035),
            (10.893, 0), (8.069, 0.043), (0.939, 0), (6.672, -0.044), (-23.156, 0),
        ])
        features = [("transportation", walk, {"class": "path", "width": 1.8})]
        xy = np.array([[8.468, -1.479], [7.491, -1.472], [7.541, -1.470], [7.159, -1.463]])
        offsets = [
            *woodland_surface_reservations(features, stems=True),
            *woodland_route_reservations(woods, features),
        ]
        expected = ~np.logical_or.reduce([shapely.intersects_xy(g, *xy.T) for g in offsets])
        np.testing.assert_array_equal(woodland_stem_filter(woods, features)(xy), expected)

    def test_later_water_excludes_a_roadside_stem_before_constructing_its_strip(self):
        woods = shapely.box(-100, -100, 100, 100)
        road = shapely.LineString([(0, 0), (20, 0)])
        features = [
            ("transportation", road, {"class": "primary", "width": 12}),
            *[("water", shapely.box(50, 50, 51, 51), {})] * 511,
        ]
        xy = np.array([[1., 6.5], [10., 10.]])
        with patch("outshine.vegetation.woodland_placement.route_strips", wraps=route_strips) as strips:
            np.testing.assert_array_equal(woodland_stem_filter(woods, features)(xy), [False, True])
            strips.assert_called_once()
            strips.reset_mock()
            features.append(("water", shapely.box(0, 6, 2, 7), {}))
            np.testing.assert_array_equal(woodland_stem_filter(woods, features)(xy), [False, True])
            strips.assert_not_called()

    def test_stem_query_keeps_a_chain_of_joins_and_skips_a_remote_strip(self):
        woods = shapely.box(-100, -100, 100, 100)
        axes = shapely.MultiLineString([
            [(0, 0), (20, 0)], [(20, 0), (40, 0)], [(40, 0), (60, 0)],
            [(0, 50), (20, 50)],
        ])
        features = [("transportation", axes, {"class": "primary", "width": 12})]
        xy = np.array([[5., 6.5], [5., 6.61], [-1., 6.]])
        with patch("outshine.vegetation.woodland_placement.route_strips", wraps=route_strips) as strips:
            keep = woodland_stem_filter(woods, features)(xy)
        np.testing.assert_array_equal(keep, [False, True, True])
        strips.assert_called_once()
        self.assertEqual(list(strips.call_args.args[0][0].geoms), list(axes.geoms)[:3])

    def test_offset_candidates_keep_boundary_and_snapped_shapes(self):
        sites = _StemIndex(np.array([[1.6, .5], [5., .5], [10.9, .5]]))
        keep = np.array([True, False, True])
        shapes = shapely.box([0, 4, 9, 20], 0, [1, 5, 10, 21], 1)
        shapes[2] = shapely.set_precision(shapes[2], 1.)
        self.assertEqual(list(sites.nearby(shapes, .6, keep)), list(shapes[[0, 2]]))
        with patch.object(sites, "pairs", return_value=None):
            self.assertIs(sites.nearby(shapes, .6, keep), shapes)

    def test_stem_grid_matches_exact_water_and_paved_offsets(self):
        woods = shapely.box(-100, -100, 100, 100)
        features = [
            ("water", shapely.Polygon([(0, 0), (3, 3), (3, 0), (0, 3)]), {}),
            ("transportation", shapely.box(-5, -4, -2, 2), {"class": "primary", "width": 8}),
            ("water", shapely.box(40, 40, 41, 41), {}),
        ]
        xy = np.mgrid[-10:10:.1, -10:10:.1].reshape(2, -1).T
        offsets = [
            *woodland_surface_reservations(features, stems=True),
            *woodland_route_reservations(woods, features),
        ]
        expected = ~np.logical_or.reduce([shapely.intersects_xy(g, *xy.T) for g in offsets])
        np.testing.assert_array_equal(woodland_stem_filter(woods, features)(xy), expected)

    def test_batched_stem_offsets_match_individual_water_and_route_edges(self):
        woods = shapely.box(-1000, -100, 1000, 100)
        features = [
            ("water", shapely.box(i, 50, i + .5, 51), {}) for i in range(511)
        ] + [
            ("transportation", shapely.LineString([(0, 3), (20, 0)]), {"class": "primary", "width": 12}),
            ("transportation", shapely.box(-10, -10, 0, 0), {"class": "path"}),
            ("transportation", shapely.LineString([(0, 20), (20, 20)]), {"class": "path", "brunnel": "tunnel"}),
            ("water", shapely.Polygon([(50, 0), (60, 5), (60, 0), (50, 5)]), {}),
        ]
        offsets = [
            *woodland_surface_reservations(features, stems=True),
            *woodland_route_reservations(woods, features),
        ]
        edge = shapely.get_coordinates(offsets[-6:])
        xy = np.vstack((edge, edge + 1e-7, edge - 1e-7, [[0., 20.], [510., 50.], [8., 1.]]))
        expected = np.ones(len(xy), dtype=bool)
        _, occupied = shapely.STRtree(shapely.points(xy)).query(offsets, predicate="intersects")
        expected[occupied] = False
        np.testing.assert_array_equal(woodland_stem_filter(woods, features)(xy), expected)

    def test_pavement_follows_junctions_without_linking_distant_diagonals(self):
        parts = shapely.linestrings([
            [(0, 0), (100, 100)],
            [(100, 100), (120, 100)],
            [(120, 100), (135, 100)],
            [(0, 30), (70, 100)],
            [(50, 40), (50, 60)],
        ])
        pavement = _nearby_pavement(
            parts, np.array([0, 0, 0, 0, 1]), np.array([8., 5.]), np.array([0]),
        )
        expected = route_strips(shapely.multilinestrings(parts[:3]), 8.)
        self.assertEqual(len(pavement), 1)
        self.assertTrue(pavement[0].equals(expected))

    def test_root_margin_retains_only_relevant_courtyards_across_street_networks(self):
        from outshine.vegetation.woodland_prior import ROOT_MARGIN_M

        streets = []
        for x in (0, 100):
            holes = [shapely.box(x + i, 2, x + i + 4, 6).exterior for i in range(2, 62, 6)]
            streets.append(shapely.Polygon(shapely.box(x, 0, x + 64, 8).exterior, holes))
        pavement = [shapely.MultiPolygon(streets), shapely.box(67, 0, 69, 4)]
        xy = np.array([
            (4, 4), (2, 4), (2.6, 4), (2.600001, 4), (68, 2),
            (99.4, 2), (116, 4), (116, 4), (159.5, 5), (165, 8),
        ])
        offsets = shapely.buffer(shapely.get_parts(pavement), ROOT_MARGIN_M, quad_segs=2)
        expected = shapely.STRtree(shapely.points(xy)).query(offsets, predicate="intersects")[1]
        np.testing.assert_array_equal(np.sort(_pavement_hits(pavement, xy)), np.sort(expected))

    def test_stem_setback_resolves_single_chord_at_shallow_turn(self):
        # Just below the transition from one chord to two, a radial
        # distance of .998 times the setback can already clear the join.
        angle = 1.49 * np.pi / 32
        path = shapely.LineString([(-20, 0), (0, 0), (20 * np.cos(angle), 20 * np.sin(angle))])
        features = [("transportation", path, {"class": "path", "width": 1, "brunnel": "bridge"})]
        clear = woodland_stem_filter(shapely.box(-50, -50, 50, 50), features)
        normal = np.array([np.sin(angle / 2), -np.cos(angle / 2)])
        xy = normal * 1.4 * np.array([.996, .9971, .998, 1.001])[:, None]
        expected = ~shapely.intersects_xy(path.buffer(1.4, quad_segs=16), *xy.T)
        np.testing.assert_array_equal(expected, [False, False, True, True])
        np.testing.assert_array_equal(clear(xy), expected)
        with patch("outshine.vegetation.woodland_placement.shapely.buffer") as offset:
            np.testing.assert_array_equal(clear(xy[[0, 3]]), [False, True])
            offset.assert_not_called()

    def test_dense_stems_keep_round_chords_and_flat_pavement_ends(self):
        woods = shapely.box(-100, -100, 100, 100)
        hairpin = shapely.LineString([(-40, 0), (0, 0), (-38, 1), (-12, 5)])
        path = shapely.LineString([(15, -2), (28, 8)])
        house = shapely.box(15, 12, 23, 18)
        features = [
            ("transportation", hairpin, {"class": "primary", "width": 20}),
            ("transportation", path, {"class": "path", "width": 1}),
            ("building", house, {}),
        ]
        offsets = [
            *woodland_surface_reservations(features, stems=True),
            *woodland_route_reservations(woods, features),
        ]
        edge = shapely.get_coordinates(offsets)
        grid = np.mgrid[-45:35:.25, -15:25:.25].reshape(2, -1).T
        xy = np.vstack((grid, edge, edge + 1e-8, edge - 1e-8))
        expected = ~np.logical_or.reduce([shapely.intersects_xy(g, *xy.T) for g in offsets])
        clear = woodland_stem_filter(woods, features)
        np.testing.assert_array_equal(clear(xy), expected)
        with patch("outshine.vegetation.woodland_placement.bounded_pairs", return_value=None) as dense:
            np.testing.assert_array_equal(clear(xy[:1000]), expected[:1000])
            dense.assert_called_once()

    def test_regional_stem_grid_matches_offsets_at_extrema_and_repeated_sites(self):
        woods = shapely.box(-150, -150, 150, 150)
        house = shapely.box(-100, -100, -95, -90)
        junction = shapely.MultiLineString([
            [(-90, 0), (75, 3), (80, 10)], [(40, -70), (35, 50)],
        ])
        features = [
            ("building", house, {}),
            ("transportation", junction, {"class": "primary", "width": 12}),
            ("water", shapely.box(90, 90, 100, 100), {}),
        ]
        offsets = [
            *woodland_surface_reservations(features, stems=True),
            *woodland_route_reservations(woods, features),
        ]
        edge = shapely.get_coordinates(offsets)
        grid = np.mgrid[-101:102, -101:102].reshape(2, -1).T
        xy = np.vstack((grid, edge, edge, edge - 1e-8, edge + 1e-8))
        expected = ~np.logical_or.reduce([shapely.intersects_xy(g, *xy.T) for g in offsets])
        with patch("shapely.points", wraps=shapely.points) as points:
            np.testing.assert_array_equal(woodland_stem_filter(woods, features)(xy), expected)
        self.assertTrue(all(len(call.args[0]) < len(xy) for call in points.call_args_list))

    def test_dense_overlapping_openings_fall_back_to_exact_queries(self):
        woods = shapely.box(-150, -150, 150, 150)
        rings = shapely.GeometryCollection([shapely.box(-90, -90, 90, 90).boundary] * 20)
        xy = np.mgrid[-100:101, -100:101].reshape(2, -1).T
        expected = ~shapely.intersects_xy(rings.geoms[0], *xy.T)
        np.testing.assert_array_equal(woodland_stem_filter(woods, (), rings)(xy), expected)

    def test_quantized_path_uses_snapped_setback(self):
        woods = shapely.box(-50, -50, 50, 50)
        path = shapely.set_precision(shapely.LineString([(-5, 0), (5, 0)]), 1.)
        features = [("transportation", path, {"class": "path", "width": 1})]
        xy = np.array([(0, 1.1), (0, .9), (5.9, 1), (6.1, 0)])
        reserved = shapely.buffer(path, 1.4, quad_segs=16)
        expected = ~shapely.intersects_xy(reserved, *xy.T)
        np.testing.assert_array_equal(woodland_stem_filter(woods, features)(xy), expected)

    def test_grouped_buildings_reserve_overlaps_but_keep_real_courtyards(self):
        woods = shapely.box(-25, -20, 25, 20)
        courtyard = shapely.box(-20, -8, -4, 8).difference(shapely.box(-16, -4, -8, 4))
        block = shapely.MultiPolygon([courtyard, shapely.box(0, -8, 10, 8), shapely.box(4, -8, 14, 8)])
        features = [("building", block, {})]
        sites = np.array([[-12., 0.], [-16.3, 0.], [-8.3, 0.], [7., 0.], [15., 0.]])
        expected = [True, False, False, False, True]
        clear = woodland_stem_filter(woods, features)
        np.testing.assert_array_equal(clear(sites), expected)
        ground = habitat(None, features=features, woodland_prior=woods)
        np.testing.assert_array_equal(shapely.contains_xy(ground, *sites.T), expected)

    def test_gap_bound_preserves_rank_decisions_across_batches_and_dateline(self):
        habitat = WoodlandHabitat(None, None, 71)
        source = SimpleNamespace(lon=179.99, lat=12., metres=np.array([108000., 111132.]))
        rng = np.random.default_rng(184)
        xy = rng.uniform(-2500., 2500., (32769, 2))
        rank = rng.random(len(xy))

        def sample(lat, lon):
            return WoodlandSample(np.where(lat > 12., .62, .72), np.where(lon > 180., 1., 0.))

        with patch.object(WoodlandHabitat, "sample", side_effect=sample) as probes:
            density = habitat.establishment(source, xy)
            rank[::3] = density[::3]
            rank[1::3] = np.nextafter(density[1::3], 0.)
            probes.reset_mock()
            actual = habitat.established(source, xy, rank)
            np.testing.assert_array_equal(actual, rank < density)
            self.assertLess(len(probes.call_args.args[0]), len(xy))
            probes.reset_mock()
            self.assertFalse(habitat.established(source, xy[:0], rank[:0]).any())
            probes.assert_not_called()

    def test_mature_stand_keeps_anchors_and_seeds_when_the_margin_thins(self):
        source = SimpleNamespace(lat=0., lon=0., metres=np.array([111319., 111132.]))
        xy = np.column_stack((np.arange(5) * 20., np.zeros(5)))
        marks = np.zeros((5, 3)) + [.2, .25, 1.]
        marks[:, 1] += np.array([0.1, 0.25, 0.75, 0.25, 0.75]) / 256
        score = np.array([0.55, 0.62, 0.62, 0.70, 0.70])
        stand = shapely.box(-7, -7, 90, 7)
        with patch("outshine.vegetation.woodland_sites.canopy_sites", return_value=(xy, marks)):
            rooted, properties = mature_stand(
                source, stand, 100, 123, (), establishment=lambda sites, rank: rank < woodland_establishment(score),
            )
        np.testing.assert_array_equal(rooted, xy[[1, 3, 4]])
        np.testing.assert_array_equal(properties, marks[[1, 3, 4]])

    def test_mapped_opening_is_valid_without_an_atlas(self):
        view = SimpleNamespace(
            open_cover=None,
            woodland_openings=shapely.box(-5, -5, 5, 5),
            eye=np.array([0., 0., 1.7]),
        )
        self.assertEqual(list(SceneView.opening_shrubs(view, 1)), [])

    def test_surveyed_openings_keep_only_the_satellite_supported_area(self):
        atlas = SimpleNamespace(
            woodland_openings=lambda extent, utc: (),
            surveyed_woodland_openings=lambda extent: (shapely.box(-0.001, -0.001, 0.001, 0.001),),
        )
        source = SimpleNamespace(lon=0, lat=0, metres=np.array([102000, 111000]))
        with patch(
            "outshine.vegetation.woodland_prior.atlas_cover_regions",
            return_value=shapely.box(0, -80, 160, 80),
        ):
            openings = dated_woodland_openings(atlas, source, 180, datetime(2018, 5, 27, tzinfo=UTC))
        self.assertTrue(openings.equals(shapely.box(0, -80, 102, 80)))

    def test_canopy_seeds_keep_a_one_sided_bench_and_reject_an_exposed_face(self):
        positions = np.array([[0., 0.], [8., 0.], [16., 0.]])
        marks = np.full((3, 3), 0.5)

        def surveyed_height(xy):
            east, north = xy.T
            return np.where(east < 4, 2.6 * north, 3 * np.maximum(east - 8, 0))

        source = SimpleNamespace(
            lon=0., lat=0., metres=np.full(2, 120_000.),
            terrain_detail=SimpleNamespace(spacing=(1., 1.)),
            covered_height=surveyed_height,
            raster_coverage=lambda xy: (xy[:, 0] < 14).astype(float),
        )
        with patch(
            "outshine.vegetation.woodland_sites.tile_sites", return_value=[(positions, marks)],
        ):
            xy, _ = cohort_sites(
                source, shapely.box(-4, -5, 24, 5), np.zeros(2), 24, 2083, canopy=True,
            )
        np.testing.assert_array_equal(xy, positions[1:])

    def test_canopy_filters_keep_marks_aligned_across_tile_batches(self):
        positions = np.column_stack((np.arange(6.), np.zeros(6)))
        marks = np.arange(18.).reshape(6, 3) / 18
        original = marks.copy()
        tiles = [(positions[:3], marks[:3]), (positions[3:], marks[3:])]
        with patch("outshine.vegetation.woodland_sites.tile_sites", return_value=tiles):
            xy, selected = cohort_sites(
                SimpleNamespace(), shapely.box(0, -1, 5, 1), np.zeros(2), 6, 52,
                canopy=True, stem_filter=lambda sites: sites[:, 0] != 3,
            )
        np.testing.assert_array_equal(xy, positions[[1, 2, 4]])
        np.testing.assert_array_equal(selected[:, :2], original[[1, 2, 4], :2])
        np.testing.assert_array_equal(marks, original)

    def test_mapped_woodland_preserves_coherent_openings_across_scene_origins(self):
        metres = np.full(2, 120_000.0)

        def land_cells(lat, lon):
            north, east = np.broadcast_arrays(lat * metres[1], lon * metres[0])
            opening = (abs(east) < 33) & (abs(north) < 28)
            isolated = (abs(east - 55) < 2) & (abs(north - 45) < 2)
            code = np.where(opening | isolated, np.where(north < 0, 20, 30), 10)
            return np.where((east > 45) & (north < 0), 0, code), np.zeros_like(code)

        atlas = SimpleNamespace(
            land_cells=land_cells,
            evidence_windows=lambda bounds, field: ((-0.02, -0.02, 0.02, 0.02),),
        )
        woods = shapely.box(-65, -65, 65, 65)
        inventoried = shapely.box(-29, -5, -16, 5)
        typed = shapely.box(8, -5, 18, 5)
        features = (
            ("landcover", woods, {"class": "wood"}),
            ("landcover", typed, {"class": "wood", "leaf_type": "broadleaved"}),
        )
        source = SimpleNamespace(lon=0, lat=0, metres=metres, features=features)
        openings = mapped_woodland_openings(
            atlas, source, 70, features, protected=(inventoried,),
        )
        probes = np.array([[0, 0], [12, 0], [-22, 0], [55, -20], [55, 45]])
        np.testing.assert_array_equal(
            shapely.covers(openings, shapely.points(probes)), [True, False, False, False, False],
        )
        ground = plan_ground_cover(
            features, woods, {}, (), shapely.Polygon(), woodland_openings=openings,
        )
        self.assertEqual(ground.materials["forest floor"].intersection(openings).area, 0)
        domain = habitat(source, woodland_openings=openings)
        self.assertEqual(domain.symmetric_difference(ground.materials["forest floor"]).area, 0)
        cover = RegionalOpenCover(
            atlas, source, datetime(2026, 6, 1, tzinfo=UTC), woodland_openings=openings,
        )
        np.testing.assert_array_equal(cover.land_cells(probes, include_wood=True)[0], [30, 10, 10, 10, 10])
        np.testing.assert_array_equal(
            ground_codes(source, cover, probes, woods, woodland_openings=openings),
            [30, 255, 255, 255, 255],
        )

        offset = 17.5
        shifted = SimpleNamespace(lon=offset / metres[0], lat=0, metres=metres)
        shifted_features = tuple((layer, translate(geometry, xoff=-offset), tags)
                                 for layer, geometry, tags in features)
        second = mapped_woodland_openings(
            atlas, shifted, 70, shifted_features, protected=(translate(inventoried, xoff=-offset),),
        )
        self.assertLess(openings.symmetric_difference(translate(second, xoff=offset)).area, 1e-8)

    def test_local_stems_keep_wide_roads_and_recruitment_edges(self):
        prior = shapely.box(-500, -500, 500, 500)
        features = [
            ("transportation", shapely.LineString([(-100, 43), (100, 43)]), {"class": "primary", "width": 28}),
            ("building", shapely.MultiPolygon([shapely.box(29, -5, 48, 20), shapely.box(100, 100, 110, 110)]), {}),
            ("water", shapely.box(-70, -45, 10, -31), {}),
        ]
        source = SimpleNamespace(features=features)
        window = shapely.box(-31, -31, 31, 31)
        full = habitat(source, woodland_prior=prior)
        local = habitat(source, woodland_prior=prior, stem_radius=20)
        self.assertTrue(local.intersection(window).equals(full.intersection(window)))
        self.assertGreater(local.area, full.area)
        self.assertFalse(shapely.contains_xy(local, 0, 30))

    def test_remote_wood_fully_occupied_still_suppresses_mature_stems(self):
        prior = shapely.box(100, 100, 110, 110)
        source = SimpleNamespace(features=[("building", prior, {})])
        self.assertTrue(habitat(source, woodland_prior=prior, stem_radius=20).is_empty)

    def test_square_halo_skips_cells_and_preserves_order_across_the_dateline(self):
        source = SimpleNamespace(lon=179.999, lat=0., metres=np.array([111319.49, 111132.]))
        tiles = [(14, x, y) for x in (16383, 0) for y in (8191, 8192)]
        centre = np.array([37., -23.])
        limit = 252.9
        radius = np.sqrt(2) * 250 + 2.9

        def draw(**options):
            with patch.object(plant_sites, "_tile_batches", wraps=plant_sites._tile_batches) as batches:
                rows = tile_sites(
                    source, centre, radius, 17, tiles=tiles, density=.012, cell_size=16, **options,
                )
                values = np.concatenate([np.column_stack(pair) for pair in rows])
            cells = sum(
                np.prod(np.ceil(upper / 16) - np.floor(lower / 16))
                for (_, lower, upper, _), _ in batches.call_args_list
            )
            return values, cells

        full, full_cells = draw()
        cropped, cells = draw(half_extent=limit)
        expected = full[(abs(full[:, :2] - centre) < limit).all(axis=1)]
        self.assertGreater(len(expected), 2000)
        self.assertLess(cells, .6 * full_cells)
        np.testing.assert_array_equal(cropped, expected)

    def test_dense_plant_window_reuses_interior_without_reviving_clipped_sites(self):
        metres = np.array([111319.49, 111132.])
        source = SimpleNamespace(lon=0., lat=0., metres=metres)
        region = shapely.box(0, -240, 240, 0).difference(shapely.box(50, -90, 100, -20))
        area = shapely.segmentize(region, 3.)
        xy = np.random.default_rng(462).uniform((0., -240.), (240., 0.), (70000, 2))
        xy[:4] = [[80., -20.], [240., -170.], [50., -90.], [80., -91.]]
        marks = np.arange(3 * len(xy)).reshape(-1, 3)
        centre = np.array([120., -120.])
        tile = (14, 8192, 8192)
        grid = plant_sites.PolygonGrid(area)
        lat, lon = plant_sites.tile_geography([[0, 1], [1, 0]], 1, tile)
        scale = np.array([111319.49 * np.cos(np.deg2rad(lat.mean())), 111132.0])
        sw = np.array([lon[0], lat[0]])
        positions = (xy / metres - sw) * scale
        with (
            patch.object(plant_sites, "PolygonGrid", return_value=grid),
            patch.object(plant_sites, "_tile_batches", return_value=[(positions, marks)]),
        ):
            [(points, selected)] = tile_sites(
                source, centre, 120., 11, tiles=[tile], density=2., cell_size=3, footprint=area,
            )
        self.assertIsNotNone(grid.table)
        actual = (sw + positions / scale) * metres
        keep = shapely.contains_xy(area, *actual.T) & (np.linalg.norm(actual - centre, axis=1) < 120.)
        np.testing.assert_array_equal(points, actual[keep])
        np.testing.assert_array_equal(selected, marks[keep])

    def test_dense_site_query_keeps_mapped_woodland_within_the_tile_budget(self):
        source = SimpleNamespace(
            lon=0.01095,
            lat=-0.01095,
            metres=np.array([111319.49, 111132.0]),
            receipts=({"kind": "vector", "tile": (14, 8192, 8192)},),
        )
        woodland = shapely.box(-31, -29, 45, 41)
        fragmented = shapely.union_all((
            woodland.difference(shapely.box(-8, -7, 10, 6)),
            shapely.box(-51, -35, -38, 23),
        ))
        options = {"density": 0.20, "cell_size": 16}
        reference = list(tile_sites(source, np.zeros(2), 85, 1729, **options))
        candidates = np.concatenate([np.column_stack(pair) for pair in reference])
        overlapping = shapely.MultiPolygon((woodland, shapely.box(-41, -12, 0, 22)))
        for wood in (woodland, fragmented, overlapping):
            with self.subTest(geometry=wood.geom_type):
                selected = tile_sites(source, np.zeros(2), 3400, 1729, footprint=wood, **options)
                inside = np.logical_or.reduce([
                    shapely.contains_xy(part, *candidates[:, :2].T)
                    for part in shapely.get_parts(wood)
                ])
                expected = candidates[inside]
                actual = np.concatenate([np.column_stack(pair) for pair in selected])
                self.assertGreater(len(actual), 500)
                np.testing.assert_array_equal(
                    actual[np.argsort(actual[:, 0])], expected[np.argsort(expected[:, 0])]
                )

    def test_supplemental_canopy_excludes_edge_only_contacts(self):
        stand = shapely.box(0, 0, 18, 12)
        woodland = shapely.union_all((stand, shapely.box(24, 0, 40, 12)))
        surveyed = DenseCanopy(shapely.box(0, 0, 24, 12), 0.024, 2.9)
        empty = np.empty((0, 2)), np.empty((0, 3))
        with patch("outshine.vegetation.woodland_sites.cohort_sites", return_value=empty) as query:
            canopy_sites(None, woodland, np.zeros(2), 40, 2226, dense_canopy=surveyed)
        supplemental = query.call_args.args[1]
        self.assertEqual(supplemental.geom_type, "Polygon")
        self.assertTrue(supplemental.equals(stand))

    def test_atlas_woodland_preserves_gaps_across_overlapping_windows(self):
        metres = np.full(2, 120_000.0)

        def land_cells(lat, lon):
            east, north = lon * metres[0], lat * metres[1]
            stand = (abs(east) < 50) & (abs(north) < 50)
            isolated = (abs(east - 75) < 2) & (abs(north - 5) < 2)
            gap = (abs(east - 15) < 2) & (abs(north - 15) < 2)
            return np.where((stand | isolated) & ~gap, 10, 0), None

        tiles = ((-0.02, -0.02, 0, 0.02), (0, -0.02, 0.02, 0.02))

        def evidence_windows(bounds, field):
            self.assertEqual(field, "worldcover")
            return (
                tile
                for tile in tiles
                if shapely.box(*bounds).intersects(shapely.box(*tile))
            )

        atlas = SimpleNamespace(
            land_cells=land_cells, evidence_windows=evidence_windows
        )
        source = SimpleNamespace(lon=0, lat=0, metres=metres)
        shifted = SimpleNamespace(lon=17.5 / metres[0], lat=0, metres=metres)
        common = shapely.box(-20, -35, 50, 35)
        for query in (atlas_woodland, standalone_woodland):
            with self.subTest(query=query.__name__):
                first = query(atlas, source, 80)
                self.assertTrue(first.contains(shapely.Point(-15, 5)))
                self.assertFalse(first.covers(shapely.Point(15, 15)))
                self.assertFalse(first.covers(shapely.Point(75, 5)))
                second = translate(query(atlas, shifted, 42), xoff=17.5)
                self.assertLess(
                    first.symmetric_difference(second).intersection(common).area, 1e-8
                )
        fringe = shapely.Point(-45, 5)
        self.assertTrue(atlas_woodland(atlas, source, 80).covers(fringe))
        self.assertFalse(standalone_woodland(atlas, source, 80).covers(fringe))

    def test_atlas_woodland_respects_mapped_cover_water_and_full_road_width(self):
        grass, rock, settlement, water, building = [
            shapely.box(east - 2, 8, east + 2, 12) for east in range(-20, 21, 10)
        ]
        features = [
            ("landcover", shapely.box(-35, -35, -29, -29), {"class": "wood"}),
            ("landcover", grass, {"class": "grass"}),
            ("landcover", rock, {"class": "rock"}),
            ("landuse", settlement, {"class": "residential"}),
            ("building", building, {}),
            (
                "transportation",
                shapely.LineString([(-30, 0), (30, 0)]),
                {"class": "trunk"},
            ),
        ]
        cover = shapely.box(-30, -30, 30, 30)
        for has_mapped_wood in (True, False):
            with self.subTest(has_mapped_wood=has_mapped_wood):
                vectors = features if has_mapped_wood else features[1:]
                prior = unmapped_woodland(
                    cover, vectors, (water,), standalone=None if has_mapped_wood else cover,
                )
                source = SimpleNamespace(features=vectors)
                stems = habitat(source, woodland_prior=prior)
                self.assertTrue(stems.contains(shapely.Point(0, -7)))
                self.assertFalse(stems.covers(shapely.Point(0, -3.9)))
                for reserved in (grass, rock, settlement, water, building):
                    self.assertEqual(stems.intersection(reserved).area, 0)

    def test_tree_cells_without_nearby_mapped_woodland_do_not_create_a_stand(self):
        candidates = shapely.box(-30, -30, 30, 30)
        isolated = ("landcover", shapely.box(95, 0, 105, 10), {"class": "wood"})
        self.assertTrue(unmapped_woodland(candidates, (isolated,)).is_empty)

    def test_mapped_woodland_keeps_the_full_road_and_path_clear_of_stems(self):
        features = (
            ("landcover", shapely.box(-15, -20, 15, 20), {"class": "wood"}),
            ("transportation", shapely.LineString([(-15, -10), (15, -10)]),
             {"class": "primary", "width": "8 m"}),
            ("transportation", shapely.LineString([(-15, 0), (15, 0)]),
             {"class": "path", "subclass": "footway", "width": "3 m"}),
            ("transportation", shapely.LineString([(-15, 10), (15, 10)]),
             {"class": "primary", "brunnel": "tunnel"}),
        )
        source = SimpleNamespace(features=features)
        stems = habitat(source)
        floor = habitat(source, stems=False)
        for edge, beyond in ((-5.6, -5.3), (1.9, 2.4)):
            with self.subTest(edge=edge):
                self.assertFalse(stems.covers(shapely.Point(0, edge)))
                self.assertTrue(floor.covers(shapely.Point(0, edge)))
                self.assertTrue(stems.covers(shapely.Point(0, beyond)))
        self.assertTrue(stems.covers(shapely.Point(0, 10)))

    def test_boreal_canopy_stands_require_native_conifers_and_keep_mapped_gaps(self):
        source = SimpleNamespace(lon=0, lat=0, metres=np.full(2, 120_000.0))

        def land_cells(lat, lon):
            north, east = np.broadcast_arrays(lat * 120_000, lon * 120_000)
            cover = np.where((abs(east) < 70) & (abs(north) < 50), 10, 30)
            return cover, np.where(east < 20, 11, 12)

        def native_mask(lat, lon, taxon):
            return np.broadcast_to(taxon.endswith("380126"), np.broadcast(lat, lon).shape)

        atlas = SimpleNamespace(
            manifest={"ecoregions": {"11": ["Taiga", 6], "12": ["Temperate forest", 5]}},
            land_cells=land_cells,
            evidence_windows=lambda bounds, field: ((-0.02, -0.02, 0.02, 0.02),),
            native_mask=native_mask,
        )
        woodland = atlas_woodland(atlas, source, 70)
        boreal = atlas_woodland(atlas, source, 70, boreal=True)
        clearing = shapely.box(-14, 4, -6, 11)
        water = shapely.box(-45, -12, -35, 12)
        features = (
            ("landcover", clearing, {"class": "grass"}),
            ("water", water, {}),
        )
        inferred = unmapped_woodland(woodland, features, boreal=boreal)
        self.assertTrue(inferred.covers(shapely.Point(-25, 5)))
        self.assertFalse(inferred.covers(shapely.Point(40, 5)))
        self.assertEqual(inferred.intersection(clearing.union(water)).area, 0)
        pine, spruce = boreal_conifers(
            atlas, source, boreal, np.array([[-25, 5], [40, 5]]), np.array([0.9, 0.1]),
        )
        np.testing.assert_array_equal(pine, [True, False])
        self.assertFalse(spruce.any())
        atlas.native_mask = lambda lat, lon, taxon: np.zeros(np.broadcast(lat, lon).shape, bool)
        self.assertTrue(atlas_woodland(atlas, source, 70, boreal=True).is_empty)

    def test_inventory_fills_a_vector_gap_and_keeps_route_and_surface_reservations(
        self,
    ):
        confirmed = shapely.box(-30, -30, 30, 30)
        unconfirmed = shapely.box(30, -30, 80, 30)
        grass, water, building, wet_contact = [
            shapely.box(x - 2, 8, x + 2, 12) for x in (-18, -6, 6, 18)
        ]
        route = shapely.LineString([(-30, 0), (30, 0)])
        features = [
            ("landcover", grass, {"class": "grass"}),
            ("water", water, {}),
            ("building", building, {}),
            ("transportation", route, {"class": "trunk"}),
        ]
        prior = unmapped_woodland(
            unconfirmed, features, (wet_contact,), observed=confirmed
        )
        for reserved in (grass, water, building, wet_contact, unconfirmed):
            self.assertEqual(prior.intersection(reserved).area, 0)
        self.assertTrue(prior.contains(shapely.Point(0, -7)))
        stems = habitat(SimpleNamespace(features=features), woodland_prior=prior)
        self.assertFalse(stems.covers(shapely.Point(0, -3.9)))

    def test_atlas_tree_cells_join_across_the_dateline(self):
        def land_cells(lat, lon):
            self.assertTrue((abs(lon) <= 180).all())
            return np.full(np.broadcast(lat, lon).shape, 10), None

        def evidence_windows(bounds, _):
            extent = shapely.box(*bounds)
            for west in (179.98, -180):
                tile = (west, 0, west + 0.02, 0.02)
                if extent.intersection(shapely.box(*tile)).area > 0:
                    yield tile

        atlas = SimpleNamespace(
            land_cells=land_cells, evidence_windows=evidence_windows
        )
        source = SimpleNamespace(lon=179.9999, lat=0.01, metres=np.full(2, 120_000.0))
        woodland = atlas_woodland(atlas, source, 35)
        self.assertTrue(woodland.covers(shapely.box(-30, -30, 30, 30)))

    def test_spacing_is_independent_of_candidate_order(self):
        xy = np.array([[0, 0], [0, 1], [6, 1], [6, 2], [9, 8]], dtype=float)
        ranks = np.array([0.2, 0.8, 0.3, 0.3, 0.1])
        keep = spaced_sites(xy, ranks, 2.9)
        np.testing.assert_array_equal(keep, [True, False, True, False, True])
        np.testing.assert_array_equal(
            spaced_sites(xy[::-1], ranks[::-1], 2.9)[::-1], keep
        )

    def test_mixed_spacing_honours_larger_exclusion_in_either_rank_order(self):
        xy = np.array([[0, 0], [1.7, 0], [3.7, 0]], dtype=float)
        spacing = np.array([2.3, 1.4, 1.4])
        np.testing.assert_array_equal(
            spaced_sites(xy, np.array([0.8, 0.3, 0.5]), spacing), [False, True, True]
        )
        np.testing.assert_array_equal(
            spaced_sites(xy, np.array([0.2, 0.3, 0.5]), spacing), [True, False, True]
        )

    def test_mapped_polylepis_interior_supports_a_closer_spacing(self):
        source = SimpleNamespace(
            lon=-79.22, lat=-2.78, metres=np.array([111190.0, 111132.0])
        )
        mapped = shapely.box(0, 0, 20, 20)
        xy = np.array([[0.3, 10], [10, 10], [18, 10]])
        spacing = stem_spacing(source, xy, mapped, 2083, lambda sites: sites[:, 0] < 15)
        self.assertGreater(spacing[0], 2.1)
        self.assertLess(spacing[1], 1.65)
        self.assertEqual(spacing[2], 2.9)

    def test_local_polylepis_edge_keeps_stems_already_selected_by_the_region(self):
        source = SimpleNamespace(
            lon=-79.22, lat=-2.78, metres=np.array([111190.0, 111132.0])
        )
        local = shapely.box(-10, -0.2, 10, 10)
        mature = (np.array([[-0.7, 0.0], [0.7, 0.0]]), np.ones((2, 3)))
        with patch("outshine.vegetation.woodland_sites.tile_sites", return_value=[]):
            xy, _, canopy = woodland_sites(
                source,
                local,
                np.zeros(2),
                9,
                2083,
                mature=mature,
                polylepis=lambda positions: np.ones(len(positions), dtype=bool),
            )
        np.testing.assert_array_equal(xy, mature[0])
        np.testing.assert_array_equal(canopy, [True, True])

    def test_crop_keeps_neighbour_competition_and_the_walking_reservation(self):
        xy = np.array([[0, 0], [4, 0], [9, 0], [11, 0], [18, 0], [8, 8]], dtype=float)
        marks = np.zeros((len(xy), 3))
        domain = shapely.box(-30, -30, 30, 30).difference(shapely.box(3, -1, 5, 1))
        source = SimpleNamespace(lon=0, lat=0, metres=np.ones(2))

        def collect(_, centre, radius, seed, **settings):
            inside = np.linalg.norm(xy - centre, axis=1) < radius
            yield xy[inside], marks[inside]

        def field(_, positions, seed, *, scale):
            return (
                (30 - positions[:, 0]) / 30
                if seed == 0xA91B
                else np.full(len(positions), 0.5)
            )

        with (
            patch("outshine.vegetation.woodland_sites.tile_sites", side_effect=collect),
            patch(
                "outshine.vegetation.woodland_sites.patch_density", side_effect=field
            ),
        ):
            full, _, canopy = woodland_sites(source, domain, np.zeros(2), 20, 0)
            inner, _, inner_canopy = woodland_sites(source, domain, np.zeros(2), 10, 0)

        np.testing.assert_array_equal(full, [[0, 0], [11, 0], [18, 0], [8, 8]])
        np.testing.assert_array_equal(inner, [[0, 0], [8, 8]])
        np.testing.assert_array_equal(canopy[[0, 3]], inner_canopy)
