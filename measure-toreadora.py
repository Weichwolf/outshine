"""Measure the fixed Toreadora wet and dry surface comparisons."""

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
    site = load_sites()["ec-cajas-laguna-toreadora"]
    view, config = next(site_views(site, load_catalog(), vegetation_sites()))
    clock = "2023-08-21T21:58:44Z"
    series = load_era5_series(PILOT.with_name("toreadora-2023-08-21-era5.json"))
    state = series.at(datetime.fromisoformat(clock))
    view |= {"utc": clock, "observed_weather": asdict(state)}
    config |= {
        "vegetation_atlas": str(Path("build/vegetation-atlas/toreadora").resolve())
    }
    world = ReferenceScene(view, config)
    right, up = camera_axes(world.look)
    probes = {
        "sky": (485, 80),
        "near": (960, 640),
        "lake": (525, 387),
        "ridge": (930, 100),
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
            row["rain_transmission"] = float(
                np.exp(-density.mean() * layer.extinction_per_km * depth_km)
            )
        for backend in ("glsl", "blender"):
            for condition, suffix in (("rain", ""), ("dry", "-dry")):
                path = Path(
                    f"build/shots/2375/timed-toreadora/{backend}/Toreadora-Stand-20230821T215844Z{suffix}.png"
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
    for time in ("2023-08-21T21:43:44Z", clock, "2023-08-21T22:13:44Z"):
        sample = series.at(datetime.fromisoformat(time))
        sequence[time] = asdict(sample)
    print(json.dumps({"probes": results, "weather_sequence": sequence}, indent=2))


if __name__ == "__main__":
    main()
