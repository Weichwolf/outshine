"""Continuous weather normals for persistent habitat and seasonal plant appearance."""

from contextvars import ContextVar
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
SURFACE_HEIGHT_URL = (
    "https://oceandata.sci.gsfc.nasa.gov/manifest/tags/V2024.3/common/"
    "MERRA2_101.const_2d_asm_Nx.00000000.nc4"
)
SURFACE_HEIGHT_PATH = CLIMATE_NORMALS_PATH.with_name("merra2-surface-height-v1.npz")
GRID_SHAPE = (12, 361, 576)
MONTH_DAYS = np.array((31, 28.25, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31))
TEMPERATURE_LAPSE_C_M = 0.0055


root_zone_kernel = ContextVar("root_zone_kernel", default=None)


class ClimateSample(NamedTuple):
    annual_balance: np.ndarray
    warmest_temperature: np.ndarray


class SoilWater(NamedTuple):
    deficit_mm: np.ndarray
    deficit_fraction: np.ndarray
    annual_supply: np.ndarray
    seasonal_supply: np.ndarray
    growing_use_mm: np.ndarray


class RootZoneClimate(NamedTuple):
    warmest_temperature: np.ndarray
    seasonal_temperature: np.ndarray
    water: SoilWater
    thermal_days: np.ndarray
    growing_temperature: np.ndarray


class GrowingClimate(NamedTuple):
    annual: ClimateSample
    deficit_mm: np.ndarray
    deficit_fraction: np.ndarray
    growing_use_mm: np.ndarray
    thermal_days: np.ndarray
    growing_temperature: np.ndarray


def _compute_root_zone(climate, phase, fields):
    kernel = root_zone_kernel.get()
    latitude = fields[0]
    if kernel is not None and np.ndim(latitude) == 1 and len(latitude) >= 1024 and all(
        np.ndim(f) <= 1 and np.asarray(f).dtype in (np.float64, np.int64) for f in fields
    ):
        return kernel(climate, phase, np.broadcast_arrays(*fields))
    return None


def growing_climate(climate, latitude, longitude, *, capacity_mm, elevation_m, infiltration, exposure):
    """Sample annual normals and growing-season water with one reference height."""
    fields = latitude, longitude, capacity_mm, elevation_m, infiltration, exposure, 0
    values = _compute_root_zone(climate, None, fields)
    if values is not None:
        return GrowingClimate(ClimateSample(*values[:2]), *values[2:])
    roots = climate.root_zone(
        latitude, longitude, 7, capacity_mm=capacity_mm, elevation_m=elevation_m,
        infiltration=infiltration, exposure=exposure,
    )
    return GrowingClimate(
        climate.sample(latitude, longitude, elevation_m=elevation_m),
        roots.water.deficit_mm, roots.water.deficit_fraction, roots.water.growing_use_mm,
        roots.thermal_days, roots.growing_temperature,
    )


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
    # The first year only sets the carryover. No monthly outputs are
    # consumed until the snow and soil stores reach their periodic state.
    for i in range(12):
        snow += snowfall[i]
        snow -= np.minimum(snow, melt_capacity[i])
    for i in range(12):
        snow += snowfall[i]
        melt = np.minimum(snow, melt_capacity[i])
        liquid[i] += melt
        snow -= melt

    net = (liquid - demand).sum(axis=0)
    # The annual update is a clamped translation. One year of spin-up
    # from the bound in the direction of net flow gives a periodic store.
    store = np.where(net >= 0, capacity_mm, 0.0)
    for supply, potential in zip(liquid, demand, strict=True):
        store = np.clip(store + supply - potential, 0.0, capacity_mm)
    unmet = np.empty_like(liquid)
    for i, (supply, potential) in enumerate(zip(liquid, demand, strict=True)):
        balance = store + supply - potential
        unmet[i] = np.maximum(-balance, 0.0)
        store = np.clip(balance, 0.0, capacity_mm)
    deficit = (unmet * activity).sum(axis=0)
    growing_demand = (demand * activity).sum(axis=0)
    fraction = deficit / np.maximum(growing_demand, 1.0)
    i, j, fraction_of_month = _month_phase(month)
    seasonal_demand = (1 - fraction_of_month) * demand[i] + fraction_of_month * demand[j]
    seasonal_unmet = (1 - fraction_of_month) * unmet[i] + fraction_of_month * unmet[j]
    seasonal_supply = 1 - seasonal_unmet / np.maximum(seasonal_demand, 1.0)
    annual_supply = 1 - unmet.sum(axis=0) / np.maximum(demand.sum(axis=0), 1)
    return SoilWater(deficit, fraction, annual_supply, seasonal_supply, growing_demand - deficit)


def weather_coordinates(latitude, longitude):
    lon = (np.asarray(longitude) + 180) % 360 / 0.625
    lat = (np.clip(latitude, -90, 90) + 90) / 0.5
    return lon, lat


def _weather_grid_sample(grid, latitude, longitude):
    lon, lat = weather_coordinates(latitude, longitude)
    x, y = np.floor(lon).astype(int), np.floor(lat).astype(int)
    expand = (Ellipsis,) + (None,) * (grid.ndim - 2)
    u, v = (lon - x)[expand], (lat - y)[expand]
    east = (x + 1) % GRID_SHAPE[2]
    north = np.minimum(y + 1, GRID_SHAPE[1] - 1)
    x %= GRID_SHAPE[2]
    # Many local probes share one weather cell. Broadcast its four
    # corners while retaining each probe's own interpolation weights.
    if x.ndim == y.ndim == 1 and x.size == y.size >= 512 and x.min() == x.max() and y.min() == y.max():
        x, y, east, north = x[0], y[0], east[0], north[0]
    lower = grid[y, x] * (1 - u) + grid[y, east] * u
    upper = grid[north, x] * (1 - u) + grid[north, east] * u
    return lower * (1 - v) + upper * v


@dataclass(frozen=True, slots=True)
class ClimateNormals:
    annual: np.ndarray
    rates: np.ndarray
    digest: str
    surface_height: np.ndarray
    surface_digest: str

    @property
    def receipt(self):
        return {"kind": "weather normals", "url": CLIMATE_NORMALS_URL, "sha256": self.digest}

    @property
    def surface_receipt(self):
        return {"kind": "weather reference height", "url": SURFACE_HEIGHT_URL, "sha256": self.surface_digest}

    def sample(self, latitude, longitude, *, elevation_m=None):
        annual = _weather_grid_sample(self.annual, latitude, longitude)
        warmth = annual[..., 1]
        if elevation_m is not None:
            warmth = warmth + self.temperature_offset(latitude, longitude, elevation_m)
        return ClimateSample(annual[..., 0], warmth)

    def temperature_offset(self, latitude, longitude, elevation_m):
        reference_height = _weather_grid_sample(self.surface_height, latitude, longitude)
        difference = np.where(np.isfinite(elevation_m), reference_height - elevation_m, 0.0)
        return TEMPERATURE_LAPSE_C_M * difference

    def root_zone(
        self, latitude, longitude, month, *, capacity_mm,
        elevation_m=np.nan, infiltration=1, exposure=1, runon_mm_day=0,
    ):
        """Apply the same monthly weather model to shallow and deep rooting zones."""
        fields = latitude, longitude, capacity_mm, elevation_m, infiltration, exposure, runon_mm_day
        values = _compute_root_zone(self, _month_phase(month), fields)
        if values is not None:
            return RootZoneClimate(values[0], values[1], SoilWater(*values[2:7]), values[7], values[8])
        # Bound the working set of the monthly fields. Merge a short tail
        # into the last block to keep the same NumPy reduction order.
        block = 4096
        if np.ndim(latitude) != 1 or len(latitude) < 2 * block or any(np.ndim(f) > 1 for f in fields):
            return self._root_batch(month, *fields)
        arrays = np.broadcast_arrays(*fields)
        count = len(latitude)
        parts = []
        for start in range(0, count - block + 1, block):
            stop = count if count - start < 2 * block else start + block
            parts.append(self._root_batch(month, *(field[start:stop] for field in arrays)))
        water = zip(*(part.water for part in parts), strict=True)
        return RootZoneClimate(
            np.concatenate([part.warmest_temperature for part in parts]),
            np.concatenate([part.seasonal_temperature for part in parts]),
            SoilWater(*(np.concatenate(field) for field in water)),
            np.concatenate([part.thermal_days for part in parts]),
            np.concatenate([part.growing_temperature for part in parts]),
        )

    def _root_batch(
        self, month, latitude, longitude, capacity_mm, elevation_m, infiltration, exposure, runon_mm_day,
    ):
        rates = _weather_grid_sample(self.rates, latitude, longitude)
        rain, demand, temperature = np.moveaxis(rates, (-1, -2), (0, 1))
        local_temperature = temperature + self.temperature_offset(latitude, longitude, elevation_m)
        # Adjust the temperature term of the packed Hargreaves demand.
        demand_scale = np.maximum(local_temperature + 17.8, 0) / np.maximum(temperature + 17.8, 1)
        water = soil_water_balance(
            rain * infiltration, demand * demand_scale * exposure, local_temperature, capacity_mm, month,
            runon_mm_day=runon_mm_day,
        )
        i, j, fraction = _month_phase(month)
        seasonal = (1 - fraction) * local_temperature[i] + fraction * local_temperature[j]
        days = MONTH_DAYS.reshape((12,) + (1,) * (local_temperature.ndim - 1))
        warm_days = days * np.clip((local_temperature - 0.9) / 5.5, 0, 1)
        thermal_days = warm_days.sum(axis=0)
        growing_temperature = (local_temperature * warm_days).sum(axis=0) / np.maximum(thermal_days, 1)
        return RootZoneClimate(
            local_temperature.max(axis=0), seasonal, water, thermal_days, growing_temperature,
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

    days = MONTH_DAYS[:, None, None]
    annual_balance = (rain * days).sum(axis=0) / np.maximum(
        (demand * days).sum(axis=0), 1,
    )
    annual = np.stack((annual_balance, temperature.max(axis=0)), axis=-1).astype("f4")
    rates = np.stack((rain, demand, temperature), axis=-1).transpose(1, 2, 0, 3).copy()
    surface_payload = SURFACE_HEIGHT_PATH.read_bytes()
    with np.load(BytesIO(surface_payload), allow_pickle=False) as packed:
        surface_height = packed["height_m"]
    if surface_height.shape != GRID_SHAPE[1:] or surface_height.dtype != np.int16:
        raise ValueError("Unexpected MERRA-2 surface height grid")
    annual.setflags(write=False)
    rates.setflags(write=False)
    surface_height.setflags(write=False)
    return ClimateNormals(
        annual, rates, sha256(payload).hexdigest(), surface_height, sha256(surface_payload).hexdigest(),
    )
