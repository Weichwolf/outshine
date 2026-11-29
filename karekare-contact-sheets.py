import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from outshine.world.celestial import celestial_bodies
from PIL import Image, ImageDraw

from lib.tests.fixtures.weather.catalog import load_sites

root = Path("build/shots/2374/karekare-24h")
site = load_sites()["nz-karekare-waitakere-ironsand"]
start = datetime(2025, 11, 28, tzinfo=timezone(timedelta(hours=13)))
observer = site["latitude"], site["longitude"], site["cases"][0]["camera_altitude_m"]
sky = [celestial_bodies(*observer, start + timedelta(hours=hour)) for hour in range(24)]
sun_elevation = [float(np.rad2deg(np.arcsin(body.sun.direction[2]))) for body in sky]
moon_elevation = [float(np.rad2deg(np.arcsin(body.moon.direction[2]))) for body in sky]
metrics = []
for name, label in (("glsl", "GLSL"), ("blender", "EEVEE")):
    w, h = 480, 270
    margin_height = 24
    sheet = Image.new("RGB", (4 * w, 34 + 6 * (h + margin_height)), "#181d24")
    draw = ImageDraw.Draw(sheet)
    draw.text(
        (9, 9),
        f"{label} · Karekare · 28 November 2025 NZDT · clear sky",
        fill="white",
        font_size=17,
    )
    for hour in range(24):
        frame = Image.open(root / name / f"karekare-{hour:02d}.png").convert("RGB")
        display = np.asarray(frame, dtype=float)[64:160, 448:832]
        encoded_luma = display @ np.array([0.2126, 0.7152, 0.0722])
        metrics.append(
            (
                label,
                hour,
                sun_elevation[hour],
                moon_elevation[hour],
                float(encoded_luma.mean()),
            )
        )
        thumb = frame.resize((w, h), Image.Resampling.LANCZOS)
        x, y = (hour % 4) * w, 34 + (hour // 4) * (h + margin_height)
        draw.text(
            (x + 8, y + 3),
            f"{hour:02d}:00   Sun {sun_elevation[hour]:+.1f}°   Moon {moon_elevation[hour]:+.1f}°",
            fill="white",
            font_size=14,
        )
        sheet.paste(thumb, (x, y + margin_height))
    sheet.save(root / f"karekare-24h-{name}.jpg", quality=95, subsampling=0)
with (root / "displayed-sky-luminance.csv").open("w", newline="") as stream:
    writer = csv.writer(stream)
    writer.writerow(
        (
            "backend",
            "hour_nzdt",
            "sun_elevation_deg",
            "moon_elevation_deg",
            "mean_encoded_luma_0_255",
        )
    )
    writer.writerows(metrics)

solar_centres = {}
for hour in (19, 20):
    centres = {}
    for folder, backend in (("glsl", "GLSL"), ("blender", "EEVEE")):
        frame = Image.open(root / folder / f"karekare-{hour:02d}.png").convert("RGB")
        luma = np.asarray(frame, dtype=float) @ np.array([0.2126, 0.7152, 0.0722])
        y, x = np.nonzero(luma > 220)
        if not len(x):
            raise ValueError(f"no bright solar disk in {backend} at hour {hour}")
        centres[backend] = np.average(
            np.stack((x + 0.5, y + 0.5), axis=-1), axis=0, weights=luma[y, x]
        )
    solar_centres[str(hour)] = {
        "centres_xy_px": {name: centre.tolist() for name, centre in centres.items()},
        "separation_px": float(np.linalg.norm(centres["GLSL"] - centres["EEVEE"])),
    }
(root / "solar-centres.json").write_text(json.dumps(solar_centres, indent=2) + "\n")
