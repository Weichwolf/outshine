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
MONTH_DAYS = np.array((31, 28.25, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31))[:, None, None]


class ClimateSample(NamedTuple):
    annual_balance: np.ndarray
    warmest_temperature: np.ndarray
    seasonal_balance: np.ndarray
    seasonal_temperature: np.ndarray
    woody_water_deficit_mm: np.ndarray
    woody_water_deficit_fraction: np.ndarray


def woody_water_deficit(precipitation, demand, temperature):
    """Estimate recurring root-zone water deficits from monthly climate normals."""
    precipitation = precipitation * MONTH_DAYS
    activity = np.clip((temperature - 3.0) / 9.0, 0.0, 1.0)
    demand = demand * MONTH_DAYS * (0.45 + 0.55 * activity)
    snowfall = precipitation * np.clip((2.0 - temperature) / 4.0, 0.0, 1.0)
    melt_capacity = 2.0 * np.maximum(temperature, 0.0) * MONTH_DAYS
    snow = np.zeros_like(precipitation[0])
    liquid = np.empty_like(precipitation)
    for _ in range(2):
        for month in range(12):
            snow += snowfall[month]
            melt = np.minimum(snow, melt_capacity[month])
            snow -= melt
            liquid[month] = precipitation[month] - snowfall[month] + melt

    capacity_mm = 125.0
    net = (liquid - demand).sum(axis=0)
    # The annual update is a clamped translation. One pass from the
    # boundary in the direction of net flow finds a periodic store.
    store = np.where(net >= 0, capacity_mm, 0.0)
    deficit = np.zeros_like(store)
    for _ in range(2):
        deficit.fill(0.0)
        for supply, potential, growth in zip(liquid, demand, activity, strict=True):
            balance = store + supply - potential
            deficit += growth * np.maximum(-balance, 0.0)
            store = np.clip(balance, 0.0, capacity_mm)
    fraction = deficit / np.maximum((demand * activity).sum(axis=0), 1.0)
    return deficit, fraction


@dataclass(frozen=True, slots=True)
class ClimateNormals:
    annual: np.ndarray
    monthly: np.ndarray
    digest: str

    @property
    def receipt(self):
        return {"kind": "weather normals", "url": CLIMATE_NORMALS_URL, "sha256": self.digest}

    def sample(self, latitude, longitude, month):
        lon = (np.asarray(longitude) + 180) % 360 / 0.625
        lat = (np.clip(latitude, -90, 90) + 90) / 0.5
        x, y = np.floor(lon).astype(int), np.floor(lat).astype(int)
        u, v = (lon - x)[..., None], (lat - y)[..., None]
        x %= GRID_SHAPE[2]
        east = (x + 1) % GRID_SHAPE[2]
        north = np.minimum(y + 1, GRID_SHAPE[1] - 1)

        def sample_grid(grid):
            lower = grid[y, x] * (1 - u) + grid[y, east] * u
            upper = grid[north, x] * (1 - u) + grid[north, east] * u
            return lower * (1 - v) + upper * v

        # Grid values represent monthly midpoints, including across New Year.
        phase = (month - 1.5) % 12
        current = int(phase)
        fraction = phase - current
        season = (
            (1 - fraction) * sample_grid(self.monthly[current])
            + fraction * sample_grid(self.monthly[(current + 1) % 12])
        )
        annual = sample_grid(self.annual)
        return ClimateSample(
            annual[..., 0], annual[..., 1], season[..., 0], season[..., 1],
            annual[..., 2], annual[..., 3],
        )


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

    annual_balance = (rain * MONTH_DAYS).sum(axis=0) / np.maximum(
        (demand * MONTH_DAYS).sum(axis=0), 1,
    )
    deficit, deficit_fraction = woody_water_deficit(rain, demand, temperature)
    annual = np.stack((annual_balance, temperature.max(axis=0), deficit, deficit_fraction), axis=-1).astype("f4")
    # Carry some supply and demand from the preceding two months into curing.
    weights = (0.55, 0.30, 0.15)
    seasonal_rain = sum(weight * np.roll(rain, lag, axis=0) for lag, weight in enumerate(weights))
    seasonal_demand = sum(weight * np.roll(demand, lag, axis=0) for lag, weight in enumerate(weights))
    seasonal_balance = seasonal_rain / np.maximum(seasonal_demand, 0.25)
    seasonal_temperature = 0.75 * temperature + 0.25 * np.roll(temperature, 1, axis=0)
    monthly = np.stack((seasonal_balance, seasonal_temperature), axis=-1)
    annual.setflags(write=False)
    monthly.setflags(write=False)
    return ClimateNormals(annual, monthly, sha256(payload).hexdigest())
