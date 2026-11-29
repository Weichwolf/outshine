"""Measure and assemble the paired 24-hour timed Cajas replay."""

import argparse
import csv
from datetime import UTC, datetime, timedelta
from math import asin, degrees
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from PIL import Image, ImageDraw

from lib.tests.fixtures.weather.era5 import load_era5_series

LUMA = np.array((0.2126, 0.7152, 0.0722))
LOCAL_MIDNIGHT = datetime(2023, 8, 21, tzinfo=ZoneInfo("America/Guayaquil"))
RECEIPT = Path("lib/tests/fixtures/weather/toreadora-2023-08-21-era5.json")
FRAMES = ("glsl", "blender")
PATCHES = {
    "upper_median": np.s_[48:180, 420:860],
    "lake_median": np.s_[342:370, 570:670],
    "ground_median": np.s_[590:, :],
}


def archive_values(path):
    with np.load(path, allow_pickle=False) as sky:
        pixels = sky["radiance"]
        half_height = len(pixels) // 2
        elevation = (np.arange(half_height) + 0.5) * np.pi / (2 * half_height)
        pixel_luma = pixels[half_height:].mean(axis=1) @ LUMA
        layer = sky["clouds"]
        return {
            "solar_elevation_deg": degrees(asin(float(sky["sun_enu"][2]))),
            "lunar_elevation_deg": degrees(asin(float(sky["moon_enu"][2]))),
            "upper_sky_mean": float(np.average(pixel_luma, weights=np.cos(elevation))),
            "direct_sun_cloud_transmission": float(sky["cloud_sun"]),
            "direct_moon_cloud_transmission": float(sky["cloud_moon"]),
            "cloud_base_km": float(layer[3]),
            "cloud_top_km": float(layer[4]),
        }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--receipt", type=Path, default=RECEIPT)
    cli.add_argument("--backend", nargs="+", choices=FRAMES, default=FRAMES)
    args = cli.parse_args()
    series = load_era5_series(args.receipt)
    frame_size = (320, 180)
    cell_height = 204
    sheets = {
        name: Image.new("RGB", (4 * frame_size[0], 6 * cell_height)) for name in args.backend
    }
    records = []
    for hour in range(24):
        local = LOCAL_MIDNIGHT + timedelta(hours=hour)
        utc = local.astimezone(UTC)
        stem = f"Toreadora-Stand-{utc:%Y%m%dT%H%M%SZ}"
        record = {
            "utc": utc.isoformat(),
            "local_time": local.isoformat(),
            "rain_mm_h": series.at(utc).rain_mm_h,
        } | archive_values(args.root / "sky" / f"{stem}-sky.npz")
        for backend, sheet in sheets.items():
            with Image.open(args.root / backend / f"{stem}.png") as frame:
                frame = frame.convert("RGB")
                if frame.size != (1280, 720):
                    raise ValueError(f"{backend}: unexpected {stem} size {frame.size}")
                pixel_luma = np.asarray(frame) @ LUMA
                for label, patch in PATCHES.items():
                    record[f"{backend}_{label}"] = float(np.median(pixel_luma[patch]))
                x = (hour % 4) * frame_size[0]
                y = (hour // 4) * cell_height
                sheet.paste(frame.resize(frame_size, Image.Resampling.LANCZOS), (x, y + 24))
                title = (
                    f"{local:%H:%M} | Sun {record['solar_elevation_deg']:+.1f} deg"
                    f" | Rain {record['rain_mm_h']:.2f} mm/h"
                )
                ImageDraw.Draw(sheet).text((x + 8, y + 5), title, fill="white")
        records.append(record)
    table_name = "hourly.csv" if len(sheets) == 2 else f"hourly-{next(iter(sheets))}.csv"
    with (args.root / table_name).open("w", newline="") as output:
        writer = csv.DictWriter(output, records[0].keys())
        writer.writeheader()
        writer.writerows(records)
    for name, image in sheets.items():
        image.save(args.root / f"timeline-{name}.png")


if __name__ == "__main__":
    main()
