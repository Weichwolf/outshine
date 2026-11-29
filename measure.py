"""Measure the lunar sky radiance and direct-beam-zero rendered controls."""

import argparse
import json
from pathlib import Path

import numpy as np
from outshine.rendering.sky_environment import sample_radiance
from PIL import Image

LUMA = (0.2126, 0.7152, 0.0722)


def display_samples(path):
    with Image.open(path) as image:
        luma = np.asarray(image.convert("RGB"), dtype=float) @ LUMA
    return {
        "sky_patch": float(np.median(luma[55:115, 550:730])),
        "sand_patch": float(np.median(luma[348:352, 240:260])),
        "yucca_shadow": float(np.median(luma[364:368, 240:260])),
        "lower_half": float(np.median(luma[360:])),
    }


def archived_samples(directory, file):
    with np.load(directory / "sky" / f"{file}-sky.npz", allow_pickle=False) as sky:
        near_moon = sky["moon_enu"]
        opposite = near_moon * [-1, -1, 1]
        zenith = (0.0, 0.0, 1.0)
        radiance = sample_radiance(sky["radiance"], [near_moon, opposite, zenith])
        return {
            "lunar_irradiance": float(sky.get("lunar_irradiance", 0.0)),
            "near_moon_sky_luma": float(radiance[0] @ LUMA),
            "opposite_azimuth_at_same_elevation_luma": float(radiance[1] @ LUMA),
            "zenith_luma": float(radiance[2] @ LUMA),
        }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("current", type=Path)
    cli.add_argument("previous", type=Path)
    args = cli.parse_args()
    cases = {
        "clear_lunar_sky": (args.current, "white-sands-moon-beam-zero"),
        "clear_solar_only": (args.previous, "white-sands-moon-beam-zero"),
        "overcast_lunar_sky": (args.current, "white-sands-overcast-lunar-sky"),
        "overcast_solar_only": (args.current, "white-sands-overcast-solar-only"),
    }
    result = {}
    for case, (directory, file) in cases.items():
        result[case] = {
            "scene_linear_sky": archived_samples(directory, file),
            "displayed_luma": {
                renderer: display_samples(directory / renderer / f"{file}.png")
                for renderer in ("glsl", "blender")
            },
        }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
