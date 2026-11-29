"""Compare approximate displayed sea-horizon contrast in a photograph and renders."""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

LUMA = [0.2126, 0.7152, 0.0722]


def bands(path, rows, separation):
    with Image.open(path) as image:
        rgb = np.asarray(image.convert("RGB"), dtype=float)
    x = rgb.shape[1] // 2
    profile = np.median(rgb[:, x - 28 : x + 29] @ LUMA, axis=1)
    low, high = rows
    edge = low + int(np.argmin(np.diff(profile[low:high]))) + 1
    above = float(np.median(profile[edge - separation - 3 : edge - separation + 4]))
    below = float(np.median(profile[edge + separation - 3 : edge + separation + 4]))
    return {
        "edge_row": edge,
        "sky_luma": above,
        "water_luma": below,
        "michelson_contrast": abs(above - below) / (above + below),
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--photo", type=Path, required=True)
    cli.add_argument(
        "--renders",
        type=Path,
        default=Path("build/shots/2375/cape-point-aerosol/final"),
    )
    args = cli.parse_args()
    result = {"panorama": bands(args.photo, (32, 60), 7)}
    for backend in ("glsl", "blender"):
        for variant in ("measured", "zero"):
            frame = args.renders / backend / f"cape-point-{variant}.png"
            result[f"{backend}_{variant}"] = bands(frame, (80, 105), 15)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
