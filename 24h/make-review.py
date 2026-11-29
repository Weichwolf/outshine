"""Review each hourly Kirigamine render in both backends."""

import argparse
import csv
import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from outshine.world.celestial import celestial_bodies
from PIL import Image, ImageDraw

from lib.tests.fixtures.weather import catalog
from lib.tests.fixtures.weather.era5 import load_era5_series

ROOT = Path("build/shots/2375/kirigamine-snow/day-2025-03-03-jst")
ZONE = ZoneInfo("Asia/Tokyo")
FIRST = datetime(2025, 3, 3, tzinfo=ZONE)
TIMES = [FIRST + timedelta(hours=hour) for hour in range(24)]
SITE_ID = "jp-kirigamine-yashimagahara"
WEATHER = Path("lib/tests/fixtures/weather/kirigamine-2025-03-snow.json")
LUMA = [0.2126, 0.7152, 0.0722]
BACKENDS = {"glsl": "GLSL", "blender": "EEVEE"}


def hours(root, backend, start, end):
    files = sorted((root / backend).glob("*.png"))
    if len(files) != 24:
        raise ValueError(f"{backend}: found {len(files)} of 24 expected frames")
    parsed = [
        datetime.fromisoformat(p.stem.rsplit("-", 1)[1]).astimezone(ZONE) for p in files
    ]
    if parsed != TIMES:
        raise ValueError(f"{backend}: unexpected hour names")
    return zip(files[start:end], parsed[start:end], strict=True)


def stats(pixels):
    sky, snow = pixels[:160], pixels[-180:]
    return {
        "sky_luma_median": round(float(np.median(sky @ LUMA)), 3),
        "snow_luma_median": round(float(np.median(snow @ LUMA)), 3),
        "nonblack_fraction": round(
            float(np.count_nonzero(np.any(pixels, axis=-1)))
            / pixels.shape[0]
            / pixels.shape[1],
            8,
        ),
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--renders", type=Path, default=ROOT)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    series = load_era5_series(WEATHER)
    site = catalog.load_sites()[SITE_ID]
    height = site["cases"][0]["camera_altitude_m"]
    table = []
    for start in (0, 6, 12, 18):
        canvas = Image.new("RGB", (1200, 1003), "#141920")
        draw = ImageDraw.Draw(canvas)
        draw.text((20, 16), "Kirigamine, 3 March 2025 JST", fill="#e7eef2")
        data = {}
        for backend, caption in BACKENDS.items():
            for path, clock in hours(args.renders, backend, start, start + 6):
                with Image.open(path) as image:
                    image = image.convert("RGB")
                    if image.size != (1280, 720):
                        raise ValueError(f"{path}: {image.size}")
                    row = stats(np.asarray(image))
                    panel = image.resize((380, 214), Image.Resampling.LANCZOS)
                data.setdefault(clock, {}).update(
                    {f"{backend}_{key}": value for key, value in row.items()}
                )
                data[clock][f"{backend}_sha256"] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
                slot = (clock.hour - start) % 3
                half = (clock.hour - start) // 3
                left = 20 + 390 * slot
                top = 39 + 478 * half
                if backend == "glsl":
                    draw.text((left, top), f"{clock:%H:%M} {caption}", fill="#e7eef2")
                    canvas.paste(panel, (left, top + 16))
                else:
                    draw.text(
                        (left, top + 233), f"{clock:%H:%M} {caption}", fill="#e7eef2"
                    )
                    canvas.paste(panel, (left, top + 249))
        for clock, row in sorted(data.items()):
            state = series.at(clock)
            sky = celestial_bodies(site["latitude"], site["longitude"], height, clock)
            stamp = clock.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
            archive = args.renders / "sky" / f"Kirigamine-Bog-Overcast-{stamp}-sky.npz"
            with np.load(archive) as environment:
                sun_transmission = environment["cloud_sun"].item()
                moon_transmission = environment["cloud_moon"].item()
                sky_radiance = float(environment["radiance"].max())
            table.append(
                {
                    "local_time": clock.isoformat(),
                    "sun_altitude_deg": round(
                        float(np.degrees(np.arcsin(sky.sun.direction[2]))), 4
                    ),
                    "moon_altitude_deg": round(
                        float(np.degrees(np.arcsin(sky.moon.direction[2]))), 4
                    ),
                    "rain_mm_h": round(state.rain_mm_h, 3),
                    "snowfall_cm_h": round(state.snowfall_cm_h, 3),
                    "snow_depth_m": round(state.snow_depth_m, 3),
                    "cloud_cover": round(state.cloud_cover, 3),
                    "cloud_sun_transmission": sun_transmission,
                    "cloud_moon_transmission": moon_transmission,
                    "max_scene_linear_sky_channel": sky_radiance,
                    **row,
                }
            )
        canvas.save(
            args.output / f"kirigamine-{start:02d}-{start + 5:02d}-jst.jpg",
            quality=92,
            optimize=True,
        )
    with (args.output / "kirigamine-24h.csv").open("w") as stream:
        writer = csv.DictWriter(stream, fieldnames=table[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(table)


if __name__ == "__main__":
    main()
