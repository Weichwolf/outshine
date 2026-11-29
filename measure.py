"""Measure matched display patches and calibrated Hipparcos point flux."""

import argparse
import json
from datetime import datetime
from math import radians, tan
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from legacy_stars import visible_stars as legacy_visible_stars
from outshine.rendering.stars import _pixel_solid_angle, visible_stars
from outshine.rendering.water_reflection import camera_axes
from outshine.world.celestial import celestial_bodies
from outshine.world.scene import direction
from outshine.world.stars import hipparcos_catalog, stellar_directions
from PIL import Image
from replay import camera_case
from replay_photo import FIXTURE

WHITE = {"Sirius": 32349, "Betelgeuse": 27989, "Rigel": 24436, "Alnitak": 26727}
CRUX = {"Acrux": 60718, "Mimosa": 62434, "Gacrux": 61084, "Imai": 59747}
ORION = {
    "Betelgeuse": 27989,
    "Rigel": 24436,
    "Alnitak": 26727,
    "Alnilam": 26311,
    "Mintaka": 25930,
}
LUMA = (0.2126, 0.7152, 0.0722)


def case_pose(shots, case):
    if case == "belfort-orion":
        record = json.loads(FIXTURE.read_text())
        view = record["camera"] | {"utc": record["photo"]["utc"]}
    else:
        view, _ = camera_case(case, 15)
    with np.load(shots / "sky" / f"{case}-sky.npz", allow_pickle=False) as sky:
        eye_m = sky["eye_m"].item()
    body = celestial_bodies(
        view["latitude"], view["longitude"], eye_m, datetime.fromisoformat(view["utc"])
    )
    return SimpleNamespace(
        celestial=body,
        sun=body.sun.direction,
        look=direction(view["heading_deg"], view["pitch_deg"]),
        focal=360 / tan(radians(view["vertical_fov_deg"] / 2)),
        eye=(0.0, 0.0, eye_m),
        source=SimpleNamespace(datum=0.0),
        aerosol_extinction=0.0,
        clouds=None,
    )


def projected(world, stars):
    catalogue = hipparcos_catalog()
    entries = catalogue[np.searchsorted(catalogue["hip"], list(stars.values()))]
    local = stellar_directions(world.celestial.astrom, entries)
    right, up = camera_axes(world.look)
    names = list(stars)
    pixels = (
        np.array([640, 360])
        + world.focal
        * np.column_stack((local @ right, -(local @ up)))
        / (local @ world.look)[:, None]
    )
    return zip(names, pixels, strict=True)


def display_stats(path, points):
    with Image.open(path) as image:
        rgb = np.asarray(image.convert("RGB"), dtype=float)
    luma = rgb @ LUMA
    values = {}
    for name, point in points:
        x, y = point.astype(int)
        if not (5 <= x < 1275 and 5 <= y < 715):
            continue
        patch = luma[y - 4 : y + 5, x - 4 : x + 5]
        sky = float(np.median(patch))
        peak = float(patch.max())
        values[name] = {
            "expected_pixel": point.tolist(),
            "local_sky_code": sky,
            "peak_minus_background": peak - sky,
            "peak_relative_to_background_plus_one": (peak + 1) / (sky + 1),
        }
    return values


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("shots", type=Path)
    args = cli.parse_args()
    cases = {
        "white-sands": WHITE,
        "karekare": CRUX,
        "karekare-bright": CRUX,
        "karekare-cloud": CRUX,
        "belfort-orion": ORION,
    }
    report = {}
    for name, stars in cases.items():
        world = case_pose(args.shots, name)
        report[name] = {
            engine: display_stats(
                args.shots / engine / f"{name}.png", projected(world, stars)
            )
            for engine in ("glsl", "blender")
        }
    world = case_pose(args.shots, "white-sands")
    original = legacy_visible_stars(world).radiance
    calibrated = visible_stars(world).radiance
    y, x = np.indices(calibrated.shape[:2])
    area = _pixel_solid_angle(x - 640, y - 360, world.focal)
    report["white_sands_top_of_view_integrated_starlight"] = {
        "previous": float(np.sum((original @ LUMA) * area)),
        "calibrated": float(np.sum((calibrated @ LUMA) * area)),
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
