"""Measure displayed fog differences and centre-ray optical depths."""

import argparse
import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import numpy as np
from outshine import WeatherSeries
from outshine.rendering.water_reflection import camera_axes
from outshine.weather.air_profile import EARTH_RADIUS_KM
from outshine.world.scene import ReferenceScene
from PIL import Image

MANIFEST = Path("lib/tests/fixtures/weather/innsbruck-2026-01-31-fog.json")
RENDER_ROOT = Path("build/shots/2375/innsbruck-fog/pinned")
PROBES = {
    "upper_sky": (640, 90),
    "valley_horizon": (822, 450),
    "left_slope": (275, 432),
    "near_river": (350, 656),
    "city_blocks": (762, 553),
    "opposite_bank": (448, 604),
    "right_hillside": (1016, 417),
}


def ray_intersection(triangles, eye, direction):
    first, second, third = triangles.transpose(1, 0, 2)
    edge1, edge2 = second - first, third - first
    cross = np.cross(direction, edge2)
    det = (edge1 * cross).sum(axis=1)
    inverse = np.divide(1, det, out=np.zeros_like(det), where=np.abs(det) > 1e-8)
    offset = eye - first
    u = (offset * cross).sum(axis=1) * inverse
    q = np.cross(offset, edge1)
    v = q @ direction * inverse
    distance = (edge2 * q).sum(axis=1) * inverse
    hits = (u >= 0) & (v >= 0) & (u + v <= 1) & (distance > 0)
    return float(distance[hits].min()) if hits.any() else float("inf")


def optical_probe(world, direction, segment_km=None):
    altitude_km = (world.eye[2] + world.source.datum) * 0.001
    radius = EARTH_RADIUS_KM + altitude_km
    layer = world.ground_fog
    if segment_km is None:
        offset = layer.top_km - altitude_km
        radial = offset * (2 * radius + offset)
        vertical = radius * direction[2]
        discriminant = vertical**2 + radial
        segment_km = (
            float(np.clip(np.sqrt(discriminant) - vertical, 0.0, 240.0))
            if discriminant > 0
            else 0.0
        )
    reach = segment_km * (np.arange(16384) + 0.5) / 16384
    shift_sq = reach * (reach + 2 * radius * direction[2])
    height_km = altitude_km + shift_sq / (radius + np.sqrt(radius**2 + shift_sq))
    z = (height_km - layer.bottom_km) / (layer.top_km - layer.bottom_km)
    density = np.clip(z / 0.18, 0, 1) - np.clip((z - 0.58) / 0.42, 0, 1)
    return float(np.exp(-density.mean() * layer.extinction_per_km * segment_km))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renders", type=Path, default=RENDER_ROOT)
    parser.add_argument("--pins", type=Path)
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    args = parser.parse_args()
    manifest = json.loads(MANIFEST.read_text())
    capture = manifest["captures"][0]
    clock = datetime.fromisoformat(capture["utc"])
    series = WeatherSeries(**manifest["series"])
    camera = manifest["camera"]
    pin = args.pins or (args.renders / "geometry-pins.json")
    place = camera | {
        "id": "innsbruck-morning-mist",
        "utc": clock.isoformat(),
        "weather": "overcast",
        "observed_weather": asdict(series.at(clock)),
    }
    config = {
        "source_cache": str(args.cache.resolve()),
        "source_snapshot": manifest["source_snapshot"],
        "eye_height_m": 1.7,
        "vertical_fov_deg": camera["vertical_fov_deg"],
        "seed": 2083,
        "utc": place["utc"],
        "source_pins": json.loads(pin.read_text()),
    }
    world = ReferenceScene(place, config)
    right, up = camera_axes(world.look)
    rays = {}
    for key, (x, y) in PROBES.items():
        direction = (
            world.look
            + (x + 0.5 - 640) / world.focal * right
            + (360 - y - 0.5) / world.focal * up
        )
        rays[key] = direction / np.linalg.norm(direction)
    distances = dict.fromkeys(rays, float("inf"))
    materials = dict.fromkeys(rays)
    for material, verts, faces in world.surfaces():
        indices = np.asarray(faces, dtype=np.intp)
        if not indices.size:
            continue
        if indices.shape[1] == 4:
            indices = indices[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
        triangles = np.asarray(verts)[indices]
        for key, ray in rays.items():
            reach = ray_intersection(triangles, world.eye, ray)
            if reach < distances[key]:
                distances[key], materials[key] = reach, material

    results = {}
    for key, (x, y) in PROBES.items():
        distance_m = distances[key] if np.isfinite(distances[key]) else None
        row = {
            "pixel": [x, y],
            "distance_m": distance_m,
            "surface": materials[key],
            "fog_transmission": optical_probe(
                world, rays[key], distance_m * 0.001 if distance_m is not None else None
            ),
        }
        for backend in ("glsl", "blender"):
            for mode, suffix in (("fog", ""), ("control", "-control")):
                image_path = args.renders / backend / (place["id"] + suffix + ".png")
                if image_path.is_file():
                    with Image.open(image_path) as image:
                        crop = np.asarray(
                            image.convert("RGB").crop((x - 6, y - 6, x + 7, y + 7))
                        )
                    row[f"{backend}_{mode}_luma"] = float(
                        np.median(crop @ [0.2126, 0.7152, 0.0722])
                    )
        results[key] = row
    data = {
        "time": clock.isoformat(),
        "weather": asdict(series.at(clock)),
        "probes": results,
    }
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
