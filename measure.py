"""Report displayed luma in the direct Moon control pairs."""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

REGIONS = {
    "white-sands-moonlit": {
        "yucca_shadow": (240, 364, 260, 368),
        "sand_north_of_shadow": (240, 348, 260, 352),
        "lower_half": (0, 360, 1280, 720),
    },
    "cape-point-moon-reflection": {
        "offshore_glint": (600, 360, 680, 600),
        "glint_peak": (629, 378, 630, 379),
    },
}
CONTROLS = {
    "white-sands-moonlit": "white-sands-moon-beam-zero",
    "cape-point-moon-reflection": "cape-point-moon-beam-zero",
}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("shots", type=Path)
    args = cli.parse_args()
    records = []
    for backend in ("glsl", "blender"):
        for case, regions in REGIONS.items():
            for frame in (case, CONTROLS[case]):
                with Image.open(args.shots / backend / f"{frame}.png") as image:
                    luma = np.asarray(image.convert("RGB"), dtype=float) @ [
                        0.2126,
                        0.7152,
                        0.0722,
                    ]
                for name, bounds in regions.items():
                    x0, y0, x1, y1 = bounds
                    levels = np.quantile(luma[y0:y1, x0:x1], [0.5, 0.99, 1.0])
                    records.append(
                        {
                            "backend": backend,
                            "frame": frame,
                            "region": name,
                            "pixel_bounds": bounds,
                            "median_p99_max_displayed_luma": levels.round(2).tolist(),
                        }
                    )
    print(json.dumps(records, indent=2))


if __name__ == "__main__":
    main()
