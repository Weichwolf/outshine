from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import TestCase

import numpy as np
import shapely
from shapely.affinity import translate

from outshine.geometry.geodesy import metres_at
from outshine.water.coastal_surf import CoastalWaveState, coastal_surf, ray_exposure
from outshine.water.shore_grade import shore_grade
from outshine.water.water_surface import StillWaterBed, WaterBody


class CoastalSurfTests(TestCase):
    def setUp(self):
        self.utc = datetime(2011, 7, 23, 6, 35, 34, tzinfo=UTC)
        self.source = SimpleNamespace(lon=114.0, lat=-28.0, metres=metres_at(-28.0))
        self.rock = shapely.box(-11, 30, 11, 42)
        self.water = WaterBody(
            shapely.box(-200, 0, 200, 150).difference(self.rock), 0.0,
            water_class="ocean", source_id="1", bed_profile=StillWaterBed(0.23, 10.0),
        )
        self.extent = shapely.box(-64, -20, 64, 96)
        self.wave = CoastalWaveState("1", (114.0, -28.0), 2.1, 9.0, 0.0, self.utc)

    def field(self, source, body, extent, wave, utc):
        shore = shore_grade((body,), extent, shapely.Polygon())
        return coastal_surf(source, shore, extent, wave, utc, seed=2226)

    def test_aerated_fields_follow_the_fitted_wet_support_and_change_in_time(self):
        field = self.field(self.source, self.water, self.extent, self.wave, self.utc)
        later = self.field(
            self.source, self.water, self.extent, self.wave, self.utc + timedelta(seconds=1),
        )
        foam = field.pixels[..., 0]
        self.assertGreater(np.count_nonzero(foam > 0.12), 30)
        self.assertLessEqual(foam.max(), 1.0)
        self.assertGreater(np.max(np.abs(foam - later.pixels[..., 0])), 0.2)
        self.assertGreater(float(np.linalg.norm(field.pixels[..., 1:], axis=2).max()), 0.01)
        x, y, sx, sy = field.transform
        rows, cols = np.nonzero(foam)
        centres = np.column_stack((
            x + (cols + 0.5) / (sx * foam.shape[1]), y + (rows + 0.5) / (sy * foam.shape[0]),
        ))
        self.assertTrue(shapely.contains_xy(self.water.footprint, *centres.T).all())
        self.assertIsNone(self.field(
            self.source, self.water, self.extent,
            replace(self.wave, significant_height_m=0.0), self.utc,
        ))

    def test_offshore_rock_blocks_the_incident_wave_direction(self):
        exposure = ray_exposure(
            self.water.footprint, np.array(((0.0, 25.0), (20.0, 25.0))),
            np.array((0.0, -1.0)), np.ones(2),
        )
        np.testing.assert_array_equal(exposure, [False, True])

    def test_translation_preserves_the_sampled_field_at_the_same_time(self):
        original = self.field(self.source, self.water, self.extent, self.wave, self.utc)
        shift = np.array((56.0, -17.0))
        lon, lat = np.array((self.source.lon, self.source.lat)) + shift / self.source.metres
        source = SimpleNamespace(lon=lon, lat=lat, metres=self.source.metres)
        moved = self.field(
            source, replace(self.water, footprint=translate(self.water.footprint, *-shift)),
            translate(self.extent, *-shift), self.wave, self.utc,
        )
        np.testing.assert_allclose(moved.pixels, original.pixels, atol=2e-5)
        np.testing.assert_allclose(np.array(moved.transform[:2]) + shift, original.transform[:2])
