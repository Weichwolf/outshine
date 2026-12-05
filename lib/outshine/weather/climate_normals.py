"""Continuous weather normals for persistent habitat and seasonal plant appearance."""

from dataclasses import dataclass
from functools import cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import NamedTuple

import numpy as np

CLIMATE_NORMALS_URL = (
    "https://nasa-power.s3.us-west-2.amazonaws.com/merra2/spatial/"
    "power_merra2_climatology_spatial_utc.zarr"
)
CLIMATE_NORMALS_PATH = Path(__file__).with_name("data") / "nasa-power-merra2-2001-2020-v1.npz"
GRID_SHAPE = (12, 361, 576)
MONTH_DAYS = np.array((31, 28.25, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31))


class ClimateSample(NamedTuple):
    annual_balance: np.ndarray
    warmest_temperature: np.ndarray


class SoilWater(NamedTuple):
    deficit_mm: np.ndarray
    deficit_fraction: np.ndarray
    annual_supply: np.ndarray
    seasonal_supply: np.ndarray


class RootZoneClimate(NamedTuple):
    warmest_temperature: np.ndarray
    seasonal_temperature: np.ndarray
    water: SoilWater


def _month_phase(month):
    phase = (month - 1.5) % 12
    current = int(phase)
    return current, (current + 1) % 12, phase - current


def soil_water_balance(precipitation, demand, temperature, capacity_mm, month, *, runon_mm_day=0):
    """Solve recurring snow and finite soil water stores on a month-first array."""
    days = MONTH_DAYS.reshape((12,) + (1,) * (temperature.ndim - 1))
    precipitation = precipitation * days
    activity = np.clip((temperature - 3.0) / 9.0, 0.0, 1.0)
    demand = demand * days * (0.45 + 0.55 * activity)
    snowfall = precipitation * np.clip((2.0 - temperature) / 4.0, 0.0, 1.0)
    melt_capacity = 2.0 * np.maximum(temperature, 0.0) * days
    # If snowfall exceeds possible annual melt, snow persists into every
    # melting season. Start with enough carryover to sustain that melt.
    total_melt = melt_capacity.sum(axis=0)
    snow = np.where(snowfall.sum(axis=0) >= total_melt, total_melt, 0.0)
    liquid = precipitation - snowfall + runon_mm_day * days
    melt = np.empty_like(liquid)
    for _ in range(2):
        for i in range(12):
            snow += snowfall[i]
            melt[i] = np.minimum(snow, melt_capacity[i])
            snow -= melt[i]
    liquid += melt

    net = (liquid - demand).sum(axis=0)
    # The annual update is a clamped translation. One year of spin-up
    # from the bound in the direction of net flow gives a periodic store.
    store = np.where(net >= 0, capacity_mm, 0.0)
    unmet = np.empty_like(liquid)
    for _ in range(2):
        for i, (supply, potential) in enumerate(zip(liquid, demand, strict=True)):
            balance = store + supply - potential
            unmet[i] = np.maximum(-balance, 0.0)
            store = np.clip(balance, 0.0, capacity_mm)
    deficit = (unmet * activity).sum(axis=0)
    fraction = deficit / np.maximum((demand * activity).sum(axis=0), 1.0)
    i, j, fraction_of_month = _month_phase(month)
    seasonal_demand = (1 - fraction_of_month) * demand[i] + fraction_of_month * demand[j]
    seasonal_unmet = (1 - fraction_of_month) * unmet[i] + fraction_of_month * unmet[j]
    seasonal_supply = 1 - seasonal_unmet / np.maximum(seasonal_demand, 1.0)
    annual_supply = 1 - unmet.sum(axis=0) / np.maximum(demand.sum(axis=0), 1)
    return SoilWater(deficit, fraction, annual_supply, seasonal_supply)


def _weather_grid_sample(grid, latitude, longitude):
    lon = (np.asarray(longitude) + 180) % 360 / 0.625
    lat = (np.clip(latitude, -90, 90) + 90) / 0.5
    x, y = np.floor(lon).astype(int), np.floor(lat).astype(int)
    expand = (Ellipsis,) + (None,) * (grid.ndim - 2)
    u, v = (lon - x)[expand], (lat - y)[expand]
    east = (x + 1) % GRID_SHAPE[2]
    north = np.minimum(y + 1, GRID_SHAPE[1] - 1)
    x %= GRID_SHAPE[2]
    lower = grid[y, x] * (1 - u) + grid[y, east] * u
    upper = grid[north, x] * (1 - u) + grid[north, east] * u
    return lower * (1 - v) + upper * v


def thermal_ceiling(latitude, height, warmest_temperature):
    """Bound unresolved high ground where weather-grid elevation is unavailable."""
    ceiling = 34.0 - 0.25 * np.abs(latitude) - 0.0063 * np.maximum(0.0, height)
    return np.minimum(warmest_temperature, ceiling)


@dataclass(frozen=True, slots=True)
class ClimateNormals:
    annual: np.ndarray
    rates: np.ndarray
    digest: str

    @property
    def receipt(self):
        return {"kind": "weather normals", "url": CLIMATE_NORMALS_URL, "sha256": self.digest}

    def sample(self, latitude, longitude):
        annual = _weather_grid_sample(self.annual, latitude, longitude)
        return ClimateSample(annual[..., 0], annual[..., 1])

    def root_zone(
        self, latitude, longitude, month, *, capacity_mm,
        infiltration=1, exposure=1, runon_mm_day=0,
    ):
        """Apply the same monthly weather model to shallow and deep rooting zones."""
        rates = _weather_grid_sample(self.rates, latitude, longitude)
        rain, demand, temperature = np.moveaxis(rates, (-1, -2), (0, 1))
        water = soil_water_balance(
            rain * infiltration, demand * exposure, temperature, capacity_mm, month,
            runon_mm_day=runon_mm_day,
        )
        i, j, fraction = _month_phase(month)
        seasonal = (1 - fraction) * temperature[i] + fraction * temperature[j]
        return RootZoneClimate(temperature.max(axis=0), seasonal, water)


@cache
def climate_normals():
    """Load the bundled weather summary, with no network dependency at render time."""
    payload = CLIMATE_NORMALS_PATH.read_bytes()
    with np.load(BytesIO(payload), allow_pickle=False) as packed:
        rain = np.expm1(packed["precipitation"].astype("f4") / 40)
        demand = np.expm1(packed["demand"].astype("f4") / 40)
        temperature = packed["temperature"].astype("f4") / 1.5
    if not (rain.shape == demand.shape == temperature.shape == GRID_SHAPE):
        raise ValueError("Unexpected NASA POWER climate grid shape")

    days = MONTH_DAYS[:, None, None]
    annual_balance = (rain * days).sum(axis=0) / np.maximum(
        (demand * days).sum(axis=0), 1,
    )
    annual = np.stack((annual_balance, temperature.max(axis=0)), axis=-1).astype("f4")
    rates = np.stack((rain, demand, temperature), axis=-1).transpose(1, 2, 0, 3).copy()
    annual.setflags(write=False)
    rates.setflags(write=False)
    return ClimateNormals(annual, rates, sha256(payload).hexdigest())
