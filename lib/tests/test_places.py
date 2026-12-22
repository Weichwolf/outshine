import hashlib
import importlib.util
import io
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np
import shapely
from outshine.sources.elevation import (
    Elevation,
    ElevationDetail,
    decode_terrarium,
    shared_terrain_rasters,
)
from outshine.sources.esri_elevation import EsriElevation, reconcile_elevation_nodes
from outshine.sources.raster_elevation import RasterElevationDetail
from outshine.sources.tiles import (
    AnyTag,
    acquire,
    covering_tiles,
    decode_vector,
    mercator_samples,
    receipt_bytes,
    tile_geography,
)
from outshine.terrain.horizon import _horizon_tiles, horizon_heights
from PIL import Image

from lib.tests.fixtures.native_camera import PlaceCamera, read_camera


def north_camera():
    return PlaceCamera(
        "control",
        0,
        0,
        0,
        0,
        0,
        False,
        0,
        0,
        90,
        (1600, 900),
        "2026-06-21T12:00:00Z",
        "",
        240000,
    )


def webp(values, *, mode="RGB", lossless=True):
    pixels = np.zeros((*np.shape(values), 4 if mode == "RGBA" else 3), dtype=np.uint8)
    encoded = np.asarray(values) + 32768
    pixels[..., 0] = np.floor(encoded / 256).astype(np.uint8)
    pixels[..., 1] = np.floor(encoded % 256).astype(np.uint8)
    pixels[..., 2] = np.rint((encoded % 1) * 256).astype(np.uint8)
    if mode == "RGBA":
        pixels[..., 3] = 128
    stream = io.BytesIO()
    Image.fromarray(pixels).save(stream, format="WEBP", lossless=lossless)
    return stream.getvalue()


def stored(root, values, tile=(0, 0, 0), name="dem"):
    data = webp(values)
    path = Path(root) / (name + ".webp")
    path.write_bytes(data)
    return {
        "kind": "elevation",
        "tile": list(tile),
        "path": str(path),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


class PlaceCameraTests(unittest.TestCase):
    def test_equatorial_height_and_curved_earth_section(self):
        camera = north_camera()
        angle = np.deg2rad(0.01)
        expected = (6378137 * np.sin(angle), 0, 6378137 * (np.cos(angle) - 1))
        np.testing.assert_allclose(camera.local(0, 0.01, 0), expected, atol=1e-9)
        np.testing.assert_allclose(camera.local(0, 0, 23), (0, 0, 23), atol=1e-9)

    def test_camera_handedness_and_independent_image_edges(self):
        camera = north_camera()
        np.testing.assert_allclose(-camera.basis[:, 2], (0, 1, 0), atol=1e-15)
        self.assertAlmostEqual(np.linalg.det(camera.basis), 1)
        point = ((0, 10, 0), (0, 10, 10), (160 / 9, 10, 0), (0, -1, 0))
        pixel, depth = camera.project(point)
        np.testing.assert_allclose(
            pixel[:3], ((800, 450), (800, 0), (1600, 450)), atol=3e-13
        )
        self.assertTrue(np.isnan(pixel[3]).all())
        self.assertLess(depth[3], 0)
        with self.assertRaises(ValueError):
            camera.project(point, profile=(1000, 1000))

    def test_relative_height_requires_actual_dem_and_nd_coordinates_broadcast(self):
        camera = replace(north_camera(), samples_height=True, declared_height_m=60)
        for absent in (None, np.nan, True, [12]):
            with self.assertRaises(ValueError):
                camera.eye(absent)
        np.testing.assert_allclose(camera.eye(35), (0, 0, 95), atol=1e-9)
        values = camera.local(np.zeros((2, 1)), np.zeros(3), np.arange(3))
        self.assertEqual(values.shape, (2, 3, 3))
        np.testing.assert_allclose(
            values[..., 2], np.tile(np.arange(3), (2, 1)), atol=1e-9
        )

    def test_scenario_retains_origin_time_lens_and_sight_without_a_place_list(self):
        data = b'<scenario><world lat="47" lon="10" sightM="240000"/><render widthPx="1280" heightPx="720"/><clock start="2026-09-07T10:40:00Z" live="no"/><views><view fovDeg="33.97"><at lat="47" lon="10" heightM="1772" samplesHeight="no" bearingDeg="240" pitchDeg="-0.5"/></view></views></scenario>'
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            path = Path(root) / "ArbitraryName.scenario"
            path.write_bytes(data)
            camera = read_camera(path)
            self.assertEqual(camera.name, "ArbitraryName")
            self.assertEqual(camera.scenario_sha256, hashlib.sha256(data).hexdigest())
            self.assertEqual(camera.vertical_fov_deg, 33.97)
            self.assertEqual(camera.sight_m, 240000)
            self.assertEqual(camera.time_utc, "2026-09-07T10:40:00Z")
            self.assertFalse(camera.samples_height)


class PlaceHeightTests(unittest.TestCase):
    def test_esri_detail_interpolates_shared_nodes_and_preserves_coarse_holes(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            coarse = stored(root, np.full((2, 2), 10), name="coarse")
            west = stored(root, np.full((2, 2), 26), (2, 1, 1), "west")
            east = stored(root, np.full((2, 2), 30), (2, 2, 1), "east")
            left = np.full((257, 257), 26.0)
            left[:, 127:130] = np.nan
            right = np.full((257, 257), 30.0)
            with patch(
                "outshine.sources.esri_elevation.decode_elevation_nodes",
                side_effect=(left, right),
            ):
                detail = EsriElevation([west, east])
            elevations = Elevation(
                [coarse], detail=ElevationDetail([west, east], dem=detail)
            )
            longitudes = [-90, -60, -45, -1e-8, 0, 1e-8, 45, 90]
            heights, zooms = elevations.sample_with_zoom(40, longitudes)
            np.testing.assert_allclose(heights, [10, 26, 10, 28, 28, 28, 30, 10])
            np.testing.assert_array_equal(zooms, [0, 2, 0, 2, 2, 2, 2, 0])

    def test_esri_nodes_use_all_valid_inputs_on_a_four_tile_corner(self):
        tiles = {
            (2, 1, 1): np.full((2, 2), 100.0),
            (2, 2, 1): np.full((2, 2), np.nan),
            (2, 1, 2): np.full((2, 2), 104.0),
            (2, 2, 2): np.full((2, 2), 108.0),
        }
        stitched = reconcile_elevation_nodes(tiles)
        np.testing.assert_array_equal(
            [
                stitched[2, 1, 1][-1, -1],
                stitched[2, 1, 2][0, -1],
                stitched[2, 2, 1][-1, 0],
                stitched[2, 2, 2][0, 0],
            ],
            [104, 104, 104, 104],
        )

    def test_detail_blends_only_at_the_edge_of_retained_tiles(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            coarse = stored(root, np.full((2, 2), 10), name="coarse")
            west = stored(root, np.full((2, 2), 26), (2, 1, 1), "west")
            east = stored(root, np.full((2, 2), 30), (2, 2, 1), "east")
            missing = {"kind": "elevation", "tile": [2, 3, 1], "missing": True}
            detail = ElevationDetail([west, east, missing])
            elevation = Elevation([coarse], detail=detail)
            epsilon = 1e-9
            longitude = [
                -90 - epsilon,
                -90,
                -90 + 90 / 64,
                -45,
                0,
                45,
                90 - epsilon,
                90,
            ]
            height, zoom = elevation.sample_with_zoom(40, longitude)
            np.testing.assert_allclose(height, [10, 10, 18, 26, 28, 30, 10, 10])
            np.testing.assert_array_equal(zoom, [0, 0, 2, 2, 2, 2, 0, 0])
            np.testing.assert_allclose(
                elevation.sample(40, [-epsilon, epsilon]), [28, 28]
            )
            np.testing.assert_allclose(
                detail.coverage(longitude, 40), [0, 0, 0.5, 1, 1, 1, 0, 0],
                atol=1e-8,
            )

    def test_detail_preserves_coverage_when_no_parent_is_available(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            fine = stored(root, np.full((2, 2), 30), (2, 2, 1), "fine")
            elevation = Elevation([], detail=ElevationDetail([fine]))
            height, zoom = elevation.sample_with_zoom(
                40, [0.001, -1], allow_missing=True
            )
            np.testing.assert_allclose(height, [30, np.nan])
            np.testing.assert_array_equal(zoom, [2, -1])

    @unittest.skipUnless(
        importlib.util.find_spec("rasterio") and importlib.util.find_spec("pyproj"),
        "bathymetry extra required",
    )
    def test_projected_detail_converts_heights_and_feathers_to_coarse_terrain(self):
        from pyproj import Transformer

        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            surveys = Path(root) / "surveys"
            surveys.mkdir()

            def window(values, name):
                data = values.astype("<f4").tobytes()
                digest = hashlib.sha256(data).hexdigest()
                (surveys / digest).write_bytes(data)
                return {
                    "url": f"https://example.test/{name}.tif",
                    "sha256": digest,
                    "window": [0, 0, 10, 10],
                    "transform": [2, 0, 0, 0, -2, 20],
                    "crs": 3857,
                }

            values = np.tile(40.0 + np.arange(10), (10, 1))
            values[4:6, 6:8] = np.nan
            elevation = window(values, "elevation")
            geoid = window(np.full((10, 10), 20.0), "geoid")
            recipe = {
                "zoom": 15,
                "feather_m": 2,
                "elevation": elevation,
                "geoid": geoid,
            }
            with self.assertRaisesRegex(ValueError, "must match the capture source pins"):
                RasterElevationDetail(recipe, root, pins={})
            detail = RasterElevationDetail(
                recipe,
                root,
                pins={row["url"]: row["sha256"] for row in (elevation, geoid)},
            )
            coarse = stored(root, np.full((2, 2), 10), name="coarse")
            dem = Elevation([coarse], detail=detail)
            project = Transformer.from_crs(3857, 4326, always_xy=True)
            east = np.array([-1, 0, 0.5, 1.5, 4, 15, 21])
            longitude, latitude = project.transform(east, np.full_like(east, 11))
            height, zoom = dem.sample_with_zoom(latitude, longitude)
            np.testing.assert_allclose(
                height, [10, 10, 11.5625, 18.6484375, 21.5, 10, 10], atol=1e-7
            )
            np.testing.assert_array_equal(zoom, [0, 0, 0, 15, 15, 0, 0])

            corridor = shapely.transform(
                shapely.box(4, 10, 6, 12), project.transform, interleaved=False
            )
            longitude, latitude = project.transform([4, 9, 18], [11, 11, 11])
            unprotected = dem.sample(latitude, longitude)
            detail.protect_routes(corridor, margin_m=1.0, feather_m=2.0)
            protected, shoulder, outside = dem.sample(latitude, longitude)
            self.assertAlmostEqual(protected, 10.0)
            self.assertGreater(shoulder, protected)
            self.assertLess(shoulder, unprotected[1])
            self.assertAlmostEqual(outside, unprotected[2])

    @unittest.skipUnless(
        importlib.util.find_spec("rasterio") and importlib.util.find_spec("pyproj"),
        "bathymetry extra required",
    )
    def test_native_geographic_detail_uses_metres_for_edges_and_route_margins(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            surveys = Path(root) / "surveys"
            surveys.mkdir()
            data = np.full((10, 10), 40.0, dtype="<f4").tobytes()
            digest = hashlib.sha256(data).hexdigest()
            (surveys / digest).write_bytes(data)
            url = "https://example.test/geographic.tif"
            recipe = {
                "zoom": 13,
                "feather_m": 55.8,
                "elevation": {
                    "url": url,
                    "sha256": digest,
                    "window": [0, 0, 10, 10],
                    "transform": [0.001, 0, 35, 0, -0.001, 60],
                    "crs": 4326,
                },
            }
            detail = RasterElevationDetail(recipe, root, pins={url: digest})
            coarse = stored(root, np.full((2, 2), 10), name="coarse")
            dem = Elevation([coarse], detail=detail)
            np.testing.assert_allclose(detail.spacing, [111.4, 55.8], atol=0.1)
            longitude = [34.999, 35.0005, 35.002, 35.005, 35.0068, 35.008]
            unprotected = dem.sample(59.995, longitude)
            np.testing.assert_allclose(unprotected, [10, 25, 40, 40, 40, 40], atol=0.05)

            corridor = shapely.box(35.0048, 59.994, 35.0052, 59.996)
            detail.protect_routes(corridor, margin_m=60, feather_m=20)
            protected = dem.sample(59.995, longitude)
            np.testing.assert_allclose(protected[[2, 3, 5]], [40, 10, 40], atol=0.05)
            self.assertGreater(protected[4], 10)
            self.assertLess(protected[4], 40)

    def test_horizon_tile_runs_preserve_zoom_revisits_and_signed_cells(self):
        world = np.repeat([[0., 0.], [1., .5], [-.01, .5], [0., 0.]], 512, axis=0)
        zoom = np.full(len(world), 7)
        zoom[100:200] = 8
        self.assertEqual(_horizon_tiles(world, zoom), [(7, -2, 64), (7, 0, 0), (7, 128, 64), (8, 0, 0)])
        self.assertEqual(_horizon_tiles(world, 6), [(6, -1, 32), (6, 0, 0), (6, 64, 32)])
        self.assertEqual(_horizon_tiles(world[:0], 6), [])

    def test_horizon_pins_absent_tiles_and_replays_the_available_ancestor(self):
        lat, lon = np.array([40.0, 40.0]), np.array([-126.0, -58.0])
        world = np.column_stack(
            ((lon + 180) / 360, (1 - np.arcsinh(np.tan(np.deg2rad(lat))) / np.pi) / 2)
        )
        zoom = np.full(len(lat), 3)
        data = {
            "3/1/3.webp": webp(np.full((2, 2), 42)) + b"\n200\nimage/webp",
            "3/2/3.webp": b"\n404\n",
            "2/1/1.webp": b"\n404\n",
            "1/0/0.webp": webp(np.full((2, 2), 17)) + b"\n200\nimage/webp",
        }
        prefix = "https://tiles.mapterhorn.com/"
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            with patch(
                "outshine.sources.tiles.subprocess.check_output",
                side_effect=lambda args: data[args[-1].removeprefix(prefix)],
            ):
                heights, receipts = horizon_heights(lat, lon, world, zoom, root, None)
            pins = {row["url"]: row.get("sha256") for row in receipts}
            self.assertEqual(pins.keys(), {prefix + path for path in data})
            self.assertIsNone(pins[prefix + "3/2/3.webp"])
            self.assertIsNone(pins[prefix + "2/1/1.webp"])
            np.testing.assert_allclose(heights, [42, 17])
            with patch(
                "outshine.sources.tiles.subprocess.check_output",
                side_effect=AssertionError("offline horizon attempted fetch"),
            ):
                replay, _ = horizon_heights(lat, lon, world, zoom, root, pins)
            np.testing.assert_array_equal(replay, heights)

    def test_lossless_fractional_terrarium_and_owned_readonly_raster(self):
        expected = np.array(((-11500, -11499 - 1/256, -1/256), (1/256, 9499 + 255/256, 9500)))
        decoded = decode_terrarium(webp(expected))
        self.assertEqual(decoded.dtype, np.float32)
        np.testing.assert_array_equal(decoded, expected)
        with self.assertRaises(ValueError):
            decoded.setflags(write=True)

    def test_scene_rasters_share_values_but_still_verify_each_source(self):
        tile = (0, 0, 0)
        with tempfile.TemporaryDirectory() as root:
            old = stored(root, ((1, 2), (3, 4)))
            with shared_terrain_rasters():
                first = Elevation([old]).raster(tile)
                second = Elevation([old]).raster(tile)
                self.assertTrue(np.shares_memory(first, second))
                self.assertIsNot(first, second)
                self.assertFalse(second.flags.writeable)
                new = stored(root, ((5, 6), (7, 8)))
                with self.assertRaisesRegex(ValueError, "pinned source bytes changed"):
                    Elevation([old]).raster(tile)
                current = Elevation([new]).raster(tile)
                self.assertEqual(current[0, 0], 5)
                self.assertEqual(first[0, 0], 1)
            self.assertFalse(np.shares_memory(current, Elevation([new]).raster(tile)))

    def test_scene_rasters_evict_least_recently_used_samples(self):
        tile = (0, 0, 0)
        with tempfile.TemporaryDirectory() as root, shared_terrain_rasters():
            rows = [stored(root, ((i, 0), (0, 0)), name=str(i)) for i in range(17)]
            rasters = [Elevation([row]).raster(tile) for row in rows[:-1]]
            Elevation([rows[0]]).raster(tile)
            Elevation([rows[-1]]).raster(tile)
            self.assertTrue(np.shares_memory(rasters[0], Elevation([rows[0]]).raster(tile)))
            self.assertFalse(np.shares_memory(rasters[1], Elevation([rows[1]]).raster(tile)))

    def test_invalid_wire_container_alpha_lossy_and_earth_domain_refuse(self):
        valid = webp(((0, 10), (20, 30)))
        cases = (
            valid[:-1],
            valid + b"x",
            b"not webp",
            webp(((0, 1), (2, 3)), lossless=False),
            webp(((0, 1), (2, 3)), mode="RGBA"),
            webp(((10000, 0), (0, 0))),
        )
        for data in cases:
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                decode_terrarium(data)

    def test_bilinear_height_and_actual_finer_zoom_with_missing_child(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            coarse = stored(root, ((0, 10), (20, 30)))
            fine = stored(root, np.full((2, 2), 42), (1, 1, 1), "fine")
            missing = {"kind": "elevation", "tile": [2, 2, 2], "missing": True}
            elevation = Elevation([coarse, fine, missing])
            height, zoom = elevation.sample_with_zoom((0, 0), (0, -90))
            np.testing.assert_allclose(height, (42, 10), atol=1e-14)
            np.testing.assert_array_equal(zoom, (1, 0))
            values = Elevation([coarse]).sample(
                np.array(((0,), (66.51326044311186,))), np.array((0, 90))
            )
            np.testing.assert_allclose(values, ((15, 20), (5, 10)), atol=2e-14)

    def test_absence_and_changed_source_never_become_zero(self):
        with self.assertRaises(ValueError):
            Elevation([]).sample(0, 0)
        missing, zoom = Elevation([]).sample_with_zoom(0, 0, allow_missing=True)
        self.assertTrue(np.isnan(missing))
        self.assertEqual(zoom, -1)
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            record = stored(root, ((0, 10), (20, 30)))
            Path(record["path"]).write_bytes(b"changed")
            with self.assertRaises(ValueError):
                Elevation([record]).sample(0, 0)

    def test_retained_tile_supplies_exact_boundary_without_missing_interior(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            northwest = stored(root, ((10, 20), (30, 40)), (1, 0, 0), "northwest")
            elevation = Elevation([northwest])
            lat = np.array((0, 40, 0, -1e-6, 40))
            lon = np.array((-90, 0, 0, -90, 1e-6))
            height, zoom = elevation.sample_with_zoom(lat, lon, allow_missing=True)
            at_east = elevation.sample(40, -1e-6)
            np.testing.assert_allclose(height, (35, at_east, 40, np.nan, np.nan))
            np.testing.assert_array_equal(zoom, (1, 1, 1, -1, -1))

    def test_single_tile_broadcast_repeated_positions_and_empty_shape(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            fine = stored(root, ((100, 110), (120, 130)), (1, 1, 1))
            elevation = Elevation([fine])
            latitude = np.array(((0,), (-66.51326044311186,)))
            longitude = np.array((0, 90, 0, 90))
            height, zoom = elevation.sample_with_zoom(latitude, longitude)
            np.testing.assert_allclose(
                height, ((100, 105, 100, 105), (110, 115, 110, 115)), atol=3e-14
            )
            np.testing.assert_array_equal(zoom, np.ones((2, 4), dtype=np.int16))
            scalar, scalar_zoom = elevation.sample_with_zoom(0, 0)
            self.assertEqual(scalar.shape, ())
            self.assertEqual((float(scalar), int(scalar_zoom)), (100, 1))
            height, zoom = elevation.sample_with_zoom(np.empty((2, 0)), 0)
            self.assertEqual(height.shape, (2, 0))
            self.assertEqual(zoom.shape, (2, 0))

    def test_tile_boundaries_keep_missing_child_fallback_and_query_order(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            coarse = stored(root, np.full((2, 2), 13), name="coarse")
            northwest = stored(root, np.full((2, 2), 41), (1, 0, 0), "northwest")
            southeast = stored(root, np.full((2, 2), 44), (1, 1, 1), "southeast")
            elevation = Elevation([coarse, southeast, northwest])
            latitude = np.array((0.001, -0.001, 0.001, -0.001, 0, 0))
            longitude = np.array((-0.001, 0.001, 0.001, -0.001, 0, -0.001))
            height, zoom = elevation.sample_with_zoom(latitude, longitude)
            dx = 0.001 / 90
            dy = 2 * np.arcsinh(np.tan(np.deg2rad(0.001))) / np.pi
            near = (0.5 + dx) * (0.5 + dy)
            far = (0.5 - dx) * (0.5 - dy)
            corner = (41 * near + 44 * far) / (near + far)
            np.testing.assert_allclose(height, (corner, 85 - corner, 13, 13, 42.5, 13))
            np.testing.assert_array_equal(zoom, (1, 1, 0, 0, 1, 0))
            np.testing.assert_array_equal(
                elevation.sample(latitude[::-1], longitude[::-1]), height[::-1]
            )

    def test_batched_height_levels_keep_order_and_refresh_receipts(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            coarse = stored(root, np.full((2, 2), -5))
            tiles = [
                stored(root, np.full((2, 3), i), (4, i, 8), f"fine-{i}")
                for i in range(14)
            ]
            dem = Elevation([coarse, *tiles[:4]])
            cells = np.resize([3, 0, 13, 7, 15, 2, 1], (257, 257))
            longitude = (cells + .5) * 360 / 16 - 180
            latitude = np.rad2deg(np.arctan(np.sinh(-np.pi / 16)))
            for count in (4, 14):
                if count == 14:
                    for row in tiles[4:]:
                        dem.receipts[tuple(row["tile"])] = row
                height, zoom = dem.sample_with_zoom(latitude, longitude)
                np.testing.assert_array_equal(height, np.where(cells < count, cells, -5))
                np.testing.assert_array_equal(zoom, np.where(cells < count, 4, 0))

    def test_flat_grid_projects_each_latitude_run_once_including_irregular_edges(self):
        from outshine.sources import tiles

        latitude = np.repeat(np.linspace(-80., 80., 97), 61)
        latitude[179] = np.nextafter(latitude[179], 0.)
        latitude[-113:] = np.linspace(80., -80., 113)
        longitude = np.linspace(-179., 179., len(latitude))
        expected = np.column_stack(((longitude + 180) / 360, tiles._mercator_y(latitude)))
        with patch.object(tiles, "_mercator_y", wraps=tiles._mercator_y) as project:
            actual = mercator_samples(latitude, longitude)
        np.testing.assert_array_equal(actual, expected)
        project.assert_called_once()
        runs = 1 + np.count_nonzero(latitude[1:] != latitude[:-1])
        self.assertEqual(project.call_args.args[0].size, runs)

    def test_probe_rows_preserve_scattered_latitudes_and_partial_blocks(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            dem = Elevation([stored(root, np.arange(256).reshape(16, 16))])
            rng = np.random.default_rng(822)
            shape = (8195, 9)
            longitude = rng.uniform(-179, 179, shape)
            latitude = rng.uniform(-80, 80, shape)
            # Equal probe columns may diverge after the first row. Likewise
            # repeated row centres need not imply equal north/south probes.
            latitude[:, 1:3] = latitude[:, :1]
            latitude[0, 4] = latitude[0, 0]
            for rows in (latitude, np.repeat(latitude[::8], 8, axis=0)[:len(latitude)]):
                rows[301, -1] += 0.1
                actual = dem.sample_with_zoom(rows, longitude)
                reference = dem.sample_with_zoom(rows.ravel(), longitude.ravel())
                for field, flat in zip(actual, reference, strict=True):
                    np.testing.assert_array_equal(field, flat.reshape(shape), strict=True)

    def test_last_block_keeps_boundary_recovery_and_missing_counts(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            west = stored(root, ((4, 8), (4, 8)), (1, 0, 0))
            dem = Elevation([west])
            longitude = np.full(65_540, -45.)
            longitude[[0, -2]] = 1.
            longitude[-1] = 0.
            height, zoom = dem.sample_with_zoom(45., longitude, allow_missing=True)
            np.testing.assert_array_equal(height[[0, -2, -1]], [np.nan, np.nan, 8.])
            np.testing.assert_array_equal(zoom[[0, -2, -1]], [-1, -1, 1])
            with self.assertRaisesRegex(ValueError, "does not cover 2 requested samples"):
                dem.sample(45., longitude)

    def test_high_zoom_tiles_with_same_low_bits_keep_interleaved_samples(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            zoom = 22
            side = 1 << zoom
            x = np.array([side // 2 + 1024, side // 2, side // 2 + 1024, side // 2 + 1])
            tiles = [
                stored(root, np.full((2, 2), height), (zoom, int(cell), side // 2), str(height))
                for cell, height in zip(x[:2], (32, 65), strict=True)
            ]
            longitude = (x + 0.5) / side * 360 - 180
            height, levels = Elevation(tiles).sample_with_zoom(-180 / side, longitude, allow_missing=True)
            np.testing.assert_array_equal(height, [32, 65, 32, np.nan])
            np.testing.assert_array_equal(levels, [zoom, zoom, zoom, -1])

    def test_pixel_centres_form_one_bilinear_grid_across_four_tiles(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            ramp = np.array(((0, 10), (20, 30)))
            tiles = [
                stored(root, ramp + 20 * x + 40 * y, (1, x, y), f"dem-{x}-{y}")
                for x in (0, 1)
                for y in (0, 1)
            ]
            abscissa = np.array((1.2, 1.499999, 1.5, 1.500001, 1.8))
            ordinate = abscissa[::-1, None]
            longitude = (abscissa + 0.5) * 90 - 180
            latitude = np.rad2deg(
                np.arctan(np.sinh(np.pi * (1 - (ordinate + 0.5) / 2)))
            )
            z, zoom = Elevation(tiles).sample_with_zoom(latitude, longitude)
            np.testing.assert_allclose(z, 10 * abscissa + 20 * ordinate, atol=1e-12)
            np.testing.assert_array_equal(zoom, np.ones((5, 5)))

    def test_rectangular_raster_uses_each_neighbour_at_corners_and_sides(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            ramp = np.arange(4)[None, :] + 10 * np.arange(3)[:, None]
            tiles = [
                stored(root, ramp + 4 * x + 30 * y, (2, x, y), f"dem-{x}-{y}")
                for x in range(3) for y in range(3)
            ]
            x = np.array([4.1, 6., 7.9])
            y = np.array([3.1, 4.5, 5.9])[:, None]
            longitude = x * 360 / 16 - 180
            latitude = np.rad2deg(np.arctan(np.sinh(np.pi * (1 - 2 * y / 12))))
            heights = Elevation(tiles).sample(latitude, longitude)
            np.testing.assert_allclose(heights, x - 0.5 + 10 * (y - 0.5), atol=1e-12, rtol=0)

    def test_edge_taps_share_reads_and_ignore_mismatched_neighbours(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            centre = stored(root, np.full((3, 4), 10), (2, 1, 1), "centre")
            east = stored(root, np.full((3, 4), 30), (2, 2, 1), "east")
            south = stored(root, np.full((4, 4), 90), (2, 1, 2), "south")
            dem = Elevation([centre, east, south])
            # At the corner, both the mismatched southern grid and the
            # absent diagonal are excluded before normalizing the weights.
            pixels = np.array([[3.5, 2.5], [3.25, 1.25], [1.5, 2.25]])
            with patch.object(dem, "raster", wraps=dem.raster) as raster:
                values = dem._edge_heights((2, 1, 1), (3, 4), pixels, np.zeros(3))
            np.testing.assert_array_equal(values, (20, 15, 10))
            self.assertCountEqual(
                [call.args[0] for call in raster.call_args_list],
                [(2, 1, 1), (2, 2, 1), (2, 1, 2)],
            )

    def test_antimeridian_uses_the_opposite_tile_for_the_edge_taps(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            west = stored(root, ((10, 20), (10, 20)), (1, 0, 1), "west")
            east = stored(root, ((30, 40), (30, 40)), (1, 1, 1), "east")
            values = Elevation([west, east]).sample(-45, (179.99999, -179.99999))
            np.testing.assert_allclose(values, (25, 25), atol=4e-6)


class PlaceSourceTests(unittest.TestCase):
    def test_retained_bytes_no_automatic_network_refresh_and_pinned_hash(self):
        source = "vector", (1, 1, 1), "https://example.test/1/1/1.pbf"
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            with patch(
                "outshine.sources.tiles.subprocess.check_output",
                return_value=b"source\n200\napplication/vnd.mapbox-vector-tile",
            ) as network:
                first = acquire(source, root, fetch=True)
                self.assertEqual(network.call_count, 1)
            with patch("outshine.sources.tiles.subprocess.check_output") as network:
                second = acquire(source, root, fetch=True)
                network.assert_not_called()
            self.assertEqual(first["sha256"], second["sha256"])
            self.assertEqual(receipt_bytes(second), b"source")
            with self.assertRaises(ValueError):
                acquire(source, root, max_bytes=2)

    def test_explicit_404_and_failure_budget_leave_no_payload(self):
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            with patch(
                "outshine.sources.tiles.subprocess.check_output",
                return_value=b"absent\n404\ntext/plain",
            ):
                result = acquire(
                    ("elevation", (0, 0, 0), "https://example.test/dem"),
                    root,
                    fetch=True,
                )
                self.assertTrue(result["missing"])
                vector = ("vector", (0, 0, 0), "https://example.test/map")
                result = acquire(vector, root, fetch=True, optional=True)
                self.assertTrue(result["missing"])
                self.assertEqual(result["tile"], [0, 0, 0])
                with self.assertRaises(ValueError):
                    acquire(vector, root, fetch=True)
            with (
                patch(
                    "outshine.sources.tiles.subprocess.check_output",
                    return_value=b"long source\n200\napplication/vnd.mapbox-vector-tile",
                ),
                self.assertRaises(ValueError),
            ):
                acquire(
                    ("vector", (0, 0, 0), "https://example.test/map"),
                    root,
                    fetch=True,
                    max_bytes=2,
                )
            self.assertEqual(list(Path(root).rglob("*.pbf")), [])

    def test_empty_vector_tile_has_retained_bytes_and_decodes_as_no_layers(self):
        source = "vector", (14, 1, 1), "https://example.test/map"
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            with (
                patch(
                    "outshine.sources.tiles.subprocess.check_output",
                    return_value=b"\n200\ntext/html",
                ),
                self.assertRaises(ValueError),
            ):
                acquire(source, root, fetch=True)
            with patch(
                "outshine.sources.tiles.subprocess.check_output",
                return_value=b"\n200\napplication/vnd.mapbox-vector-tile",
            ):
                first = acquire(source, root, fetch=True)
            replay = acquire(source, root)
            self.assertEqual(replay["sha256"], first["sha256"])
            self.assertEqual(receipt_bytes(replay), b"")
            self.assertEqual(decode_vector(replay, layers=("landcover",)), {})

    def test_geography_retains_buffered_extent_and_source_windows_wrap(self):
        latitude, longitude = tile_geography(
            ((0, 0), (-4096, 0), (4096, 4096)), 4096, (1, 1, 1)
        )
        np.testing.assert_allclose(latitude, (0, 0, -85.0511287798066), atol=1e-13)
        np.testing.assert_allclose(longitude, (0, -180, -180), atol=1e-13)
        tiles = covering_tiles(0, 179.99, 5000, 10)
        self.assertIn(0, {tile[1] for tile in tiles})
        self.assertIn(1023, {tile[1] for tile in tiles})
        with self.assertRaises(ValueError):
            covering_tiles(0, 0, 500000, 22, max_tiles=2)

    @unittest.skipUnless(
        importlib.util.find_spec("mapbox_vector_tile"), "places extra required"
    )
    def test_vector_selection_keeps_feature_order_attributes_and_checked_bytes(self):
        import mapbox_vector_tile

        features = [
            {
                "id": 20 + i,
                "properties": {"keep": i != 1, "level": -4, "rise": 2.75, "note": "common"},
                "geometry": {"type": "LineString", "coordinates": [[i, 12], [8, 9]]},
            }
            for i in range(3)
        ]
        data = mapbox_vector_tile.encode({"name": "test", "features": features})
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "source.pbf"
            path.write_bytes(data)
            receipt = {"kind": "vector", "path": path, "sha256": hashlib.sha256(data).hexdigest()}
            original = decode_vector(receipt)
            self.assertEqual(decode_vector(receipt, layers=("test",)), original)
            selected = decode_vector(receipt, filters={"test": lambda tags: tags["keep"]})
            self.assertEqual(selected["test"]["features"], original["test"]["features"][::2])
            selector = AnyTag((("keep", frozenset({1})), ("level", frozenset({"common"}))))
            # Both "level" and "common" occur in the layer but never as a pair.
            self.assertEqual(decode_vector(receipt, filters={"test": selector}), selected)
            absent = AnyTag((("missing", frozenset({-4})), ("note", frozenset({"rare"}))))
            with patch.object(AnyTag, "__call__", side_effect=AssertionError("scanned empty selection")):
                result = decode_vector(receipt, filters={"test": absent})
            self.assertEqual(result["test"], original["test"] | {"features": []})
            self.assertEqual(decode_vector(receipt, filters={"test": lambda _: False})["test"]["features"], [])
            path.write_bytes(data + b"changed")
            with self.assertRaisesRegex(ValueError, "changed"):
                decode_vector(receipt, filters={"test": lambda _: False})

    @unittest.skipUnless(
        importlib.util.find_spec("mapbox_vector_tile"), "places extra required"
    )
    def test_selected_paths_keep_delta_cursor_holes_and_multipart_order(self):
        import mapbox_vector_tile

        geometries = [
            "MULTILINESTRING ((3 7, -8 4, 12 12), (-3 8, 5 6))",
            (
                "MULTIPOLYGON (((0 0, 12 0, 12 12, 0 12, 0 0), (1 1, 1 5, 5 5, 5 1, 1 1)), "
                "((20 0, 30 0, 20 10, 20 0)))"
            ),
            "MULTIPOINT ((5 7), (9 4))",
        ]
        features = [
            {"id": i + 1, "properties": {"part": i}, "geometry": geometry}
            for i, geometry in enumerate(geometries)
        ]
        data = mapbox_vector_tile.encode({"name": "test", "features": features})
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "source.pbf"
            path.write_bytes(data)
            receipt = {"kind": "vector", "path": path, "sha256": hashlib.sha256(data).hexdigest()}
            expected = decode_vector(receipt)
            self.assertEqual(len(expected["test"]["features"]), 3)
            self.assertEqual(decode_vector(receipt, layers=("test",)), expected)
            compact = decode_vector(receipt, layers=("test",), compact_paths=True)
            self.assertEqual(json.dumps(compact), json.dumps(expected))
            lines, polygons, _ = compact["test"]["features"]
            for path in (
                *lines["geometry"]["coordinates"],
                *polygons["geometry"]["coordinates"][0],
            ):
                self.assertIsInstance(path, tuple)
                self.assertTrue(all(isinstance(point, tuple) for point in path))

    @unittest.skipUnless(
        importlib.util.find_spec("mapbox_vector_tile"), "places extra required"
    )
    def test_mvt_decode_keeps_every_layer_properties_and_source_ids(self):
        import mapbox_vector_tile

        data = mapbox_vector_tile.encode(
            [
                {
                    "name": name,
                    "features": [
                        {
                            "id": index + 7,
                            "properties": {"class": name, "custom": "kept"},
                            "geometry": {"type": "Point", "coordinates": [12, 34]},
                        }
                    ],
                }
                for index, name in enumerate(
                    ("building", "landcover", "water", "transportation", "poi")
                )
            ],
            default_options={"y_coord_down": True},
        )
        with tempfile.TemporaryDirectory(prefix="outshine-tests.places.") as root:
            path = Path(root) / "source.pbf"
            path.write_bytes(data)
            receipt = {
                "kind": "vector",
                "path": str(path),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            result = decode_vector(receipt)
            self.assertEqual(
                decode_vector(receipt, layers=("water", "missing")),
                {"water": result["water"]},
            )
        self.assertEqual(
            set(result), {"building", "landcover", "water", "transportation", "poi"}
        )
        for index, name in enumerate(
            ("building", "landcover", "water", "transportation", "poi")
        ):
            feature = result[name]["features"][0]
            self.assertEqual(feature["id"], index + 7)
            self.assertEqual(feature["properties"], {"class": name, "custom": "kept"})
            self.assertEqual(feature["geometry"]["coordinates"], [12, 34])
