"""Audit hourly ERA5-derived clouds, advection and precipitation extinction."""

import argparse
import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
from outshine.weather.cloud_profile import (
    NOISE_PERIOD_KM,
    cloud_base_km,
    observed_cloud_profile,
)
from outshine.weather.visibility import precipitation_veil

from .catalog import HOLDOUTS, load_anchors
from .era5 import load_era5_series


def check_continuity(series, instant, longitude, latitude):
    second = timedelta(seconds=1)
    before = series.at(instant - second)
    at = series.at(instant)
    after = series.at(instant + second)
    shifts = [
        np.array((sample.drift_east_km, sample.drift_north_km))
        for sample in (before, after)
    ]
    wind = [
        np.array((sample.wind_east_m_s, sample.wind_north_m_s))
        for sample in (before, at, after)
    ]
    expected = 0.0005 * (wind[0] + 2 * wind[1] + wind[2])
    residual = float(np.linalg.norm(shifts[1] - shifts[0] - expected))
    first, last = (
        observed_cloud_profile(sample, longitude, latitude, (0, 0), 2083)
        for sample in (before, after)
    )
    origin_delta = np.asarray(first.origin_km) - last.origin_km
    half = NOISE_PERIOD_KM / 2
    origin_delta = np.remainder(origin_delta + half, NOISE_PERIOD_KM) - half
    return max(residual, float(np.linalg.norm(origin_delta - expected)))


def check_site(task):
    site, year, path = task
    first = datetime(year, 1, 1, tzinfo=UTC)
    end = datetime(year + 1, 1, 1, tzinfo=UTC)
    hours = (end - first).days * 24
    latitude, longitude = site["latitude"], site["longitude"]
    series = load_era5_series(path)
    raw = path.read_bytes()
    document = json.loads(raw)
    times = document["hourly"]["time"]
    if len(times) != hours:
        raise ValueError(f"{path}: expected {hours} UTC records")
    values = np.empty((hours, 9))
    bands = np.empty((hours, 3, 4))
    drift_residual = 0.0
    for index in range(hours):
        instant = first + timedelta(hours=index)
        state = series.at(instant)
        cloud = observed_cloud_profile(state, longitude, latitude, (0, 0), 2083)
        bottom, top, threshold, extinction = cloud.layer
        bands[index] = [band[:4] for band in cloud.bands]
        precipitation = precipitation_veil(
            state.elevation_m,
            cloud_base_km(**state.surface_weather),
            state.rain_mm_h,
            state.snowfall_cm_h,
        )
        values[index] = (
            bottom,
            top - bottom,
            threshold,
            extinction,
            precipitation.extinction_per_km,
            state.rain_mm_h,
            state.cloud_cover,
            state.snowfall_cm_h,
            state.snow_depth_m,
        )
        if index % 24 == 1:
            drift_residual = max(
                drift_residual, check_continuity(series, instant, longitude, latitude)
            )

    if (
        not np.isfinite(values).all()
        or not np.isfinite(bands).all()
        or np.any(bands[:, :, 0] >= bands[:, :, 1])
        or np.any(bands[:, :-1, 1] >= bands[:, 1:, 0])
        or np.any(bands[:, :, 3] < 0)
        or np.any(values[:, 1] <= 0)
        or np.any(values[:, 3:] < 0)
    ):
        raise ValueError(f"{path}: invalid atmospheric layer")
    if drift_residual > 1e-8:
        raise ValueError(f"{path}: advected weather jumps at hour boundary")
    return site["id"], {
        "receipt_sha256": hashlib.sha256(raw).hexdigest(),
        "source": document["source"],
        "grid": [document["latitude"], document["longitude"], document["elevation"]],
        "hourly_samples": hours,
        "max_advection_residual_m": 1000 * drift_residual,
        "cloud_base_km": [float(values[:, 0].min()), float(values[:, 0].max())],
        "cloud_bands": [
            {
                "base_km_range": [float(layer[:, 0].min()), float(layer[:, 0].max())],
                "top_km_range": [float(layer[:, 1].min()), float(layer[:, 1].max())],
                "peak_extinction_per_km": float(layer[:, 3].max()),
                "hours_with_cloud": int(np.count_nonzero(layer[:, 3])),
            }
            for layer in bands.transpose(1, 0, 2)
        ],
        "peak_precipitation_extinction_per_km": float(values[:, 4].max()),
        "peak_rain_mm_h": float(values[:, 5].max()),
        "rain_hours": int(np.count_nonzero(values[:, 5])),
        "overcast_input_hours": int((values[:, 6] >= 0.95).sum()),
        "snowfall_hours": int(np.count_nonzero(values[:, 7])),
        "peak_snowfall_cm_h": float(values[:, 7].max()),
        "snow_cover_hours": int(np.count_nonzero(values[:, 8])),
        "snowfall_receipt_hours": int(
            np.count_nonzero(document["hourly"].get("snowfall", []))
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipts", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()

    year = json.loads(HOLDOUTS.read_text())["reference_year"]
    anchors = load_anchors("development")
    missing, tasks = [], []
    for site_id, site in sorted(anchors.items()):
        path = args.receipts / f"{site_id}.json"
        if path.is_file():
            tasks.append((site, year, path))
        else:
            missing.append(site_id)
    if not tasks:
        parser.error("no development weather receipts found")
    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        results = dict(executor.map(check_site, tasks))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(
            {"year": year, "missing_site_ids": missing, "sites": results}, indent=2
        )
        + "\n"
    )
    print(f"Verified {len(results)} of {len(anchors)} development sites")


if __name__ == "__main__":
    main()
