"""Measure five-minute ephemeris and weather controls for the Cajas replay."""

import csv
import sys
from datetime import datetime, timedelta
from math import asin, degrees
from pathlib import Path
from zoneinfo import ZoneInfo

from outshine.weather.cloud_profile import observed_cloud_profile
from outshine.world.celestial import celestial_bodies

from lib.tests.fixtures.weather.catalog import load_sites
from lib.tests.fixtures.weather.era5 import load_era5_series
from lib.tests.fixtures.weather.sweep_weather import check_continuity

site = load_sites()["ec-cajas-laguna-toreadora"]
latitude, longitude = site["latitude"], site["longitude"]
eye_m = site["cases"][0]["camera_altitude_m"]
series = load_era5_series(
    Path("lib/tests/fixtures/weather/toreadora-2023-08-21-era5.json")
)
midnight = datetime(2023, 8, 21, tzinfo=ZoneInfo("America/Guayaquil"))
writer = csv.writer(sys.stdout)
writer.writerow(
    (
        "local_time",
        "sun_deg",
        "moon_deg",
        "rain_mm_h",
        "cloud_low",
        "cloud_mid",
        "cloud_high",
        "modeled_base_km",
        "modeled_top_km",
        "advection_residual_m",
    )
)
for index in range(289):
    clock = midnight + timedelta(minutes=5 * index)
    body = celestial_bodies(latitude, longitude, eye_m, clock)
    state = series.at(clock)
    cloud = observed_cloud_profile(state, longitude, latitude, (0, 0), 2083)
    writer.writerow(
        (
            clock.isoformat(),
            degrees(asin(body.sun.direction[2])),
            degrees(asin(body.moon.direction[2])),
            state.rain_mm_h,
            state.cloud_cover_low,
            state.cloud_cover_mid,
            state.cloud_cover_high,
            *cloud.layer[:2],
            1000 * check_continuity(series, clock, longitude, latitude),
        )
    )
