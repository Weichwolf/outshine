import importlib.util
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.bridge_approach import BridgeApproach
from outshine.architecture.transport.endpoint_grades import EndpointTransition
from outshine.architecture.transport.water_span import WaterSpan
from outshine.geometry import packed_arrays
from outshine.geometry.mesh_cache import read_surface, store_surface
from outshine.geometry.triangle_indices import sequential_faces
from outshine.sources.elevation import Elevation
from outshine.sources.tile_rings import TileRings, tile_rings
from outshine.sources.tiles import decode_vector
from outshine.sources.vector_geometry import tile_shapes
from outshine.terrain.regional_tessellation import TerrainProjection
from outshine.water.river_control import RiverControl, RiverProfile
from outshine.water.water_surface import WaterBody
from outshine.world import regional
from outshine.world.regional_cache import _building_key


class RegionalCacheTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.source = SimpleNamespace(
            lat=0.0,
            lon=0.0,
            datum=0.0,
            metres=np.full(2, 111132.0),
            regional_cache=self.cache,
        )
        self.dem = Elevation([])
        self.dem.sample = lambda lat, lon: np.full_like(lat, 2.0)
        self.water = WaterBody(shapely.box(74, 198, 103, 302), 0, water_class="pond")
        self.data = {}

    @unittest.skipIf(packed_arrays._blosc is None, "Requires Blosc in imagecodecs")
    def test_packed_partition_indices_preserve_layout_and_handle_unavailable_codec(self):
        grid = np.eye(3)
        faces = np.tile([0, 1, 2], (4096, 1)).astype(np.int64)[:, ::-1]
        parts = [("water", grid, faces), ("bed", grid, faces[::2])]
        store_surface(self.cache, "dense", parts)
        path = self.cache / "dense.npz"
        self.assertLess(path.stat().st_size, faces.nbytes)
        for expected, result in zip(parts, read_surface(self.cache, "dense"), strict=True):
            np.testing.assert_array_equal(result[2], expected[2], strict=True)
        with patch.object(packed_arrays, "_blosc", None):
            self.assertIsNone(read_surface(self.cache, "dense"))
            store_surface(self.cache, "plain", parts)
        np.testing.assert_array_equal(read_surface(self.cache, "plain")[0][2], faces, strict=True)

        with np.load(path, allow_pickle=False) as saved:
            data = dict(saved)
        packed, = (key for key in data if key.endswith(".blosc"))
        values = data.pop(packed)
        count = f".{faces.size + faces[::2].size}."
        for key, contents in (
            (packed, values[:8]),
            (packed.replace(count, ".9999999999."), values),
            (packed.replace(count, ".6144x3."), values),
            (packed.replace(count, ".3072x6."), values),
        ):
            np.savez(path, **data, **{key: contents})
            self.assertIsNone(read_surface(self.cache, "dense"))

    @unittest.skipIf(packed_arrays._blosc is None, "Requires Blosc in imagecodecs")
    def test_packed_corners_preserve_float_bits_and_legacy_files(self):
        faces = sequential_faces(2048)
        for kind in ("<f4", ">f4", "<f8", ">f8"):
            points = np.tile(np.eye(3), (2048, 1)).astype(kind)
            points[::3, 1] = -0.0
            points[::3, 2] = np.nextafter(1., 2., dtype=points.dtype.type)
            parts = [("soil", points[:, ::-1], faces), ("road", points, faces)]
            store_surface(self.cache, "corners", parts)
            path = self.cache / "corners.npz"
            self.assertLess(path.stat().st_size, points.nbytes)
            warm = read_surface(self.cache, "corners")
            for (_, expected, _), (_, actual, _) in zip(parts, warm, strict=True):
                self.assertEqual(actual.dtype, expected.dtype)
                self.assertEqual(actual.tobytes(), expected.tobytes())
            with patch.object(packed_arrays, "_blosc", None):
                self.assertIsNone(read_surface(self.cache, "corners"))
                store_surface(self.cache, "plain", parts)
            self.assertEqual(read_surface(self.cache, "plain")[1][1].tobytes(), points.tobytes())

    def test_packed_coordinates_cannot_replace_indices_or_change_layout(self):
        for name, member in (
            ("faces0", "faces0.<f8.8192.blosc"),
            ("<f8", "<f8.>f8.8192.blosc"),
            ("<f8", "<f8.<f8.4096x3.blosc"),
        ):
            path = self.cache / "invalid.npz"
            np.savez(path, **{member: np.empty(0, dtype=np.uint8)})
            with self.subTest(member=member), np.load(path, allow_pickle=False) as saved:
                with patch.object(packed_arrays, "read_field") as read, self.assertRaises(ValueError):
                    packed_arrays.read_mesh_buffer(saved, name)
                read.assert_not_called()

    def test_implicit_faces_share_immutable_indices_and_preserve_other_orders(self):
        grid = np.arange(54.).reshape(18, 3)
        faces = sequential_faces(6)
        parts = [
            ("bed", grid, faces), ("bank", grid[:15], sequential_faces(5)),
            ("reverse", grid, faces[:, ::-1]), ("explicit", grid, faces.copy()),
        ]
        store_surface(self.cache, "implicit", parts)
        with np.load(self.cache / "implicit.npz", allow_pickle=False) as saved:
            self.assertEqual(saved[faces.dtype.str].size, 2 * faces.size)
        result = read_surface(self.cache, "implicit")
        for (_, vertices, indices), (_, xyz, actual) in zip(parts, result, strict=True):
            np.testing.assert_array_equal(xyz, vertices, strict=True)
            np.testing.assert_array_equal(actual, indices, strict=True)
        self.assertTrue(np.shares_memory(result[0][2], result[1][2]))
        with self.assertRaises(ValueError):
            result[0][2].setflags(write=True)
        self.assertTrue(result[-1][2].flags.writeable)

    def test_implicit_faces_require_complete_unshared_triangles(self):
        for vertices in ('["<f8", [4, 3]]', "null"):
            np.savez(
                self.cache / "bad.npz", key="bad", parts=f'[[0, false, {vertices}, null]]',
                **{"<f8": np.arange(12.)},
            )
            self.assertIsNone(read_surface(self.cache, "bad", shared_vertices=np.eye(3)))

    def test_partition_buffers_share_only_the_original_grid(self):
        grid = np.eye(3)
        faces = np.array([[0, 1, 2]], dtype=np.int32)
        parts = [(np.int64(-1), grid, faces), (7, grid.copy(), faces[:, ::-1])]
        store_surface(self.cache, "cuts", parts, shared_vertices=grid)
        with np.load(self.cache / "cuts.npz", allow_pickle=False) as saved:
            self.assertEqual(saved[grid.dtype.str].size, grid.size)
            self.assertEqual(saved[faces.dtype.str].size, 2 * faces.size)
        self.assertIsNone(read_surface(self.cache, "cuts"))
        current = grid.copy()
        first, second = read_surface(self.cache, "cuts", shared_vertices=current)
        self.assertEqual((first[0], second[0]), (-1, 7))
        self.assertIs(first[1], current)
        self.assertFalse(np.shares_memory(second[1], current))
        np.testing.assert_array_equal(second[1], grid, strict=True)
        np.testing.assert_array_equal(first[2], faces, strict=True)
        np.testing.assert_array_equal(second[2], faces[:, ::-1], strict=True)

    def draw(self, *, focal=720, approaches=(), crossings=(), projection=None):
        with (
            patch.object(
                regional,
                "tile_rect",
                return_value=np.array([[0.0, 300.0], [100.0, 200.0]]),
            ),
            patch.object(regional, "regional_tile_grid", return_value=(16, [])),
        ):
            return regional.tile_surface(
                self.source,
                {"tile": (14, 0, 0)},
                self.dem,
                focal,
                20,
                self.data,
                (),
                approaches,
                crossings=crossings,
                water_plan=(self.water,),
                natural_terrain_relief=projection is not None,
                terrain_projection=projection,
            )[0]

    def test_cut_cache_tracks_actual_view_splits_and_missing_mesh_keys(self):
        self.source.partition_cache = self.cache / "cuts"
        eye = np.array([30., 190., 15.])
        away = TerrainProjection.from_view(eye, np.array([0., -1., 0.]), 720.)
        toward = TerrainProjection.from_view(eye, np.array([0., 1., 0.]), 720.)
        with patch("outshine.terrain.surface_partition.store_surface", wraps=store_surface) as save:
            baseline = self.draw(projection=away)
            save.assert_not_called()
            with patch.object(regional, "partition_tile", side_effect=AssertionError):
                self.draw(projection=away)
            split = self.draw(projection=toward)
            self.assertGreater(sum(len(f) for _, _, f in split), sum(len(f) for _, _, f in baseline))
            self.assertTrue(save.called)
            self.dem.detail = object()
            save.reset_mock()
            self.draw(projection=away)
            self.assertTrue(save.called)

    @unittest.skipUnless(importlib.util.find_spec("mapbox_vector_tile"), "places extra required")
    def test_packed_wings_preserve_courts_projection_raster_and_cache(self):
        import mapbox_vector_tile

        blocks = [
            shapely.box(x, -3, x + 18, 16) - shapely.box(x + 3, 1, x + 9, 9)
            for x in range(-3, 2100, 21)
        ]
        feature = {"geometry": shapely.MultiPolygon(blocks), "properties": {"render_height": 8}}
        payload = mapbox_vector_tile.encode(
            {"name": "building", "features": [feature]}, default_options={"y_coord_down": True},
        )
        with patch("outshine.sources.tiles.receipt_bytes", return_value=payload):
            row = {"kind": "vector"}
            raw = decode_vector(row, layers=("building",))
            packed = decode_vector(row, layers=("building",), packed_polygons=("building",))
        first, second = [data["building"]["features"][0]["geometry"] for data in (raw, packed)]
        rings = second["coordinates"]
        self.assertIsInstance(rings, TileRings)
        self.assertEqual(rings.coordinates(), first["coordinates"])
        a, b = tile_shapes([first, second])
        self.assertEqual(a.wkb, b.wkb)
        projected = tile_shapes([first, second], project=lambda xy: xy * [1.5, -0.75] + [0.2, 0.7])
        self.assertEqual(projected[0].wkb, projected[1].wkb)
        self.assertEqual(len(b.geoms), len(blocks))
        self.assertTrue(all(len(part.interiors) == 1 for part in b.geoms))
        left, right = [regional.class_fields(data, 733, set(), False)[1] for data in (raw, packed)]
        np.testing.assert_array_equal(left, right)
        with (
            patch.object(regional, "building_shells", return_value=[]) as shells,
            patch.object(TileRings, "coordinates", side_effect=AssertionError),
        ):
            for self.data in (raw, packed):
                self.draw()
            self.assertEqual(shells.call_count, 1)

    def test_building_key_includes_vertices_holes_shells_and_tags(self):
        def key(coords, height=8):
            feature = {
                "geometry": {"type": "MultiPolygon", "coordinates": coords},
                "properties": {"render_height": height},
            }
            return _building_key({"features": [feature], "extent": 4096})

        rings = TileRings(
            np.array([[0, 0], [4, 0], [0, 4], [0, 0],
                      [1, 1], [1, 2], [2, 1], [1, 1],
                      [5, 0], [7, 0], [5, 2], [5, 0]]),
            np.array([0, 4, 8, 12]),
            np.array([0, 2, 3]),
        )
        original = key(rings)
        self.assertEqual(original, key(rings.coordinates()))
        self.assertNotEqual(original, key(replace(rings, xy=rings.xy + [1, 0])))
        self.assertNotEqual(original, key(replace(rings, rings=np.array([0, 5, 8, 12]))))
        self.assertNotEqual(original, key(replace(rings, polygons=np.array([0, 1, 2, 3]))))
        self.assertNotEqual(original, key(rings, height=9))

    def test_nonstandard_polygon_commands_defer_to_the_scalar_decoder(self):
        # Move, three lines, close. Cursor moves 12 east and 8 north per shell.
        square = [9, 24, 0, 26, 16, 0, 0, 16, 15, 0, 15]
        words = square * 100
        self.assertIsNotNone(tile_rings(words))
        for tail in (square[:-1], [9], [9, 0, 0, 10, 2, 2, 15], [9, 0, 0, 18, 2, 2, 2, 2, 15]):
            self.assertIsNone(tile_rings(words + tail))
        self.assertIsNone(tile_rings(words + [9, 4_000_000, *square[2:]]))

    def test_distant_building_rings_keep_holes_and_fractional_pixel_edges(self):
        shell = shapely.box(-3, 2, 10, 12).difference(shapely.box(3, 5, 7, 8))
        wings = shapely.MultiPolygon([shell, shapely.box(13, 2, 18, 7)])
        data = {"building": {"extent": 20, "features": [{
            "properties": {"render_height": 6.5},
            "geometry": shapely.geometry.mapping(wings),
        }]}}
        _, roofs = regional.class_fields(data, 12, set(), False)
        expected = np.zeros((12, 12))
        expected[1:8, :7] = 6.5
        expected[3:5, 1:5] = 0
        expected[1:5, 7:11] = 6.5
        np.testing.assert_array_equal(roofs, expected)

    def test_distant_water_tile_uses_the_current_raster_roof_heights(self):
        tags = {"render_height": 5}
        self.data["building"] = {
            "extent": 100,
            "features": [{
                "properties": tags,
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[(10, 10), (40, 10), (40, 50), (10, 10)]],
                },
            }],
        }

        def roof():
            return next(v[:, 2] for name, v, _ in self.draw(focal=60) if name == "regional roofs")

        first = roof()
        with patch.object(regional, "partition_tile", side_effect=AssertionError):
            np.testing.assert_array_equal(roof(), first)
            tags["render_height"] += 3
            np.testing.assert_allclose(roof(), first + 3)

    def test_distant_walls_keep_slope_and_step_at_the_local_boundary(self):
        heights = np.array([[6., 3., 0.], [6., 0., 0.]], dtype="f4")
        outside = np.zeros_like(heights, dtype=bool)
        outside[0, 0] = True
        rows, cols = np.indices((3, 4))
        ground = np.column_stack((cols.ravel(), -rows.ravel(), np.arange(12))).astype(float)
        faces = np.arange(12).reshape(3, 4)[:-1, :-1, None] + [0, 4, 5, 1]
        # Both neighbours are inside the local window. The equal one
        # hides the south wall and the lower one leaves an east step.
        roof, west, east, north = regional._raster_buildings(heights, ground, faces, outside)
        np.testing.assert_array_equal(roof[1][:, 2], np.full(4, 8.5))
        np.testing.assert_array_equal(west[1][:, 2], [8.5, 8.5, 4., 0.])
        np.testing.assert_array_equal(north[1][:, 2], [8.5, 8.5, 0., 1.])
        np.testing.assert_array_equal(east[1], [[1, -1, 8.5], [1, 0, 8.5], [1, 0, 4], [1, -1, 8]])

    def test_gate_section_and_retaining_profile_invalidate_still_reach(self):
        profile = RiverProfile(
            np.zeros(2), self.source.metres, shapely.LineString([(80, 200), (80, 300)]),
            np.array([0.0, 100.0]), np.array([0.0, -1.0]),
        )
        section = np.array([[74, 245], [95, 245]]) / self.source.metres
        control = RiverControl(("river", "1"), section, 3.0, 0.0, profile, retaining_limits_m=(-10, 10))
        self.water = replace(self.water, control=control)
        self.draw()
        with patch.object(regional, "partition_tile", side_effect=AssertionError):
            self.draw()
        for changed in (
            replace(control, upstream_m=4.0),
            replace(control, retaining_limits_m=(-20, 20)),
            replace(control, section=section + [0, 0.0001]),
            replace(control, profile=replace(profile, axis=profile.axis.reverse())),
        ):
            self.water = replace(self.water, control=changed)
            self.draw()
        self.assertEqual(len(list(self.cache.glob("*.npz"))), 5)

    def test_excavation_depth_and_approach_curve_invalidate_bridge_tile(self):
        span = WaterSpan(np.array([20.0, 250.0]), np.array([1.0, 0.0]), 20, 1.0, 0.0)
        crossing = SimpleNamespace(footprint=shapely.box(0, 245, 20, 255), span=span, thickness=0.2)
        profile = EndpointTransition([0, 40], [[1, 0, 0, 0]], 0, 0, 1, 1)
        approach = BridgeApproach(
            shapely.box(20, 245, 60, 255), shapely.LineString([(20, 245), (20, 255)]),
            crossing.footprint, span.origin, span.direction, span, profile,
        )

        def build(work):
            return self.draw(approaches=(work,), crossings=(crossing,))

        build(approach)
        with patch.object(regional, "partition_tile", side_effect=AssertionError):
            build(approach)
        crossing.thickness += 0.1
        build(approach)
        raised = replace(profile, coefficients=[[1.5, 0, 0, 0]])
        build(replace(approach, profile=raised))
        self.assertEqual(len(list(self.cache.glob("*.npz"))), 3)

    def test_live_stage_and_terrain_replace_only_changed_geometry(self):
        original = self.draw()
        with patch.object(regional, "partition_tile", side_effect=AssertionError):
            warm = self.draw()
        for first, second in zip(original, warm, strict=True):
            self.assertEqual(first[0], second[0])
            for a, b in zip(first[1:], second[1:], strict=True):
                self.assertEqual(a.dtype, b.dtype)
                np.testing.assert_array_equal(a, b)

        def highest(products, material):
            return max(v[:, 2].max() for name, v, _ in products if name == material)

        self.water = replace(self.water, level=1.0)
        raised = self.draw()
        self.assertAlmostEqual(
            highest(raised, "regional water") - highest(original, "regional water"), 1.0
        )
        self.dem.sample = lambda lat, lon: np.full_like(lat, 6.0)
        self.assertGreater(
            highest(self.draw(), "regional soil"), highest(raised, "regional soil")
        )
        self.assertEqual(len(list(self.cache.glob("*.npz"))), 3)

    def test_building_tags_and_dem_receipts_invalidate_shells(self):
        tags = {"render_height": 5}
        self.data["building"] = {
            "features": [
                {
                    "properties": tags,
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [[(1, 1), (4, 1), (4, 5), (1, 1)]],
                    },
                }
            ],
            "extent": 100,
        }
        with patch.object(regional, "building_shells", return_value=[]) as shells:
            self.draw()
            self.draw()
            self.assertEqual(shells.call_count, 1)
            tags["render_height"] += 1
            self.draw()
            self.dem.receipts[(12, 0, 0)] = {"sha256": "changed"}
            self.draw()
            self.assertEqual(shells.call_count, 3)

    def test_changed_downstream_profile_and_route_replace_their_mesh(self):
        profile = RiverProfile(
            np.zeros(2),
            self.source.metres,
            shapely.LineString([(90, 200), (90, 300)]),
            np.array([0.0, 100.0]),
            np.array([0.0, -1.0]),
        )
        self.water = replace(self.water, profile=profile, water_class="river")
        original = self.draw()
        self.water = replace(
            self.water, profile=replace(profile, drops_m=np.array([0.0, -3.0]))
        )
        lowered = self.draw()

        def downstream(products):
            return min(
                v[:, 2].min() for name, v, _ in products if name == "regional water"
            )

        self.assertLess(downstream(lowered), downstream(original) - 1.9)
        self.data["transportation"] = {
            "extent": 100,
            "features": [
                {
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [(50, 0), (50, 100)],
                    },
                    "properties": {"class": "tertiary"},
                }
            ],
        }
        self.assertIn("road", {name for name, _, _ in self.draw()})
        self.assertEqual(len(list(self.cache.glob("*.npz"))), 3)

    def test_detailed_elevation_bypasses_cached_geometry(self):
        self.draw()
        self.dem.detail = object()
        with patch.object(regional, "read_surface", side_effect=AssertionError):
            self.draw()

    def test_packed_parts_keep_order_types_and_separate_indices(self):
        vertices = np.arange(24, dtype=np.float32).reshape(4, 6)[:, ::2]
        mesh = [
            ("wall", vertices, np.arange(4, dtype=np.int32).reshape(1, 4)),
            ("roof", vertices.astype(float), np.empty((0, 3), dtype=int)),
            ("wall", vertices, np.array([[0, 2, 1]], dtype=np.int32)),
        ]
        store_surface(self.cache, "parts", mesh)
        warm = read_surface(self.cache, "parts")
        for expected, actual in zip(mesh, warm, strict=True):
            self.assertEqual(actual[0], expected[0])
            for a, b in zip(expected[1:], actual[1:], strict=True):
                np.testing.assert_array_equal(a, b, strict=True)
        warm[0][1][:] = 0
        np.testing.assert_array_equal(warm[2][1], vertices)

    def test_truncated_or_mismatched_mesh_is_a_miss(self):
        mesh = [("soil", np.eye(3), np.array([[0, 1, 2]]))]
        mesh.append((np.str_("walls"), mesh[0][1], mesh[0][2]))
        store_surface(self.cache, "original", mesh)
        warm = read_surface(self.cache, "original")
        self.assertIs(type(warm[0][0]), str)
        self.assertIs(type(warm[1][0]), np.str_)
        path = self.cache / "other.npz"
        (self.cache / "original.npz").rename(path)
        self.assertIsNone(read_surface(self.cache, "other"))
        path.write_bytes(path.read_bytes()[:50])
        self.assertIsNone(read_surface(self.cache, "other"))
