import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import shapely
from outshine.geometry.geodesy import LocalMetricFrame, metres_at
from outshine.sources.elevation import Elevation, dem_longitude
from outshine.terrain.natural_substrate import NaturalSubstrate
from outshine.terrain.site import (
    sample_grade,
    sample_shelter,
    sample_site,
    site_and_grade,
)
from outshine.vegetation.open_ground import OpenGroundHabitat
from outshine.vegetation.woodland_habitat import WoodlandHabitat, woodland_establishment
from outshine.weather.climate_normals import (
    CLIMATE_NORMALS_PATH,
    MONTH_DAYS,
    SURFACE_HEIGHT_PATH,
    TEMPERATURE_LAPSE_C_M,
    climate_normals,
    soil_water_balance,
)


class ClimateNormalsTests(unittest.TestCase):
    def test_root_blocks_preserve_monthly_reductions_across_cell_and_season_boundaries(self):
        normals = climate_normals()
        rng = np.random.default_rng(3491)
        count = 3 * 4096 + 1
        latitude = rng.uniform(-89, 89, count)
        longitude = rng.uniform(179, 181, count)
        # The first block shares four corners, but has distinct interpolation weights.
        latitude[:4096] = rng.uniform(0.1, 0.4, 4096)
        longitude[:4096] = rng.uniform(179.5, 179.9, 4096)
        capacity = rng.uniform(25, 300, count)
        elevation = rng.uniform(0, 4500, count)
        runon = rng.uniform(0, 2, count)
        for month in (1.0, 7.5):
            expected = normals._root_batch(month, latitude, longitude, capacity, elevation, 1, 1, runon)
            actual = normals.root_zone(
                latitude, longitude, month, capacity_mm=capacity, elevation_m=elevation, runon_mm_day=runon,
            )
            np.testing.assert_array_equal(actual.water, expected.water)
            np.testing.assert_array_equal(actual[:2], expected[:2])
            np.testing.assert_array_equal(actual[3:], expected[3:])

    def test_crest_drainage_limits_supply_once_and_preserves_dry_openings(self):
        source = SimpleNamespace(lat=45., lon=0., metres=metres_at(45.), datum=500.)
        xy = np.zeros((1, 2))
        infiltration = []

        def observe(supply, *, light=1., steepness=0., cold=False):
            def sample(lat, lon, month, **kwargs):
                infiltration.append(kwargs["infiltration"][0])
                return SimpleNamespace(
                    warmest_temperature=-6 if cold else 20,
                    seasonal_temperature=14, growing_temperature=16,
                    water=SimpleNamespace(
                        annual_supply=supply, seasonal_supply=0.3, growing_use_mm=240,
                    ),
                )

            def crest(points):
                radius = np.linalg.norm(points, axis=1)
                return steepness * points[:, 0] - np.minimum(6, (radius / 28)**2)

            return OpenGroundHabitat(
                source, crest, shapely.Polygon(), 2083, 7, SimpleNamespace(root_zone=sample),
                canopy_light=lambda points: np.full(len(points), light),
            ).sample(xy)

        moist = observe(0.5)
        self.assertLess(infiltration[0], 0.8)
        self.assertGreater(moist.turf[0], 0.7)
        self.assertGreater(moist.abundance[0], 0.15)
        self.assertGreater(moist.straw[0], 0.2)
        for sparse in (
            observe(0.15), observe(1., light=0.04), observe(1., steepness=1.25),
            observe(1., cold=True),
        ):
            self.assertEqual(sparse.turf[0], 0.)

    def test_substrate_separates_flat_soil_loose_fragments_steep_rock_and_missing_dem(self):
        latitude = np.arange(43., 47.)
        longitude = np.full(4, 180.0)
        east = metres_at(latitude)[0]
        probes = []
        grades = np.array([0.0, 0.57, 1.75, 0.0])

        def heights(lat, lon, *, allow_missing):
            probes.append(lat.shape)
            row = np.rint(lat - latitude[0]).astype(int)
            x = (lon % 360 - 180) * east[row]
            values = 750 + grades[row] * x
            values[row == 3] = np.nan
            return values, None

        model = NaturalSubstrate(SimpleNamespace(sample_with_zoom=heights), 2083)
        sample = model.sample(latitude, longitude)
        self.assertEqual(probes, [(4, 5), (1, 4)])
        probes.clear()
        np.testing.assert_array_equal(model.sample(latitude[:1], longitude[:1]), 0)
        self.assertEqual(probes, [(1, 5)])
        np.testing.assert_array_equal(sample, model.sample(latitude, longitude - 360))
        np.testing.assert_array_equal(sample[[0, 3]], 0)
        self.assertGreater(sample[1, 1], sample[1, 0])
        np.testing.assert_array_equal(sample[2], [1, 0])
        self.assertTrue((sample.sum(axis=1) <= 1).all())

    def test_substrate_probes_only_where_accumulation_can_change_the_mix(self):
        lat = np.arange(6.)
        grade = np.array([.10, .14, .15, .15, 1.19, 1.21])
        inputs = lat, lat, np.zeros_like(lat), grade, np.array([0., 0., 0., -2.5, 0., 0.])
        terrain = Elevation([])
        model = NaturalSubstrate(terrain, 17)
        with (
            patch("outshine.terrain.natural_substrate.earth_pattern", return_value=np.full(6, .5)),
            patch("outshine.terrain.natural_substrate.sample_shelter") as shelter,
        ):
            for depth in (0., 5., 10.):
                shelter.side_effect = lambda dem, y, x, z, reach, d=depth: np.full_like(z, d)
                # Detail providers need the whole batch for blending.
                terrain.detail = object()
                expected = model._fractions(*inputs)
                np.testing.assert_array_equal(shelter.call_args.args[1], lat)
                terrain.detail = None
                actual = model._fractions(*inputs)
                np.testing.assert_array_equal(shelter.call_args.args[1], lat[2:5])
                np.testing.assert_array_equal(actual, expected, strict=True)

    def test_staged_slope_and_shelter_match_joint_probes_at_tile_edges(self):
        latitude = np.array([0.0, 69.0, -58.0, 85.0511, -85.0511])
        longitude = np.array([179.9999, -179.9999, 10., 20., 30.])

        def heights(lat, lon):
            return np.where(lon < -179.999, np.nan, 50 * np.sin(lat) + np.cos(lon))

        site = sample_site(heights, latitude, longitude, 22., landform_m=95.)
        height, grade, hollow = sample_grade(heights, latitude, longitude, 22.)
        shelter = sample_shelter(heights, latitude, longitude, height, 95.)
        np.testing.assert_array_equal(height, site.height)
        np.testing.assert_array_equal(grade, site.grade)
        np.testing.assert_array_equal(hollow, site.hollow_m)
        np.testing.assert_array_equal(shelter, site.shelter_m)

    def test_shared_site_matches_separate_probes_across_dateline_and_polar_limit(self):
        lat = np.array([0., 69., -58., 85.0511, -85.0511])
        lon = np.array([179.9999, -179.9999, 10., 20., 30.])

        def height(y, x):
            return np.where(x < -179.999, np.nan, 50 * np.sin(y) + np.cos(x))

        site, grade = site_and_grade(height, lat, lon, 140., 380., 22.)
        expected = sample_site(height, lat, lon, 140., landform_m=380.) + sample_grade(height, lat, lon, 22.)
        for a, b in zip(site + grade, expected, strict=True):
            np.testing.assert_array_equal(a, b, strict=True)

    def test_shared_elevation_preserves_woodland_on_rolling_and_steep_ground(self):
        x, y = np.indices((256, 256))
        heights = (300. + 240. * np.sin(x / 8.) + 100. * np.cos(y / 16.)).astype(np.float32)

        def terrain():
            dem = Elevation([])
            tile = (12, 2048, 2047)
            dem.receipts[tile] = {}
            dem._rasters[tile] = heights
            return dem

        dem = terrain()
        lat, lon = np.meshgrid(np.linspace(.01, .08, 65), np.linspace(.02, .06, 64))
        shared = NaturalSubstrate(dem, 17)
        separate = NaturalSubstrate(terrain(), 17)
        expected = WoodlandHabitat(dem, climate_normals(), 17, substrate=separate).sample(lat, lon)
        dem.sample_with_zoom = Mock(wraps=dem.sample_with_zoom)
        actual = WoodlandHabitat(dem, climate_normals(), 17, substrate=shared).sample(lat, lon)
        self.assertEqual([call.args[0].shape[1] for call in dem.sample_with_zoom.call_args_list], [13, 4])
        self.assertGreater(np.ptp(expected.score), 0.)
        for a, b in zip(actual, expected, strict=True):
            np.testing.assert_array_equal(a, b, strict=True)

    def test_open_ground_shares_only_compatible_absolute_and_local_probes(self):
        def terrain():
            dem = Elevation([])

            def heights(lat, lon, *, allow_missing):
                z = 421. + 46. * np.sin(np.deg2rad(lat * 27000)) + 14. * np.cos(np.deg2rad(lon * 60000))
                return z, None

            dem.sample_with_zoom = Mock(side_effect=heights)
            return dem

        xy = np.random.default_rng(17).uniform(-150, 150, (4100, 2))
        for lat, lon, shared in ((47., -112., True), (0., 0., False), (-27., 179.999, False)):
            frame = LocalMetricFrame(lat, lon, 529.123456789, tuple(metres_at(lat)))
            dem = terrain()

            def sample(substrate, frame=frame, dem=dem):
                return OpenGroundHabitat(
                    frame, None, shapely.Polygon(), 17, 7, substrate=NaturalSubstrate(substrate, 17),
                    field_elevation=dem,
                ).sample(xy)

            expected = sample(terrain())
            dem.sample_with_zoom.reset_mock()
            actual = sample(dem)
            widths = [call.args[0].shape[1] for call in dem.sample_with_zoom.call_args_list]
            self.assertEqual(widths, [13, 4] if shared else [9, 5, 4])
            self.assertGreater(np.ptp(actual.minerals), 0.)
            for a, b in zip(actual, expected, strict=True):
                np.testing.assert_array_equal(a, b, strict=True)

    def test_woodland_keeps_detail_provider_probe_groups_separate(self):
        widths = []

        def blend(world, heights, zoom):
            widths.append(len(world))
            heights[:] = 10.

        elevation = Elevation([], detail=SimpleNamespace(blend=blend))
        substrate = NaturalSubstrate(elevation, 17)
        woodland = WoodlandHabitat(elevation, climate_normals(), 17, substrate=substrate)
        woodland.sample(np.zeros(4), np.zeros(4))
        self.assertEqual(widths, [4 * 9, 4 * 5])

    def test_large_probe_batches_keep_wrapped_and_clipped_coordinates(self):
        latitude = np.resize([85.0511, -85.0511, 41.7, -2.], 2048)
        longitude = np.resize([-179.99999, 179.99999, -180., 360., 0.], 2048)
        calls = []

        def heights(lat, lon):
            calls.append((lat, lon))
            return lat + lon

        sample_site(heights, latitude, longitude, 7., landform_m=76.)
        expected = calls.pop()
        for i in range(0, len(latitude), 512):
            sample_site(heights, latitude[i:i + 512], longitude[i:i + 512], 7., landform_m=76.)
        for axis in range(2):
            np.testing.assert_array_equal(np.vstack([pair[axis] for pair in calls]), expected[axis])

    def test_parallel_runs_preserve_irregular_tail_and_mercator_limits(self):
        latitude = np.repeat([42.0, 42.001, 85.0511, -85.0511], [180, 87, 457, 621])
        latitude = np.r_[latitude, np.linspace(-70, 70, 322)]
        longitude = np.linspace(179.998, 180.002, len(latitude))

        def heights(lat, lon):
            return lat + lon

        for lon in (longitude, longitude - 180):
            full = sample_site(heights, latitude, lon, 7., landform_m=76.)
            chunks = [
                sample_site(heights, latitude[i:i + 500], lon[i:i + 500], 7., landform_m=76.)
                for i in range(0, len(latitude), 500)
            ]
            for actual, parts in zip(full, zip(*chunks, strict=True), strict=True):
                np.testing.assert_array_equal(actual, np.concatenate(parts))

    def test_site_slope_uses_metres_and_retains_the_derivative_at_a_dem_edge(self):
        latitude = np.array([0.0, 69.0, -58.0, 85.0511, -85.0511])
        longitude = np.full(latitude.shape, 180.0)
        east, north = metres_at(latitude)

        def heights(lat, lon):
            x = ((lon - longitude[:, None] + 180) % 360 - 180) * east[:, None]
            y = (lat - latitude[:, None]) * north[:, None]
            return np.where(x < -0.5, np.nan, 400 + 0.31 * x - 0.24 * y)

        site = sample_site(heights, latitude, longitude, 7.0)
        np.testing.assert_allclose(site.height, 400, atol=1e-8)
        np.testing.assert_allclose(site.grade, np.hypot(0.31, 0.24), atol=1e-8)
        np.testing.assert_allclose(site.solar_exposure, -0.8 * np.sin(np.deg2rad(latitude)), atol=1e-8)

    def test_ground_probes_retain_local_rounding_and_date_line_wrapping(self):
        rng = np.random.default_rng(728)
        for lat, lon in ((47., -112.), (-51., 90.), (0., 0.), (1e-6, -1e-6), (19., 179.99)):
            source = LocalMetricFrame(lat, lon, 32., tuple(metres_at(lat)))
            latitude = lat + rng.uniform(-.04, .04, (1025, 9))
            longitude = (lon + rng.uniform(-.04, .04, latitude.shape) + 180) % 360 - 180
            xy = source.metric(longitude.ravel(), latitude.ravel())
            x, y = (xy / source.metres + [lon, lat]).T

            sample = Mock(side_effect=lambda lat, lon, *, allow_missing: (lat, None))
            dem = SimpleNamespace(sample_with_zoom=sample)
            habitat = OpenGroundHabitat(source, None, shapely.Polygon(), 7, 6, field_elevation=dem)
            result = habitat._probe_heights(latitude, longitude)
            self.assertEqual(sample.call_args.kwargs, {"allow_missing": True})
            probe_lat, probe_lon = sample.call_args.args
            np.testing.assert_array_equal(probe_lat, y.reshape(latitude.shape))
            np.testing.assert_array_equal(probe_lon, dem_longitude(x).reshape(latitude.shape))
            np.testing.assert_array_equal(result, y.reshape(latitude.shape) - source.datum)

    def test_ground_cover_is_consistent_across_overlapping_frames_and_the_dateline(self):
        latitude = np.full(17, 64.0)
        longitude = 180 + np.linspace(-0.0007, 0.0007, len(latitude))
        longitude = (longitude + 180) % 360 - 180
        samples = []
        for lat, lon, datum in ((63.9, 179.98, 12), (64.1, -179.99, 34)):
            frame = LocalMetricFrame(lat, lon, datum, tuple(metres_at(lat)))

            def height(xy, frame=frame):
                x, y = (xy / frame.metres + [frame.lon, frame.lat]).T
                east = (x % 360 - 180) * metres_at(64)[0]
                return 120 - frame.datum + 0.51 * east + 0.12 * (y - 64) * metres_at(64)[1]

            habitat = OpenGroundHabitat(frame, height, shapely.Polygon(), 2083, 7)
            samples.append(habitat.sample(frame.metric(longitude, latitude)))
        a, b = samples
        for key in ('abundance', 'turf', 'straw', 'herbs'):
            np.testing.assert_allclose(getattr(a, key), getattr(b, key), atol=1e-8)
        np.testing.assert_allclose(a.elevation + 12, b.elevation + 34, atol=1e-8)
        self.assertGreater(np.ptp(a.turf), 0.01)
        # The middle sample is exactly on the date line. Query the two sides
        # at a centimetre scale to catch wrapping discontinuities.
        lon = np.array([180 - 1e-7, -180 + 1e-7])
        boundary = habitat.sample(frame.metric(lon, np.full(2, 64.0)))
        self.assertAlmostEqual(*boundary.turf, delta=0.001)
        self.assertAlmostEqual(*boundary.straw, delta=0.001)

    def test_bundled_weather_grid_matches_its_receipt(self):
        receipt = json.loads(CLIMATE_NORMALS_PATH.with_suffix(".json").read_bytes())
        normals = climate_normals()
        self.assertEqual(normals.receipt["sha256"], receipt["sha256"])
        self.assertEqual(normals.receipt["url"], receipt["source"])
        surface = json.loads(SURFACE_HEIGHT_PATH.with_suffix(".json").read_bytes())
        self.assertEqual(normals.surface_receipt["sha256"], surface["sha256"])
        self.assertEqual(normals.surface_receipt["url"], surface["source"])

    def test_weather_lapse_uses_native_reference_elevation(self):
        normals = climate_normals()
        # The native weather node is near the modeled height NASA POWER reports.
        latitude, longitude = 39.0, -120.0
        reference_height = normals.temperature_offset(latitude, longitude, 0) / TEMPERATURE_LAPSE_C_M
        self.assertGreater(reference_height, 1850)
        self.assertLess(reference_height, 1980)
        plain = normals.root_zone(latitude, longitude, 7.5, capacity_mm=125)
        high = normals.root_zone(latitude, longitude, 7.5, capacity_mm=125, elevation_m=reference_height + 1000)
        self.assertAlmostEqual(plain.seasonal_temperature - high.seasonal_temperature, 5.5)
        self.assertAlmostEqual(plain.warmest_temperature - high.warmest_temperature, 5.5)
        self.assertLess(high.thermal_days, plain.thermal_days)

    def test_recharged_montane_ground_can_support_woodland_while_dry_lowland_stays_open(self):
        def stand(latitude, longitude, metres):
            dem = SimpleNamespace(
                sample_with_zoom=lambda lat, lon, **_: (np.full(lat.shape, metres), None),
            )
            habitat = WoodlandHabitat(dem, climate_normals(), 2083)
            window = np.linspace(-0.015, 0.015, 31)
            lon, lat = np.meshgrid(longitude + window, latitude + window)
            sampled = habitat.sample(lat, lon)
            return woodland_establishment(sampled.score), sampled.conifer_share

        montane, needles = stand(39.1968, -119.9337, 2350)
        arid, _ = stand(31.54896, -9.37686, 362)
        alpine, _ = stand(39.1968, -119.9337, 4050)
        self.assertGreater((montane > 0.05).mean(), 0.35)
        self.assertGreater(needles.mean(), 0.75)
        np.testing.assert_array_equal(arid, 0)
        np.testing.assert_array_equal(alpine, 0)

    def test_weather_distinguishes_dry_and_humid_terrain_at_the_same_latitude(self):
        def ground(longitude):
            source = SimpleNamespace(
                lat=35.5, lon=longitude, datum=600, metres=np.array([90_000, 111_000]),
            )
            return OpenGroundHabitat(
                source, lambda xy: np.zeros(len(xy)), shapely.Polygon(), 7, 5.5, climate_normals(),
            ).sample(np.zeros((1, 2)))

        humid, dry = ground(-83.8), ground(-106.2)
        self.assertGreater(humid.abundance[0] - dry.abundance[0], 0.25)
        self.assertGreater(humid.turf[0], dry.turf[0])
        self.assertLess(humid.straw[0], dry.straw[0])

    def test_curing_does_not_move_plant_roots(self):
        source = SimpleNamespace(
            lat=35.6067, lon=-83.7791, datum=584, metres=np.array([90_000, 111_000]),
        )
        dormant, growing = [
            OpenGroundHabitat(
                source, lambda xy: np.zeros(len(xy)), shapely.Polygon(), 7, month, climate_normals(),
            ).sample(np.zeros((1, 2)))
            for month in (1.5, 5.5)
        ]
        np.testing.assert_array_equal(dormant.abundance, growing.abundance)
        np.testing.assert_array_equal(dormant.turf, growing.turf)
        np.testing.assert_array_equal(dormant.tall_grass, growing.tall_grass)
        self.assertGreater(dormant.straw[0] - growing.straw[0], 0.3)

    def test_tall_grass_uses_recurring_growth_and_canopy_light(self):
        source = SimpleNamespace(
            lat=12.0, lon=-9.0, datum=950, metres=np.array([108_000, 111_000]),
        )
        xy = np.zeros((1, 2))

        def sample(elevation, openness, month):
            height = lambda points: np.full(len(points), elevation - source.datum)
            return OpenGroundHabitat(
                source, height, shapely.Polygon(), 7, month, climate_normals(),
                canopy_light=lambda points: np.full(len(points), openness),
            ).sample(xy)

        growing, dormant = (sample(source.datum, 0.96, month) for month in (8.5, 2.5))
        self.assertGreater(growing.tall_grass[0], 0.35)
        np.testing.assert_array_equal(growing.tall_grass, dormant.tall_grass)
        self.assertEqual(sample(source.datum, 0.18, 8.5).tall_grass[0], 0)
        self.assertEqual(sample(3400, 0.96, 8.5).tall_grass[0], 0)

    def test_montane_ground_cover_uses_the_growing_season_temperature(self):
        def sample(elevation, heat):
            source = SimpleNamespace(
                lat=40., lon=-107., datum=elevation, metres=np.array([85_000., 111_132.]),
            )
            climate = SimpleNamespace(root_zone=lambda *_, **__: SimpleNamespace(
                warmest_temperature=np.array([heat]),
                seasonal_temperature=np.array([heat]),
                growing_temperature=np.array([heat]),
                water=SimpleNamespace(annual_supply=0.42, seasonal_supply=0.2, growing_use_mm=220),
            ))
            return OpenGroundHabitat(
                source, lambda xy: np.zeros(len(xy)), shapely.Polygon(), 7, 7, climate,
            ).sample(np.zeros((1, 2)))

        foothill, montane, cold = (sample(elevation, heat) for elevation, heat in (
            (1200, 20), (2400, 20), (2400, -5),
        ))
        np.testing.assert_array_equal(montane.turf, foothill.turf)
        self.assertGreater(montane.turf[0], 0.15)
        self.assertLess(cold.turf[0], 0.05 * montane.turf[0])

    def test_dateline_and_calendar_boundary_are_continuous(self):
        normals = climate_normals()
        latitude = np.array((-35, 37, 65))
        west = normals.root_zone(latitude, -180 + 1e-5, 1.0, capacity_mm=45)
        east = normals.root_zone(latitude, 180 - 1e-5, 13.0, capacity_mm=45)
        np.testing.assert_allclose(west[:2], east[:2], atol=1e-3)
        np.testing.assert_allclose(west.water, east.water, atol=1e-2)

    def test_seasonal_root_zone_distinguishes_equal_annual_precipitation(self):
        temperature = np.array([-4., -3., 0., 7., 12., 17., 19., 18., 14., 8., 2., -2.])
        demand = np.array([0., 0., 10., 36., 68., 96., 102., 92., 66., 41., 10., 0.])
        rain = np.array([30., 30., 30., 30., 60., 100., 100., 70., 40., 30., 30., 30.])
        winter_rain = np.roll(rain, 6, axis=0)
        wet, dry = (
            soil_water_balance(precipitation / MONTH_DAYS, demand / MONTH_DAYS, temperature, 125, 7.5)
            for precipitation in (rain, winter_rain)
        )
        self.assertGreater(dry.deficit_mm - wet.deficit_mm, 80.0)
        self.assertGreater(dry.deficit_fraction, wet.deficit_fraction)
        rolled = soil_water_balance(
            np.roll(rain, 6, axis=0) / MONTH_DAYS, np.roll(demand, 6, axis=0) / MONTH_DAYS,
            np.roll(temperature, 6, axis=0), 125, 1.5,
        )
        np.testing.assert_allclose(rolled, wet)

    def test_deep_soil_stores_water_for_a_later_dry_month(self):
        rain = np.repeat(0.5, 12)
        rain[3:5] = 7
        demand = np.full(12, 3.0)
        temperature = np.full(12, 17.0)
        shallow, deep = (
            soil_water_balance(rain, demand, temperature, capacity, 6.5)
            for capacity in (40, 130)
        )
        self.assertGreater(deep.seasonal_supply, shallow.seasonal_supply + 0.3)
        self.assertGreater(deep.annual_supply, shallow.annual_supply)
        self.assertLess(deep.deficit_mm, shallow.deficit_mm)

    def test_bank_moisture_uses_the_nearest_inland_water_across_patches(self):
        source = SimpleNamespace(lat=31.47, lon=-9.62, datum=0, metres=metres_at(31.47))
        left = shapely.box(-100, -100, 0, 100)
        right = shapely.box(100, -100, 200, 100)
        water = shapely.MultiPolygon([left, right])
        samples = np.array([[3., 0.], [34., 0.], [50., 0.], [97., 0.]])

        def turf(inland):
            habitat = OpenGroundHabitat(
                source, lambda xy: np.zeros(len(xy)), water, 112, 9.5, climate_normals(),
                inland_water=inland,
            )
            return habitat.sample(samples).turf

        dry = turf(shapely.Polygon())
        combined = turf(water)
        np.testing.assert_array_equal(combined[1:3], dry[1:3])
        self.assertEqual(combined[0], turf(left)[0])
        self.assertEqual(combined[3], turf(right)[3])
        self.assertGreater(combined[3], dry[3])

    def test_coastal_water_excludes_land_plants_without_adding_fresh_water(self):
        metres = np.array([90_000., 111_132.])
        source = SimpleNamespace(lat=31.47, lon=-9.62, datum=0, metres=metres)
        shore = shapely.box(-100, -100, 0, 100)
        land_and_water = np.array([[3., 0.], [-3., 0.]])
        empty = shapely.Polygon()
        samples = [
            OpenGroundHabitat(
                source, lambda xy: np.zeros(len(xy)), sea, 112, 9.5, climate_normals(),
                inland_water=fresh,
            ).sample(land_and_water)
            for sea, fresh in ((empty, empty), (shore, empty), (shore, shore))
        ]
        inland, coast, lake = samples
        self.assertAlmostEqual(inland.turf[0], coast.turf[0])
        self.assertGreater(lake.turf[0], coast.turf[0] + 0.15)
        self.assertEqual(lake.turf[1], 0)
        self.assertEqual(coast.turf[1], 0)
