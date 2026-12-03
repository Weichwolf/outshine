import json
import lzma
from hashlib import sha256
from io import BytesIO
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
import shapely
from outshine.terrain.ground_surface import surface_elevations
from outshine.water.coastal_survey import (
    CoastalSurvey,
    SurveyedDepth,
    SurveyedSubstrate,
    geojson_feature_collection,
    survey_raster,
)
from outshine.water.shore_grade import CONTACT_TOLERANCE_M
from outshine.water.water_bed import bed_contact_height, inferred_beds
from outshine.water.water_surface import WaterBody
from shapely.geometry import mapping


class CoastalSurveyTest(TestCase):
    def setUp(self):
        self.source = SimpleNamespace(
            lon=-82.61, lat=27.84, metres=np.array([98460.0, 111138.0]), datum=0
        )
        self.key = "ocean", "42"

    def test_cover_classes_keep_sand_open_and_feather_mapped_edges(self):
        source = self.source
        regions = [shapely.box(-12, -10, -2, 10), shapely.box(2, -10, 12, 10)]
        features = []
        for geometry, cover in zip(
            regions,
            ("Continuous Seagrass", "Patchy (Discontinuous) Seagrass"),
            strict=True,
        ):
            geo = shapely.transform(
                geometry, lambda xy: xy / source.metres + [source.lon, source.lat]
            )
            features.append(
                {"geometry": mapping(geo), "properties": {"DESCRIPT": cover}}
            )
        recipe = {
            "vertical_datum": "NAVD88",
            "water_class": self.key[0],
            "source_id": self.key[1],
            "water_level_m": -0.082,
            "seagrass": {},
        }
        survey = CoastalSurvey(source, recipe, None)
        with patch(
            "outshine.water.coastal_survey.pinned_snapshot",
            return_value=json.dumps({"features": features}),
        ):
            density = survey.plant_cover(np.array([[-7, 0], [-2.5, 0], [0, 0], [7, 0]]))
        np.testing.assert_allclose(density[[0, 2, 3]], [0.58, 0, 0.17], atol=1e-10)
        self.assertTrue(0 < density[1] < 0.15)

    def test_live_meadow_classes_and_timestamp_independent_pin(self):
        source = self.source
        features = []
        for label, x in (("Live meadow", 0), ("Dead matte", 12)):
            region = shapely.box(x - 4, -4, x + 4, 4)
            geom = shapely.transform(
                region, lambda xy: xy / source.metres + [source.lon, source.lat]
            )
            features.append({"geometry": mapping(geom), "properties": {"class": label}})
        recipe = {
            "vertical_datum": "IGN78",
            "bed": {"vertical_datum": "IGN78"},
            "water_class": "ocean",
            "source_id": 42,
            "water_level_m": 0.02,
            "seagrass": {
                "class_field": "class",
                "class_fractions": {"Live meadow": 1},
                "dead_matte_classes": {"Dead matte": 1},
            },
        }
        document = {"type": "FeatureCollection", "features": features}
        earlier = json.dumps(document | {"timeStamp": "2022-01-01"}).encode()
        later = json.dumps(document | {"timeStamp": "2023-01-01"}).encode()
        self.assertEqual(geojson_feature_collection(earlier), geojson_feature_collection(later))
        with patch(
            "outshine.water.coastal_survey.pinned_snapshot", return_value=earlier
        ) as fetch:
            survey = CoastalSurvey(source, recipe, None)
            np.testing.assert_allclose(survey.plant_cover(np.array([[0, 0], [12, 0]])), [1, 0])
            probes = np.array([[0, 0], [12, 0], [15.4, 0], [17, 0]])
            matte = survey.dead_matte.sample(source, probes)
            np.testing.assert_allclose(matte[[0, 1, 3]], [0, 1, 0])
            self.assertTrue(0 < matte[2] < 0.2)
        self.assertEqual(fetch.call_count, 1)

    def test_archived_native_grid_reads_only_its_pinned_raster_member(self):
        asc = b"ncols 2\nnrows 2\nxllcenter 1\nyllcenter 3\ncellsize 1\nnodata_value -99999\n-3 -5\n-2 -99999\n"
        block = lzma.compress(
            b"previous member\n" + asc + b"later member\n",
            format=lzma.FORMAT_RAW,
            filters=[{"id": lzma.FILTER_LZMA2, "dict_size": 65536}],
        )
        interval = f"32-{31 + len(block)}"
        recipe = {
            "url": "https://example.test/survey.7z",
            "sha256": sha256(asc).hexdigest(),
            "crs": 2154,
            "lzma2_member": {
                "packed_offset": 32,
                "packed_size": len(block),
                "offset": len(b"previous member\n"),
                "size": len(asc),
                "dict_size": 65536,
            },
        }
        response = BytesIO(block)
        response.status = 206
        response.headers = {"Content-Range": f"bytes {interval}/5000"}
        with TemporaryDirectory() as cache, patch(
            "outshine.sources.tiles.urlopen", return_value=response
        ) as fetch:
            values, grid, crs = survey_raster(self.source, recipe, cache)
            cached, _, _ = survey_raster(self.source, recipe, cache)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(fetch.call_args.args[0].get_header("Range"), f"bytes={interval}")
        self.assertEqual(crs.to_epsg(), 2154)
        self.assertEqual(grid * (0.5, 0.5), (1, 4))
        np.testing.assert_array_equal(values, [[-3, -5], [-2, np.nan]])
        np.testing.assert_array_equal(cached, values)

    def test_measured_bed_shares_wet_contact_and_preserves_unmeasured_floor(self):
        extent = shapely.box(0, 0, 32, 32)
        level = -0.082
        body = WaterBody(extent, level, water_class=self.key[0], source_id=self.key[1])
        surveyed = SimpleNamespace(
            sample=lambda source, xy: (
                np.full(len(xy), 0.75),
                (xy[:, 0] < 20).astype(float),
            )
        )
        ((_, original),) = inferred_beds(self.source, (body,), extent)
        ((_, bed),) = inferred_beds(
            self.source, (body,), extent, surveyed={self.key: surveyed}
        )
        xy = np.array([[0, 16], [12, 16], [24, 16]])
        results = surface_elevations(bed, xy)
        np.testing.assert_allclose(
            results[:2], body.heights(self.source, xy[:2]) - [0, 0.75],
            atol=CONTACT_TOLERANCE_M, rtol=0,
        )
        self.assertAlmostEqual(results[2], surface_elevations(original, xy)[2])
        contact = bed_contact_height(
            self.source, (body,), extent, lambda points: np.full(len(points), np.nan),
            surveyed={self.key: surveyed},
        )
        np.testing.assert_allclose(contact(xy), results, atol=CONTACT_TOLERANCE_M, rtol=0)

    def test_attachment_uses_the_mapped_class_at_a_visual_blend_edge(self):
        from affine import Affine

        source = SimpleNamespace(lon=0, lat=0, metres=np.ones(2))
        grid = SurveyedSubstrate(
            np.array([[1, 53, 112, np.nan]]), Affine.translation(0, -0.5), 4326
        )
        points = np.array([[0.9, 0], [1.5, 0], [2.5, 0], [3.5, 0]])
        np.testing.assert_allclose(
            grid.sample(source, points, attachment=True), [0, 1, 0.38, 0]
        )
        self.assertAlmostEqual(grid.sample(source, points)[0], 0.4, places=6)

    def test_local_substrate_polygon_shares_attachment_and_material_coverage(self):
        source = SimpleNamespace(lon=0, lat=0, metres=np.full(2, 1000.0))
        reef = shapely.box(-0.01, -0.01, 0.01, 0.01)
        survey = CoastalSurvey(source, {
            "vertical_datum": "NAVD88",
            "water_level_m": 0,
            "water_class": "ocean",
            "source_id": 42,
            "substrate": {
                "geojson": {"features": [
                    {"geometry": mapping(reef), "properties": {"substrate": "reef"}}
                ]},
                "class_field": "substrate",
                "rock_classes": {"reef": 1},
            },
        }, None)
        probes = np.array([[0, 0], [9, 0], [11, 0]])
        substrate = survey.substrate
        np.testing.assert_array_equal(
            substrate.sample(source, probes, attachment=True), [1, 1, 0]
        )
        np.testing.assert_allclose(substrate.sample(source, probes), [1, 0.352, 0])

    def test_global_raster_fades_depth_in_metres(self):
        from rasterio.transform import from_origin

        source = self.source
        cell = 0.0001
        affine = from_origin(source.lon - cell / 2, source.lat + cell / 2, cell, cell)
        grid = SurveyedDepth(np.full((2, 2), -3), affine, 4326, 0.25)
        depth, weight = grid.sample(source, np.array([[0.0, 0.0], [-20.0, 0.0]]))
        np.testing.assert_allclose(depth, [3.25, 0])
        np.testing.assert_allclose(weight, [1, 0])

    def test_nzvd2016_bed_and_surface_share_one_height_reference(self):
        from affine import Affine

        recipe = {
            "vertical_datum": "NZVD2016",
            "bed": {"vertical_datum": "NZVD2016"},
            "water_class": self.key[0],
            "source_id": self.key[1],
            "water_level_m": 0.0,
        }
        affine = Affine(1, 0, self.source.lon - 0.5, 0, -1, self.source.lat + 0.5)
        with patch(
            "outshine.water.coastal_survey.survey_raster",
            return_value=(np.full((3, 3), -0.55), affine, 4326),
        ):
            survey = CoastalSurvey(self.source, recipe, None)
            depth, _ = survey.bottom.sample(self.source, np.array([[0.0, 0.0]]))
        np.testing.assert_allclose(depth, [0.55])
        with self.assertRaisesRegex(ValueError, "same datum"):
            CoastalSurvey(self.source, recipe | {"vertical_datum": "local_msl"}, None)

    def test_bed_extension_preserves_samples_and_feathers_past_raster(self):
        from rasterio.transform import from_origin

        metre = np.deg2rad(1) * 6378137
        source = SimpleNamespace(lon=0, lat=0, metres=np.full(2, metre))
        bed = SurveyedDepth(
            np.array([[-0.5, -0.6, np.nan, np.nan]]),
            from_origin(-0.5, 0.5, 1, 1),
            3857,
            0,
            edge_extension_m=4,
        )
        xy = np.column_stack((np.arange(6), np.zeros(6)))
        sample, influence = bed.sample(source, xy)
        np.testing.assert_allclose(sample, [0.5, 0.6, 0.6, 0.6, 0.6, 0.6])
        np.testing.assert_allclose(influence, [1, 1, 0.84375, 0.5, 0.15625, 0])
        np.testing.assert_array_equal(bed.contains(source, xy), [1, 1, 0, 0, 0, 0])

    def test_raster_classes_match_explicit_codes_before_filtering(self):
        from affine import Affine

        source = SimpleNamespace(lon=0, lat=0, metres=np.ones(2))
        grid = SurveyedSubstrate(
            np.array([[11, 15, 25, np.nan]]),
            Affine.translation(0, -0.5),
            4326,
            code_fractions={"15": 1.0},
        )
        cells = np.array([[0.5, 0], [1.5, 0], [2.5, 0], [3.5, 0]])
        np.testing.assert_array_equal(
            grid.sample(source, cells, attachment=True), [0, 1, 0, 0]
        )
        np.testing.assert_allclose(grid.sample(source, np.array([[1.0, 0]])), [0.5])

    def test_standalone_tiff_keeps_its_original_sampling_boundary(self):
        from rasterio.io import MemoryFile
        from rasterio.transform import from_origin

        source = self.source
        transform = from_origin(source.lon, source.lat, 0.00001, 0.00001)
        samples = np.arange(48, dtype="f4").reshape(6, 8)
        samples[0, 0] = -9999
        with MemoryFile() as archive:
            with archive.open(
                driver="GTiff",
                dtype="float32",
                count=1,
                width=8,
                height=6,
                crs="EPSG:4326",
                transform=transform,
                nodata=-9999,
            ) as raster:
                raster.write(samples, 1)
            payload = archive.read()
        with patch(
            "outshine.water.coastal_survey.pinned_snapshot", return_value=payload
        ):
            values, original_grid, _ = survey_raster(source, {}, None)
            with self.assertRaisesRegex(ValueError, "differs from the pinned CRS"):
                survey_raster(source, {"crs": 3857}, None)
        self.assertEqual(original_grid, transform)
        self.assertTrue(np.isnan(values[0, 0]))
        np.testing.assert_array_equal(values[1:, :], samples[1:, :])

    def test_archived_ascii_grid_uses_the_pinned_projection_and_native_cells(self):
        source = SimpleNamespace(lon=-115.0, lat=0.0006, metres=np.full(2, 111000))
        ascii_grid = (
            "ncols 3\nnrows 2\nxllcorner 499950\nyllcorner 0\n"
            "cellsize 50\nNODATA_value -9999\n101 102 103\n99 -9999 101\n"
        )
        with BytesIO() as buffer:
            with ZipFile(buffer, "w") as archive:
                archive.writestr("bed.asc", ascii_grid)
            payload = buffer.getvalue()
        with patch(
            "outshine.water.coastal_survey.pinned_snapshot", return_value=payload
        ):
            values, grid, crs = survey_raster(
                source, {"member": "bed.asc", "crs": 3400}, None
            )
        self.assertEqual(crs.to_epsg(), 3400)
        self.assertEqual((grid.a, grid.e), (50, -50))
        np.testing.assert_array_equal(
            values[np.isfinite(values)], [101, 102, 103, 99, 101]
        )

    def test_native_window_is_verified_and_replayed_from_retained_pixels(self):
        from rasterio.io import MemoryFile
        from rasterio.transform import from_origin

        source = self.source
        transform = from_origin(1200000, -4800000, 10, 10)
        samples = np.arange(20, dtype="<f4").reshape(4, 5)
        samples[2, 2] = -9999
        expected = samples[1:3, 1:4].copy()
        expected[1, 1] = np.nan
        window_transform = from_origin(1200010, -4800010, 10, 10)
        pin = {
            "url": "https://example.com/coast.tif",
            "sha256": sha256(expected.tobytes()).hexdigest(),
            "window": [1, 1, 3, 2],
            "transform": tuple(window_transform)[:6],
            "crs": 9473,
        }
        with TemporaryDirectory() as cache, MemoryFile() as archive:
            with archive.open(
                driver="GTiff",
                dtype="float32",
                count=1,
                width=5,
                height=4,
                crs="EPSG:9473",
                transform=transform,
                nodata=-9999,
            ) as raster:
                raster.write(samples, 1)
            with patch("rasterio.open", side_effect=lambda _: archive.open()) as remote:
                values, grid, crs = survey_raster(source, pin, cache)
                replay, _, _ = survey_raster(source, pin, cache)
                remote.assert_called_once_with("/vsicurl/https://example.com/coast.tif")
            self.assertEqual(grid, window_transform)
            self.assertEqual(crs.to_epsg(), 9473)
            np.testing.assert_array_equal(values, expected)
            np.testing.assert_array_equal(replay, expected)
            with (
                patch("rasterio.open", side_effect=lambda _: archive.open()),
                self.assertRaisesRegex(ValueError, "grid changed"),
            ):
                survey_raster(
                    source,
                    pin | {"sha256": "0" * 64, "transform": tuple(transform)[:6]},
                    cache,
                )

    def test_habitat_placement_uses_only_supported_submerged_depth_and_mapped_rock(
        self,
    ):
        source = self.source
        rocky = shapely.box(-6, -6, 6, 6)
        geometry = shapely.transform(
            rocky, lambda xy: xy / source.metres + [source.lon, source.lat]
        )
        payload = json.dumps(
            {"features": [{"geometry": mapping(geometry), "properties": {"BED": "LP"}}]}
        )
        recipe = {
            "vertical_datum": "local_msl",
            "water_class": self.key[0],
            "source_id": self.key[1],
            "water_level_m": 0,
            "bed": {"vertical_datum": "local_msl"},
            "substrate": {"class_field": "BED", "rock_classes": {"LP": 1.0}},
            "kelp": {"placement": "habitat"},
        }
        survey = CoastalSurvey(source, recipe, None)
        survey.__dict__["bottom"] = SimpleNamespace(
            sample=lambda source, xy: (np.array([3, 0, 4]), np.ones(3)),
            contains=lambda source, xy: np.array([True, True, False]),
        )
        points = np.array([[0.0, 0], [5.8, 0], [6.2, 0]])
        with patch(
            "outshine.water.coastal_survey.pinned_snapshot", return_value=payload
        ):
            eligible = survey.kelp_eligible(points)
            attachment = survey.substrate.sample(source, points, attachment=True)
            feathered = survey.substrate.sample(source, points)
        np.testing.assert_array_equal(eligible, [True, False, False])
        np.testing.assert_array_equal(attachment, [1, 1, 0])
        self.assertTrue(0 < feathered[1] < 0.1)
        with self.assertRaisesRegex(ValueError, "same datum"):
            CoastalSurvey(source, recipe | {"bed": {}}, None)
