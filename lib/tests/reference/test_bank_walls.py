"""Construction at solved still-water and channel edges."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.bank_walls import bank_wall_faces
from outshine.geometry.geodesy import metres_at
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.segment_crossings import segment_index
from outshine.materials.ground_detail import SURFACE_DETAIL, ground_detail
from outshine.materials.palette import SURFACES
from outshine.terrain.stone_cover import (
    DAMP_STONE_SURFACES,
    retaining_wall_wash,
    wall_runoff_drop,
)
from outshine.water.shore_grade import (
    CONTACT_TOLERANCE_M,
    SHORE_REACH_M,
    ShoreGrade,
    _revetment_segments,
    bank_paving,
    bank_walks,
    paved_revetments,
    shore_grade,
)
from outshine.water.shore_mesh import retaining_faces
from outshine.water.water_surface import WaterBody
from outshine.world.scene import SceneView


class BankWallTests(TestCase):
    def setUp(self):
        self.source = SimpleNamespace(lon=0., lat=0., metres=metres_at(0.), datum=0.)
        self.water = shapely.box(-40, -40, 0, 40)

    def test_binned_midpoints_match_all_contacts_at_tolerance_and_bends(self):
        contacts = (
            shapely.LineString([(-4, 0), (0, 0), (0, 0), (2, 2)]),
            shapely.LineString([(-2, 0), (0, 0)]),
        )
        shore = ShoreGrade((), contacts, None)
        limit = CONTACT_TOLERANCE_M
        xy = np.tile([
            [-1., limit], [-1., np.nextafter(limit, np.inf)], [-1., np.nextafter(limit, 0.)],
            [0., 0.], [1., 1.], [1., -1.], [-100., 0.], [100., 0.],
        ], (150, 1))
        rows, segments = shore._contact_pairs(xy)
        index, _ = shore.coast_segments
        expected = index.query(shapely.points(xy), predicate="dwithin", distance=limit)
        np.testing.assert_array_equal(
            np.sort(rows * len(index) + segments), np.sort(expected[0] * len(index) + expected[1])
        )

    def test_dense_and_long_bank_bounds_fall_back_without_losing_shared_contacts(self):
        xy = np.zeros((1024, 2))
        for count, length in ((12, 1.), (3, 1000.)):
            shore = ShoreGrade((), (shapely.LineString([(0, 0), (length, length)]),) * count, None)
            self.assertIsNone(shore._contact_pairs(xy))
            rows, segments = shore._bank_segments(xy)
            np.testing.assert_array_equal(np.sort(rows * count + segments), np.arange(count * len(xy)))

    def test_bank_edges_keep_shared_rims_across_segments_in_patch_order(self):
        contacts = (
            shapely.LineString([(0, 0), (2, 0), (2.0000001, 0), (4, 0)]),
            shapely.LineString([(1, 0), (3, 0)]),
        )
        shore = ShoreGrade((), contacts, None)
        edges = np.array([
            [[0.1, 0, 1], [0.9, 0, 2]],
            [[1.5, 0, 3], [2.5, 0, 4]],  # spans three segments
            [[1.2, 1e-6, 5], [1.8, 1e-6, 6]],
            [[1.2, 1.01e-6, 7], [1.8, 1.01e-6, 8]],
            [[1.2, -1, 9], [1.8, 1, 10]],  # midpoint alone is insufficient
        ])
        copies = 210
        banks = np.tile(edges, (copies, 1, 1))
        owners, patches, tops = shore.bank_edges(banks, 5 * np.arange(1, copies + 1))
        np.testing.assert_array_equal(owners, np.tile([0, 0, 0, 1, 1], copies))
        np.testing.assert_array_equal(patches, np.repeat(np.arange(copies), 5))
        np.testing.assert_array_equal(tops, np.tile(edges[[0, 1, 2, 1, 2]], (copies, 1, 1)))

    def test_window_contours_keep_complete_nearby_banks_and_skip_distant_water(self):
        # Both ends of the long bank lie outside the seam window.
        window = shapely.box(-4, -5, SHORE_REACH_M, 5)
        ponds = [shapely.box(x, -2, x + 4, 2) for x in range(60, 300, 10)]
        wet = shapely.union_all([self.water, *ponds])
        bodies = [WaterBody(part, 0., water_class="lake") for part in (self.water, *ponds)]
        shore = shore_grade(bodies, shapely.box(-50, -50, 320, 50), shapely.Polygon())
        all_banks = shapely.union_all(shore.contacts)
        dry = window.difference(wet, grid_size=1e-6)
        with patch("shapely.union_all", wraps=shapely.union_all) as merge:
            contours = shore.breaks(wet, window)
            self.assertEqual(len(merge.call_args.args[0]), 1)
        self.assertEqual(len(contours), 4)
        for contour, distance in zip(contours, (.8, 2.5, 6., SHORE_REACH_M), strict=True):
            full = all_banks.buffer(distance, quad_segs=3).boundary.intersection(dry, grid_size=1e-6)
            self.assertFalse(full.is_empty)
            self.assertTrue(contour.equals(full))
        with patch("shapely.buffer", side_effect=AssertionError):
            self.assertEqual(shore.breaks(wet, shapely.box(-2, 60, 2, 64)), [])

    def test_segmented_bank_offsets_match_full_buffer_across_window(self):
        y = np.arange(-100., 101.)
        xy = np.column_stack((2 * np.sin(y / 8), y))
        bank = shapely.multilinestrings(np.stack((xy[:-1], xy[1:]), axis=1))
        wet = shapely.Polygon([(-50, -100), *xy, (-50, 100)])
        window = shapely.box(-8, -20, 20, 20)
        dry = window.difference(wet, grid_size=1e-6)
        contours = ShoreGrade((), (bank,), None).breaks(wet, window)
        for contour, width in zip(contours, (.8, 2.5, 6., SHORE_REACH_M), strict=True):
            reference = bank.buffer(width, quad_segs=3).boundary.intersection(dry, grid_size=1e-6)
            self.assertFalse(contour.is_empty)
            self.assertLessEqual(shapely.hausdorff_distance(contour, reference), 2e-6)

    def test_guard_search_keeps_whole_walks_at_either_crest(self):
        edge = np.array([[[0., 0., 2.], [0., 10., 2.]]])
        level = np.zeros((1, 2))
        crests = [(edge, level), (edge + [0., 100., 0.], level)]
        long_walk = shapely.box(2, 0, 100, 5)
        plaza = shapely.box(SHORE_REACH_M, 100, 40, 110) - shapely.box(25, 102, 30, 108)
        remote = shapely.box(1, 50, 5, 55)
        routes = {
            "sidewalk": shapely.MultiPolygon([long_walk, remote]),
            "paving": plaza,
            "road": shapely.box(0, 0, 1, 10),
        }
        self.assertTrue(bank_walks(routes, crests).equals(long_walk.union(plaza)))
        self.assertTrue(bank_walks(routes, crests[:1]).equals(long_walk))
        self.assertTrue(bank_walks(routes, []).is_empty)

    def test_retaining_panels_preserve_separate_stages_and_clipped_ends(self):
        tops = np.array([
            [[2., 0., 1.2], [0., 0., 0.]],
            [[0., 0., 3.], [0., 0., 3.]],
            [[0., 0., 6.], [0., 1., 6.5]],
            [[4., 0., 2.], [4., -1., 2.]],
        ])
        levels = np.array([[0., 0.], [0., 0.], [5., 5.], [2., 2.]])
        combined, separate = MeshBuffers(), MeshBuffers()
        retaining_faces(combined, tops, levels)
        for i in (0, 2):
            retaining_faces(separate, tops[i:i + 1], levels[i:i + 1])
        vertices, faces = map(np.asarray, combined["retaining wall"])
        np.testing.assert_array_equal(vertices, separate["retaining wall"][0])
        np.testing.assert_array_equal(faces, separate["retaining wall"][1])
        a, b, c = vertices[faces].transpose(1, 0, 2)
        area = np.linalg.norm(np.cross(b - a, c - a), axis=1) * 0.5
        self.assertTrue((area > 0).all())
        self.assertAlmostEqual(area.sum(), 1.2 + 1.25)
        self.assertTrue((np.ptp(vertices[faces, 2], axis=1) < 2.).all())

    def draw(self, kind, rise, stations=(6., -6.), *, source=None):
        body = WaterBody(self.water, 0., water_class=kind)
        crest = np.column_stack((np.zeros(len(stations)), stations, np.full(len(stations), rise)))
        edges = np.stack((crest[:-1], crest[1:]), axis=1)
        meshes = MeshBuffers()
        bank_wall_faces(meshes, source or self.source, body, edges, np.zeros(edges.shape[:2]))
        meshes.pack()
        return meshes

    def test_wall_parts_follow_the_water_side_and_stay_below_the_walk(self):
        for kind, height, materials in (
            ("pond", 1.2, {"bank timber", "bank timber pile"}),
            ("pond", 2.5, {"bank plinth", "bank sandstone", "bank sandstone ochre", "bank coping"}),
            ("lake", 3.5, {"bank plinth", "bank sandstone", "bank sandstone ochre", "bank coping"}),
            ("reservoir", 4., {"bank plinth", "bank concrete", "bank coping"}),
            ("canal", 2., {"bank steel", "bank coping"}),
            ("river", 3., {"bank steel", "bank coping"}),
            ("lake", 8., {"bank plinth", "bank concrete", "bank coping"}),
        ):
            with self.subTest(kind=kind, height=height):
                meshes = self.draw(kind, height)
                self.assertEqual(set(meshes), materials)
                for name, (vertices, faces) in meshes.items():
                    self.assertIn(name, SURFACES)
                    self.assertGreaterEqual(vertices[:, 2].min(), -1e-9)
                    self.assertLessEqual(vertices[:, 2].max(), height + 1e-9)
                    self.assertLessEqual(vertices[:, 0].max(), 1e-9)
                    self.assertGreaterEqual(vertices[:, 0].min(), -0.201)
                    a, b, c = vertices[faces].transpose(1, 0, 2)
                    self.assertTrue((np.linalg.norm(np.cross(b - a, c - a), axis=1) > 1e-10).all())

    def test_plinth_samples_the_stage_and_stays_below_a_falling_crest(self):
        crest = np.array([[[0., 6., 1.8], [0., -6., 0.33]]])
        previous = None
        for stage in (0., 13.5):
            body = WaterBody(self.water, stage, water_class="lake")
            shore = shore_grade((body,), shapely.box(-12, -15, 12, 15), shapely.Polygon())
            meshes = MeshBuffers()
            bank_wall_faces(
                meshes, self.source, body, crest + [0., 0., stage], np.full((1, 2), stage - 0.005),
            )
            meshes.pack()
            points, faces = meshes["bank plinth"]
            x, y, z = points.T
            height = z - stage
            self.assertAlmostEqual(x.min(), -0.135)
            self.assertLess(x.min(), meshes["bank sandstone"][0][:, 0].min())

            def under_cap(station):
                return np.interp(station, [-6., 6.], [0.33, 1.8]) - 0.19

            self.assertTrue((height <= under_cap(y) + 1e-8).all())
            drop = wall_runoff_drop(points, faces)
            self.assertTrue((drop <= 0.391).all())
            for name in ("bank sandstone", "bank sandstone ochre"):
                stones, _ = meshes[name]
                self.assertAlmostEqual(stones[stones[:, 1] > 0, 2].min(), stage + 0.385)
                cap = under_cap(stones[:, 1])
                self.assertTrue((stones[:, 2] - stage <= cap + 1e-8).all())
            np.testing.assert_allclose(drop + height, np.minimum(under_cap(y), 0.385), atol=1e-7)
            film, deposit, splash = retaining_wall_wash(shore, self.source, points, faces)
            self.assertGreater(film[x < 0].max(), 0.85)
            self.assertGreater(deposit[x < 0].max(), 0.63)
            self.assertGreater(splash[x < 0].max(), 0.75)
            if previous is not None:
                np.testing.assert_allclose((film, deposit, splash), previous, atol=1e-6)
            previous = film, deposit, splash

    def test_wall_batches_preserve_edge_order_across_courses_and_materials(self):
        # Include both station directions, a sloping stage, a short exposed
        # end and a degenerate edge. Pond heights cross both finish thresholds.
        xy = np.array([[0., 6.], [0., 2.], [2., 4.], [2., 4.], [4., -3.], [0., -6.]])
        stage = np.linspace(-.3, .2, len(xy))
        crest = np.column_stack((xy, stage + [.3, 1.5, 4., 6., 7., 1.]))
        edges = np.stack((crest[:-1], crest[1:]), axis=1)
        levels = np.column_stack((stage[:-1], stage[1:]))
        for kind in ("pond", "river", "reservoir"):
            body = WaterBody(self.water, 0., water_class=kind)
            separate = MeshBuffers()
            for edge, level in zip(edges, levels, strict=True):
                bank_wall_faces(separate, self.source, body, edge[None], level[None])
            for limit in (7, 4096):
                with self.subTest(kind=kind, limit=limit), patch(
                    "outshine.architecture.transport.bank_walls._MAX_BATCH_UNITS", limit,
                ):
                    combined = MeshBuffers()
                    bank_wall_faces(combined, self.source, body, edges, levels)
                    self.assertEqual(list(combined), list(separate))
                    for name in separate:
                        for actual, expected in zip(combined[name], separate[name], strict=True):
                            np.testing.assert_array_equal(actual, expected)

    def test_tapered_courses_keep_the_same_exposed_area_over_a_tile_cut(self):
        def area(stations, slope):
            body = WaterBody(self.water, 0., water_class="lake")
            path = np.array([[0., y, 1.1 + slope * y] for y in stations])
            edges = np.stack((path[:-1], path[1:]), axis=1)
            meshes = MeshBuffers()
            bank_wall_faces(meshes, self.source, body, edges, np.zeros(edges.shape[:2]))
            meshes.pack()
            result = {}
            for name, (points, faces) in meshes.items():
                a, b, c = points[faces].transpose(1, 0, 2)
                normal = np.cross(b - a, c - a)
                self.assertTrue((np.linalg.norm(normal, axis=1) > 1e-10).all())
                result[name] = -normal[:, 0].sum() / 2
            return result

        for slope in (-0.13, 0.13):
            whole = area([6., -6.], slope)
            split = area([6., 4.8, 1.37, -2., -5., -6.], slope)
            self.assertEqual(whole.keys(), split.keys())
            for name in whole:
                self.assertAlmostEqual(whole[name], split[name], places=6)

    def test_coping_drains_outward_to_a_bevel_and_keeps_the_dry_crest(self):
        points, faces = self.draw("lake", 2.)["bank coping"]
        a, b, c = points[faces].transpose(1, 0, 2)
        normal = np.cross(b - a, c - a)
        upper = normal[normal[:, 2] > 0]
        slope = -upper[:, 0] / upper[:, 2]
        self.assertTrue((slope > 0).all())
        self.assertAlmostEqual(slope.max(), 1.)
        self.assertTrue(0.02 < slope.min() < 0.03)
        self.assertTrue((points[points[:, 2] == 2., 0] == 0).all())
        self.assertEqual(SURFACE_DETAIL["bank coping"], "cut limestone")
        self.assertTrue(np.isfinite(ground_detail("cut limestone")).all())

    def test_facing_resolves_moss_separately_from_lichen(self):
        scene = SceneView.__new__(SceneView)
        scene.source = self.source
        scene.stone_woodland_edge = scene.stone_trail_edge = None
        scene.substrate_blends = {}
        scene.canopy_seed = 18
        for kind, name in (("lake", "bank sandstone"), ("reservoir", "bank concrete")):
            scene.water_plan = (WaterBody(self.water, 0., water_class=kind),)
            shore = shore_grade(scene.water_plan, shapely.box(-15, -15, 15, 15), shapely.Polygon())
            scene.local = SimpleNamespace(support=SimpleNamespace(shore=shore))
            vertices, faces = self.draw(kind, 3.5)[name]
            scene.ground_vegetation_prior = SimpleNamespace(stone_moisture=0.84)
            (material, points, _), = scene.colonized_stone(name, vertices, faces)
            self.assertEqual(material, DAMP_STONE_SURFACES[name])
            lichen, moss = scene.substrate_blends[id(points)].T
            self.assertGreater(lichen.max(), 0.)
            self.assertGreater(moss[points[:, 2] < 1].mean(), moss[points[:, 2] > 3].mean())
            self.assertGreater(np.ptp(moss[points[:, 2] < 0.4]), 0.)
            scene.ground_vegetation_prior.stone_moisture = 0.54
            (_, points, _), = scene.colonized_stone(name, vertices, faces)
            dry = scene.substrate_blends[id(points)]
            self.assertGreater(moss.mean(), dry[:, 1].mean() if dry.ndim == 2 else 0.)

    def test_grain_follows_the_axis_of_each_timber(self):
        for material, along in (("bank timber", 1), ("bank timber pile", 0)):
            tint = ground_detail(material)[..., 0]
            self.assertLess(np.diff(tint, axis=along).std(), np.diff(tint, axis=1 - along).std())

    def test_earth_fixed_joints_survive_edge_splits_and_camera_motion(self):
        for kind in ("lake", "pond", "canal", "reservoir"):
            whole = self.draw(kind, 1.5)
            split = self.draw(kind, 1.5, (6., 1.23, -6.))
            source = SimpleNamespace(lon=0., lat=10 / self.source.metres[1], metres=self.source.metres)
            shifted = self.draw(kind, 1.5, (-4., -16.), source=source)
            for name, (points, _) in whole.items():
                with self.subTest(kind=kind, name=name):
                    def stations(vertices):
                        return np.unique(vertices[:, 1].round(5))

                    self.assertEqual(set(stations(split[name][0])) - {1.23}, set(stations(points)))
                    np.testing.assert_allclose(
                        stations(shifted[name][0] + [0., 10., 0.]), stations(points), atol=1e-5,
                    )

    def test_revetment_search_skips_far_runs_without_moving_bank_stations(self):
        # Both ends of the central segment are outside the pavement search.
        shore = shapely.MultiLineString([
            [(-800, 0), (-100.4, 0), (102.9, 0), (800, 400)],
            [(60, 80), (60, -80)],
            [(200, 400), (300, 400)],
        ])
        walk = shapely.box(-3, SHORE_REACH_M, 65, 20)
        index, _ = segment_index((walk.boundary,))
        original, _ = segment_index((shapely.segmentize(shore, 1.),))
        selected = _revetment_segments(shore, index)
        self.assertLess(len(selected), len(original) // 4)

        def hits(segments):
            feet = shapely.line_interpolate_point(segments, .5, normalized=True)
            rows, edges = index.query_nearest(feet, max_distance=SHORE_REACH_M, all_matches=False)
            return shapely.to_wkb(segments[rows]), edges

        expected = hits(original.geometries)
        self.assertGreater(len(expected[0]), 60)
        for before, after in zip(expected, hits(selected), strict=True):
            np.testing.assert_array_equal(before, after)
        remote = shapely.LineString([(200, 300), (600, 400)])
        self.assertEqual(len(_revetment_segments(remote, index)), 0)

    def test_dense_paving_falls_back_to_the_full_bank(self):
        contact = shapely.LineString([(0, 0), (350, 0)])
        index, _ = segment_index([shapely.box(i, 1, i + .5, 3).boundary for i in range(100)])
        segments = _revetment_segments(contact, index)
        self.assertEqual(len(segments), 350)

    def test_bank_paving_keeps_whole_near_parts_and_the_exact_search_limit(self):
        body = WaterBody(self.water, 0., water_class="lake")
        walk = shapely.box(4, -100, 7, 100)
        far = shapely.box(60, -5, 90, 5)
        limit = shapely.box(SHORE_REACH_M, -5, 30, 5)
        routes = {
            "road": shapely.MultiPolygon([walk, far]),
            "paving": limit, "sidewalk": shapely.Polygon(),
        }
        full = shapely.union_all(list(routes.values()))
        shore = shore_grade((body,), shapely.box(-12, -15, 12, 15), full)
        nearby = bank_paving(routes, shore.contacts)
        self.assertTrue(nearby.equals(walk.union(limit)))

        def walls(paving):
            return paved_revetments(shore, self.source, (), paving, lambda xy: np.full(len(xy), 7.))

        self.assertTrue(walls(full).equals_exact(walls(nearby), 0))

    def test_paving_search_keeps_limit_edges_and_excludes_artificial_cuts(self):
        contacts = [shapely.LineString([(0, y), (0, y + 5)]) for y in (-30, 25)]
        body = WaterBody(self.water, 0., water_class="lake")
        shore = ShoreGrade((body, body), contacts, None)
        empty = shapely.Polygon()

        def walls(paving):
            return paved_revetments(shore, self.source, (), paving, lambda xy: np.full(len(xy), 10.))

        for x in (SHORE_REACH_M, -50.):
            road = shapely.segmentize(shapely.box(x, -600, 60, 600), 1.)
            routes = {"road": road, "paving": empty, "sidewalk": empty}
            with TemporaryDirectory() as directory:
                cache = Path(directory)
                search = bank_paving(routes, contacts, cache=cache, search_only=True)
                full = bank_paving(routes, contacts, cache=cache)
                self.assertTrue(full.equals(road))
                self.assertEqual(len(search.geoms), 2)
                self.assertLess(search.area, road.area / 10)
                self.assertEqual(walls(routes), walls(full))
                if x > 0:
                    self.assertEqual(walls(search).length, 10.)
                else:
                    # Inside the wide pavement, no real edge is within reach.
                    self.assertIsNone(walls(search))

    def test_invalid_paving_clip_falls_back_to_the_complete_polygon(self):
        road = shapely.segmentize(shapely.box(3, -600, 10, 600), 1.)
        routes = {"road": road, "paving": shapely.Polygon(), "sidewalk": shapely.Polygon()}
        contact = shapely.LineString([(0, 0), (0, 5)])
        invalid = shapely.Polygon([(2, 0), (6, 5), (2, 5), (6, 0)])
        with patch.object(shapely, "clip_by_rect", return_value=np.array([invalid])) as clip:
            self.assertTrue(bank_paving(routes, [contact], search_only=True).equals(road))
            clip.assert_called_once()

    def test_sustained_cliff_below_a_walk_stays_natural(self):
        body = WaterBody(self.water, 0., water_class="lake")
        walk = shapely.box(4, -50, 7, 50)
        shore = shore_grade((body,), shapely.box(-12, -15, 12, 15), walk)
        cliff = lambda xy: 1. + 1.5 * xy[:, 0]
        terrace = lambda xy: np.full(len(xy), 7.)
        self.assertIsNone(paved_revetments(shore, self.source, (), walk, cliff))
        self.assertIsNotNone(paved_revetments(shore, self.source, (), walk, terrace))

    def test_bank_paving_reuse_tracks_routes_and_eligible_shore_sections(self):
        extent = shapely.box(-12, -30, 12, 30)
        walk = shapely.box(4, -50, 7, 50)
        routes = {"road": shapely.Polygon(), "paving": shapely.Polygon(), "sidewalk": walk}
        deck = SimpleNamespace(footprint=shapely.box(-10, -2, 10, 2))

        def walls(body, decks=(), height=7.):
            shore = shore_grade((body,), extent, walk)
            return paved_revetments(shore, self.source, decks, routes, lambda xy: np.full(len(xy), height))

        lake = WaterBody(self.water, 0., water_class="lake")
        river = WaterBody(self.water, 0., water_class="river")
        with TemporaryDirectory() as directory:
            self.source.partition_cache = Path(directory)
            self.assertIsNone(walls(river))
            self.assertIsNone(walls(WaterBody(self.water, 0., water_class="lake", intermittent=True)))
            self.assertEqual(list(Path(directory).iterdir()), [])
            full = walls(lake)
            with patch("outshine.water.shore_grade._near_bank", side_effect=AssertionError):
                self.assertEqual(walls(lake).wkb, full.wkb)
                self.assertIsNone(walls(lake, height=.1))
            self.assertLess(walls(river, (deck,)).length, full.length)
            routes["sidewalk"] = shapely.box(40, -50, 44, 50)
            self.assertIsNone(walls(lake))
            self.assertEqual(len(list(Path(directory).glob("*.npz"))), 3)
