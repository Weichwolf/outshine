"""Translate pinned hourly Open-Meteo ERA5 data to anonymous render inputs."""

import itertools
import json
from datetime import UTC, datetime, timedelta

import numpy as np
from outshine.weather.series import WeatherSeries

FIELDS = {
    "temperature_2m": "°C",
    "dew_point_2m": "°C",
    "cloud_cover": "%",
    "cloud_cover_low": "%",
    "cloud_cover_mid": "%",
    "cloud_cover_high": "%",
    "rain": "mm",
    "wind_speed_10m": "m/s",
    "wind_direction_10m": "°",
}


def load_era5_series(path):
    document = json.loads(path.read_text())
    hourly = document["hourly"]
    optional = {
        key: unit
        for key, unit in {"snowfall": "cm", "snow_depth": "m"}.items()
        if key in hourly
    }
    fields = FIELDS | optional
    if document["utc_offset_seconds"] != 0 or any(
        document["hourly_units"][key] != unit for key, unit in fields.items()
    ):
        raise ValueError(f"{path}: expected ERA5 hourly data in UTC and metric units")
    times = [
        datetime.fromisoformat(value).replace(tzinfo=UTC) for value in hourly["time"]
    ]
    hour = timedelta(hours=1)
    if len(times) < 2 or any(b - a != hour for a, b in itertools.pairwise(times)):
        raise ValueError(f"{path}: hourly weather records must be consecutive")

    values = {key: np.asarray(hourly[key], dtype=float) for key in fields}
    if any(
        sample.shape != (len(times),) or not np.isfinite(sample).all()
        for sample in values.values()
    ):
        raise ValueError(f"{path}: missing or nonfinite hourly weather value")
    dry, dew = values["temperature_2m"], values["dew_point_2m"]
    if np.any(dew - dry > 0.2):
        raise ValueError(f"{path}: dew point exceeds temperature beyond rounding")
    speed = values["wind_speed_10m"]
    direction = np.deg2rad(values["wind_direction_10m"])
    hours = np.arange(len(times))
    knots = np.arange(2 * len(times) - 1) / 2

    def interpolate(samples):
        return np.interp(knots, hours, samples)

    return WeatherSeries(
        elevation_m=document["elevation"],
        times=[times[0] + hour * float(knot) for knot in knots],
        temperature_c=interpolate(dry),
        dew_point_c=interpolate(np.minimum(dry, dew)),
        cloud_cover=interpolate(values["cloud_cover"]) / 100,
        cloud_cover_low=interpolate(values["cloud_cover_low"]) / 100,
        cloud_cover_mid=interpolate(values["cloud_cover_mid"]) / 100,
        cloud_cover_high=interpolate(values["cloud_cover_high"]) / 100,
        # Rain is an amount over the preceding hour, represented at its midpoint.
        rain_mm_h=np.interp(knots, hours - 0.5, values["rain"]),
        snowfall_cm_h=(
            np.interp(knots, hours - 0.5, values["snowfall"])
            if "snowfall" in values
            else None
        ),
        snow_depth_m=interpolate(values["snow_depth"])
        if "snow_depth" in values
        else None,
        wind_east_m_s=interpolate(-speed * np.sin(direction)),
        wind_north_m_s=interpolate(-speed * np.cos(direction)),
    )
