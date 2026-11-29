"""Interpolate numerical weather observations and integrate their wind."""

from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np


@dataclass(frozen=True, slots=True)
class WeatherState:
    elevation_m: float
    temperature_c: float
    dew_point_c: float
    cloud_cover: float
    cloud_cover_low: float
    cloud_cover_mid: float
    cloud_cover_high: float
    rain_mm_h: float
    wind_east_m_s: float
    wind_north_m_s: float
    drift_east_km: float
    drift_north_km: float
    snowfall_cm_h: float = 0.0
    snow_depth_m: float = 0.0
    fog_depth_m: float = 0.0
    fog_extinction_per_km: float = 0.0
    aerosol_optical_depth_550: float | None = None
    aerosol_elevation_m: float | None = None

    @property
    def surface_weather(self):
        return {
            "elevation_m": self.elevation_m,
            "temperature_c": self.temperature_c,
            "dew_point_c": self.dew_point_c,
        }


class WeatherSeries:
    """Timed numerical samples for clouds, precipitation, fog, aerosols and wind."""

    def __init__(
        self,
        *,
        elevation_m,
        times,
        temperature_c,
        dew_point_c,
        cloud_cover,
        cloud_cover_low,
        cloud_cover_mid,
        cloud_cover_high,
        rain_mm_h,
        wind_east_m_s,
        wind_north_m_s,
        snowfall_cm_h=None,
        snow_depth_m=None,
        fog_depth_m=None,
        fog_extinction_per_km=None,
        aerosol_optical_depth_550=None,
        aerosol_elevation_m=None,
    ):
        times = [
            datetime.fromisoformat(value) if isinstance(value, str) else value
            for value in times
        ]
        if len(times) < 2 or any(time.utcoffset() is None for time in times):
            raise ValueError(
                "weather series requires at least two timezone-aware times"
            )
        self._start = times[0].astimezone(UTC)
        seconds = np.array(
            [(time.astimezone(UTC) - self._start).total_seconds() for time in times]
        )
        intervals = np.diff(seconds)
        if np.any(intervals <= 0):
            raise ValueError("weather series times must increase")
        data = np.column_stack(
            (
                temperature_c,
                dew_point_c,
                cloud_cover,
                cloud_cover_low,
                cloud_cover_mid,
                cloud_cover_high,
                rain_mm_h,
                wind_east_m_s,
                wind_north_m_s,
                np.zeros(len(times)) if snowfall_cm_h is None else snowfall_cm_h,
                np.zeros(len(times)) if snow_depth_m is None else snow_depth_m,
                np.zeros(len(times)) if fog_depth_m is None else fog_depth_m,
                np.zeros(len(times))
                if fog_extinction_per_km is None
                else fog_extinction_per_km,
            )
        ).astype(float)
        if (
            data.shape != (len(times), 13)
            or not np.isfinite(data).all()
            or not np.isfinite(elevation_m)
            or np.any(data[:, 1] > data[:, 0])
            or np.any((data[:, 2:6] < 0) | (data[:, 2:6] > 1))
            or np.any(data[:, 6] < 0)
            or np.any(data[:, 9:] < 0)
            or np.any((data[:, 11] == 0) & (data[:, 12] > 0))
        ):
            raise ValueError("invalid weather series samples or units")
        self._elevation = float(elevation_m)
        self._seconds = seconds
        self._data = data
        self._aerosol_depth = None
        self._aerosol_elevation = None
        if aerosol_optical_depth_550 is not None:
            depth = np.asarray(aerosol_optical_depth_550, dtype=float)
            reference = (
                elevation_m if aerosol_elevation_m is None else aerosol_elevation_m
            )
            if (
                depth.shape != (len(times),)
                or not np.isfinite(depth).all()
                or np.any(depth < 0)
                or not np.isfinite(reference)
            ):
                raise ValueError("invalid aerosol optical depth samples or elevation")
            self._aerosol_depth = depth.copy()
            self._aerosol_elevation = float(reference)
        wind = data[:, 7:9]
        displacement = (wind[:-1] + wind[1:]) * (0.0005 * intervals[:, None])
        self._drift = np.vstack((np.zeros(2), np.cumsum(displacement, axis=0)))

    def at(self, time):
        """Return the state at an aware instant inside the observed interval."""
        if time.utcoffset() is None:
            raise ValueError("weather sampling requires a timezone-aware time")
        elapsed = (time.astimezone(UTC) - self._start).total_seconds()
        if not self._seconds[0] <= elapsed <= self._seconds[-1]:
            raise ValueError("scenario time is outside the weather series")

        left = min(
            len(self._seconds) - 2,
            np.searchsorted(self._seconds, elapsed, side="right") - 1,
        )
        dt = elapsed - self._seconds[left]
        fraction = dt / (self._seconds[left + 1] - self._seconds[left])
        previous, following = self._data[left : left + 2]
        state = (1 - fraction) * previous + fraction * following
        drift = self._drift[left] + (previous[7:9] + state[7:9]) * (0.0005 * dt)
        aerosol = (
            float(np.interp(elapsed, self._seconds, self._aerosol_depth))
            if self._aerosol_depth is not None
            else None
        )
        return WeatherState(
            self._elevation,
            *map(float, state[:9]),
            *map(float, drift),
            *map(float, state[9:]),
            aerosol_optical_depth_550=aerosol,
            aerosol_elevation_m=self._aerosol_elevation,
        )
