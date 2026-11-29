"""Measure the fixed Kirigamine snowfall and no-precipitation controls."""

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import numpy as np
from outshine.rendering.water_reflection import camera_axes
from outshine.weather.air_profile import EARTH_RADIUS_KM
from outshine.world.scene import ReferenceScene
from PIL import Image

from lib.tests.fixtures.vegetation.catalog import load_sites as vegetation_sites
from lib.tests.fixtures.vienna.catalog import load_catalog
from lib.tests.fixtures.weather.catalog import PILOT, load_sites, site_views
from lib.tests.fixtures.weather.era5 import load_era5_series


def ray_hits(triangles, eye, ray):
    first, second, third = triangles.transpose(1, 0, 2)
    v1 = second - first
    v2 = third - first
    cross = np.cross(ray, v2)
    determinant = (v1 * cross).sum(axis=1)
    valid = np.abs(determinant) > 1e-8
    inverse = np.divide(1, determinant, out=np.zeros_like(determinant), where=valid)
    offset = eye - first
    u = (offset * cross).sum(axis=1) * inverse
    q = np.cross(offset, v1)
    v = q @ ray * inverse
    distance = (v2 * q).sum(axis=1) * inverse
    inside = valid & (u >= 0) & (v >= 0) & (u + v <= 1) & (distance > 0)
    return float(distance[inside].min()) if inside.any() else float("inf")


def main():
    site = load_sites()["jp-kirigamine-yashimagahara"]
    view, config = next(site_views(site, load_catalog(), vegetation_sites()))
    clock = "2025-03-03T02:30:00Z"
    series = load_era5_series(PILOT.with_name("kirigamine-2025-03-snow.json"))
    state = series.at(datetime.fromisoformat(clock))
    view |= {"utc": clock, "observed_weather": asdict(state)}
    world = ReferenceScene(view, config)
    right, up = camera_axes(world.look)
    probes = {
        "sky": (882, 84),
        "near": (640, 615),
        "mid": (525, 341),
        "hill": (245, 236),
    }
    rays = {}
    for label, (x, y) in probes.items():
        direction = (
            world.look
            + (x + 0.5 - 640) / world.focal * right
            + (360 - y - 0.5) / world.focal * up
        )
        rays[label] = direction / np.linalg.norm(direction)
    nearest = {label: (float("inf"), None) for label in rays}
    for material, verts, faces in world.surfaces():
        indices = np.asarray(faces, dtype=int)
        if not indices.size:
            continue
        if indices.shape[1] == 4:
            indices = indices[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
        triangles = np.asarray(verts, dtype=float)[indices]
        for label, ray in rays.items():
            reach = ray_hits(triangles, world.eye, ray)
            if reach < nearest[label][0]:
                nearest[label] = reach, material
    results = {}
    for label, (x, y) in probes.items():
        distance, material = nearest[label]
        row = {
            "pixel": [x, y],
            "surface": material,
            "distance_m": distance if np.isfinite(distance) else None,
        }
        if row["distance_m"] is not None:
            depth_km = distance / 1000
            s = depth_km * (np.arange(8192) + 0.5) / 8192
            radius = EARTH_RADIUS_KM + (world.eye[2] + world.source.datum) * 0.001
            height = (
                np.sqrt(radius**2 + 2 * radius * s * rays[label][2] + s * s)
                - EARTH_RADIUS_KM
            )
            layer = world.visibility_layers[-1]
            z = (height - layer.bottom_km) / (layer.top_km - layer.bottom_km)
            density = np.clip(z / 0.18, 0, 1) - np.clip((z - 0.58) / 0.42, 0, 1)
            row["snow_transmission"] = float(
                np.exp(-density.mean() * layer.extinction_per_km * depth_km)
            )
        for backend in ("glsl", "blender"):
            for condition, suffix in (("snow", ""), ("dry", "-dry")):
                path = Path(
                    f"build/shots/2375/kirigamine-snow/final/{backend}/Kirigamine-Bog-Overcast-20250303T023000Z{suffix}.png"
                )
                if path.is_file():
                    with Image.open(path) as image:
                        rgb = np.asarray(
                            image.convert("RGB").crop((x - 6, y - 6, x + 7, y + 7))
                        )
                    row[f"{backend}_{condition}_luma"] = float(
                        np.median(rgb @ [0.2126, 0.7152, 0.0722])
                    )
        results[label] = row
    sequence = {}
    for time in ("2025-03-01T04:25:00Z", "2025-03-03T00:00:00Z", clock):
        sample = series.at(datetime.fromisoformat(time))
        sequence[time] = asdict(sample)
    snowfall = {}
    for backend in ("glsl", "blender"):
        root = Path(f"build/shots/2375/kirigamine-snow/final/{backend}")
        normal = root / "Kirigamine-Bog-Overcast-20250303T023000Z.png"
        dry = root / "Kirigamine-Bog-Overcast-20250303T023000Z-dry.png"
        if normal.is_file() and dry.is_file():
            with Image.open(normal) as image:
                active = np.asarray(image.convert("RGB"), dtype=float)[:160]
            with Image.open(dry) as image:
                inactive = np.asarray(image.convert("RGB"), dtype=float)[:160]
            delta = np.abs(active - inactive).max(axis=-1)
            snowfall[backend] = {
                "top_160_rows_changed_by_3_or_more": int((delta >= 3).sum()),
                "largest_code_value_difference": int(delta.max()),
            }
    print(
        json.dumps(
            {
                "probes": results,
                "weather_sequence": sequence,
                "sky_flake_difference": snowfall,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
