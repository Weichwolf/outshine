"""Measure the effect of the Cape Point aerosol input with matched probes."""

import argparse
import json
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path

import numpy as np
from outshine.rendering.water_reflection import camera_axes
from outshine.weather.air_profile import (
    AEROSOL_HEIGHT_KM,
    EARTH_RADIUS_KM,
    direct_sun_transmission,
)
from outshine.world.scene import ReferenceScene
from PIL import Image

from lib.tests.fixtures.weather.era5 import load_era5_series

RECEIPT = Path("lib/tests/fixtures/weather/cape-point-2017-09-06-haze.json")
SOURCE = Path("lib/tests/fixtures/vegetation/cape-point.json")
LUMA = [0.2126, 0.7152, 0.0722]
PROBES = {
    "sky_above_horizon": (640, 75),
    "offshore_horizon": (640, 105),
    "open_ocean": (720, 215),
    "near_water": (640, 329),
    "foreground": (599, 477),
}


def first_hit(triangles, eye, ray):
    origin, second, third = triangles.transpose(1, 0, 2)
    side_a = second - origin
    side_b = third - origin
    normal = np.cross(ray, side_b)
    det = (side_a * normal).sum(axis=1)
    valid = np.abs(det) > 1e-8
    inverse = np.divide(1, det, out=np.zeros_like(det), where=valid)
    local = eye - origin
    u = (local * normal).sum(axis=1) * inverse
    q = np.cross(local, side_a)
    v = q @ ray * inverse
    distance = (side_b * q).sum(axis=1) * inverse
    hit = valid & (u >= 0) & (v >= 0) & (u + v <= 1) & (distance > 0)
    return float(distance[hit].min()) if hit.any() else float("inf")


def aerosol_fraction(world, ray_z, reach_m):
    distance_km = reach_m / 1000
    eye_km = (world.eye[2] + world.source.datum) * 0.001
    radius = EARTH_RADIUS_KM + eye_km
    s = distance_km * (np.arange(8192) + 0.5) / 8192
    radial_change = s * (s + 2 * radius * ray_z)
    altitude = eye_km + radial_change / (radius + np.sqrt(radius**2 + radial_change))
    mean = np.exp(-np.maximum(altitude, 0) / AEROSOL_HEIGHT_KM).mean()
    return float(np.exp(-mean * world.aerosol_extinction * distance_km))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--renders",
        type=Path,
        default=Path("build/shots/2375/cape-point-aerosol/final"),
    )
    parser.add_argument("--pins", type=Path, required=True)
    args = parser.parse_args()
    document = json.loads(RECEIPT.read_text())
    capture, observation = document["capture"], document["aerosol"]
    camera = capture["camera"]
    time = datetime.fromisoformat(capture["utc"])
    sample = replace(
        load_era5_series(RECEIPT).at(time),
        aerosol_optical_depth_550=observation["optical_depth_550"],
        aerosol_elevation_m=observation["elevation_m"],
    )
    config = json.loads(SOURCE.read_text())
    config.update(
        source_pins=json.loads(args.pins.read_text()),
        source_cache=str(Path("build/vegetation-pilot-sources").resolve()),
        utc=time.isoformat(),
        seed=capture["scene_seed"],
        vertical_fov_deg=camera["vertical_fov_deg"],
    )
    place = camera | {
        "id": "cape-point-measured",
        "utc": time.isoformat(),
        "weather": "broken-cloud",
        "observed_weather": asdict(sample),
    }
    world = ReferenceScene(place, config)
    right, up = camera_axes(world.look)
    rays = {}
    for label, (x, y) in PROBES.items():
        direction = (
            world.look
            + (x + 0.5 - 640) / world.focal * right
            + (360 - y - 0.5) / world.focal * up
        )
        rays[label] = direction / np.linalg.norm(direction)
    hits = {label: (float("inf"), None) for label in rays}
    for material, points, faces in world.surfaces():
        indices = np.asarray(faces, dtype=np.intp)
        if not indices.size:
            continue
        if indices.shape[1] == 4:
            indices = indices[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
        triangles = np.asarray(points, dtype=float)[indices]
        for label, ray in rays.items():
            reach = first_hit(triangles, world.eye, ray)
            if reach < hits[label][0]:
                hits[label] = (reach, material)

    eye = float(world.eye[2] + world.source.datum)
    sun_gain = np.asarray(world.direct_sun_transmission) / direct_sun_transmission(
        eye, world.sun[2], 0
    )
    result = {
        "timestamp": time.isoformat(),
        "eye_m": eye,
        "aerosol_sea_level_per_km": world.aerosol_extinction,
        "aerosol_only_direct_sun_fraction": sun_gain.tolist(),
        "sun_altitude_deg": float(np.rad2deg(np.arcsin(world.sun[2]))),
        "probes": {},
    }
    for label, (x, y) in PROBES.items():
        distance, material = hits[label]
        row = {"pixel": [x, y], "surface": material}
        if material is not None:
            row.update(
                distance_m=distance,
                aerosol_only_direct_fraction=aerosol_fraction(
                    world, rays[label][2], distance
                ),
            )
        for backend in ("glsl", "blender"):
            for variant in ("measured", "zero"):
                with Image.open(
                    args.renders / backend / f"cape-point-{variant}.png"
                ) as frame:
                    rgb = np.asarray(
                        frame.convert("RGB").crop((x - 6, y - 6, x + 7, y + 7))
                    )
                row[f"{backend}_{variant}_luma"] = float(np.median(rgb @ LUMA))
        result["probes"][label] = row

    with (
        np.load(args.renders / "sky/cape-point-measured-sky.npz") as measured,
        np.load(args.renders / "sky/cape-point-zero-sky.npz") as zero,
    ):
        np.testing.assert_array_equal(measured["clouds"], zero["clouds"])
        np.testing.assert_array_equal(measured["sun_enu"], zero["sun_enu"])
        np.testing.assert_allclose(measured["aerosol"], world.aerosol_extinction)
        np.testing.assert_allclose(zero["aerosol"], 0)
        np.testing.assert_allclose(measured["cloud_sun"], zero["cloud_sun"], atol=1e-7)
        result["cloud_sun_fraction"] = measured["cloud_sun"].item()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
