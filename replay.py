"""Replay stellar photometry in the existing Northern and Southern Hemisphere views."""

import argparse
import json
from pathlib import Path

from outshine.rendering.glsl import export_sky
from outshine.rendering.image import gl_context, render_scene

from lib.tests.fixtures.vegetation.catalog import load_sites, site_views
from lib.tests.fixtures.vienna.catalog import load_catalog

HERE = Path(__file__).resolve().parent
BLENDER = Path("build/2086-tools/blender-5.2.5-linux-x64/blender")
CASES = {
    "white-sands": (
        "us-white-sands-dune-life",
        "WhiteSands-Stand",
        "2025-12-20T06:00:00Z",
        165.0,
        33.0,
        66.0,
    ),
    "karekare": (
        "nz-karekare-waitakere-ironsand",
        "Karekare-Stand",
        "2025-05-27T12:00:00Z",
        205.0,
        32.0,
        70.0,
    ),
    "karekare-bright": (
        "nz-karekare-waitakere-ironsand",
        "Karekare-Stand",
        "2025-05-27T12:00:00Z",
        205.0,
        32.0,
        70.0,
    ),
    "karekare-cloud": (
        "nz-karekare-waitakere-ironsand",
        "Karekare-Stand",
        "2025-05-27T12:00:00Z",
        205.0,
        32.0,
        70.0,
    ),
}


def camera_case(case, exposure):
    site, camera_id, utc, heading, pitch, fov = CASES[case]
    place, config = next(
        (v, c)
        for v, c in site_views(load_sites()[site], load_catalog())
        if v["id"] == camera_id
    )
    sky = "overcast" if case.endswith("cloud") else "clear"
    view = place | {
        "id": case,
        "utc": utc,
        "weather": sky,
        "heading_deg": heading,
        "pitch_deg": pitch,
        "vertical_fov_deg": fov,
        "exposure_ev": exposure,
    }
    pins = "karekare" if case.startswith("karekare") else case
    config = config | {
        "utc": utc,
        "vertical_fov_deg": fov,
        "source_pins": json.loads((HERE / f"{pins}-pins.json").read_text()),
    }
    if case == "karekare-bright":
        config["sky_brightness_mag_arcsec2"] = 18.0
    return view, config


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--blender", type=Path, default=BLENDER)
    cli.add_argument("--case", nargs="+", choices=CASES, default=tuple(CASES))
    cli.add_argument("--exposure", type=float, default=15.0)
    args = cli.parse_args()
    output = args.output.resolve()
    sky_dir = output / "sky"
    for case in args.case:
        view, config = camera_case(case, args.exposure)
        if case == "karekare-bright" and (sky_dir / "karekare-sky.npz").is_file():
            (sky_dir / "karekare-bright-sky.npz").write_bytes(
                (sky_dir / "karekare-sky.npz").read_bytes()
            )
        else:
            with gl_context() as ctx:
                export_sky(ctx, view, config, sky_dir)
        for backend in ("glsl", "blender"):
            render_scene(
                view,
                config,
                output / backend / f"{case}.png",
                backend=backend,
                blender=args.blender.resolve(),
                sky_dir=sky_dir,
            )


if __name__ == "__main__":
    main()
