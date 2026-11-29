"""Replay the White Sands moonrise and isolated overnight moonlight controls."""

import argparse
import json
from pathlib import Path

import numpy as np
from outshine.rendering.glsl import export_sky
from outshine.rendering.image import gl_context, render_scene
from outshine.world.scene import ReferenceScene

from lib.tests.fixtures.vegetation.catalog import load_sites, site_views
from lib.tests.fixtures.vienna.catalog import load_catalog

MANIFEST = Path("lib/tests/fixtures/weather/white-sands-2016-moonlight.json")
OUTPUT = Path("build/shots/1965/white-sands-moonlight")
ATLAS = Path("build/vegetation-atlas/weather-white-sands-ground-shadow")
BLENDER = Path("build/2086-tools/blender-5.2.5-linux-x64/blender")


def capture_case(document, pins):
    _, config = next(
        iter(site_views(load_sites()[document["site_id"]], load_catalog()))
    )
    config = config.copy()
    config.pop("source_pins")
    photo = document["photo"]
    view = photo["camera"] | {
        "id": "white-sands-moonrise",
        "weather": "clear",
        "utc": photo["utc"],
        "exposure_ev": photo["exposure_ev"],
    }
    config.update(utc=photo["utc"], vertical_fov_deg=view["vertical_fov_deg"])
    if pins.is_file():
        config["source_pins"] = json.loads(pins.read_text())
    else:
        scene = ReferenceScene(view, config)
        receipts = {row["url"]: row["sha256"] for row in scene.source_receipts}
        pins.parent.mkdir(parents=True, exist_ok=True)
        pins.write_text(json.dumps(receipts, indent=2, sort_keys=True) + "\n")
        config["source_pins"] = receipts
        print(
            json.dumps(
                {
                    "capture_eye_m": scene.eye[2] + scene.source.datum,
                    "receipts": len(receipts),
                }
            ),
            flush=True,
        )
    return view, config


def night_case(document):
    record = document["night_control"]
    views = site_views(load_sites()[document["site_id"]], load_catalog())
    view, config = next(item for item in views if item[0]["id"] == record["view"])
    return (
        view
        | {
            "id": "white-sands-moonlit",
            "utc": record["utc"],
            "exposure_ev": record["exposure_ev"],
        },
        config | {"utc": record["utc"], "vegetation_atlas": str(ATLAS.resolve())},
    )


def water_case(document, pins):
    record = document["water_control"]
    site = load_sites()[record["site_id"]]
    _, config = next(iter(site_views(site, load_catalog())))
    config = config.copy()
    config.pop("source_pins")
    view = record["camera"] | {
        "id": "cape-point-moon-reflection",
        "weather": "clear",
        "utc": record["utc"],
        "exposure_ev": record["exposure_ev"],
    }
    config.update(utc=record["utc"], vertical_fov_deg=view["vertical_fov_deg"])
    if pins.is_file():
        config["source_pins"] = json.loads(pins.read_text())
    else:
        scene = ReferenceScene(view, config)
        receipts = {row["url"]: row["sha256"] for row in scene.source_receipts}
        pins.parent.mkdir(parents=True, exist_ok=True)
        pins.write_text(json.dumps(receipts, indent=2, sort_keys=True) + "\n")
        config["source_pins"] = receipts
    return view, config


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=OUTPUT)
    cli.add_argument("--pins", type=Path)
    cli.add_argument("--water-pins", type=Path)
    cli.add_argument("--blender", type=Path, default=BLENDER)
    cli.add_argument(
        "--backend", nargs="+", choices=("glsl", "blender"), default=("glsl", "blender")
    )
    cli.add_argument(
        "--case",
        nargs="+",
        choices=("night", "photo", "water"),
        default=("night", "photo", "water"),
    )
    cli.add_argument("--skip-existing", action="store_true")
    args = cli.parse_args()
    document = json.loads(MANIFEST.read_text())
    root = args.output.resolve()
    sky_dir = root / "sky"
    for case in args.case:
        if case == "night":
            view, config = night_case(document)
        elif case == "water":
            view, config = water_case(
                document, args.water_pins or (root / "water-pins.json")
            )
        else:
            view, config = capture_case(
                document, args.pins or (root / "geometry-pins.json")
            )
        sky = sky_dir / (view["id"] + "-sky.npz")
        if not args.skip_existing or not sky.is_file():
            with gl_context() as ctx:
                export_sky(ctx, view, config, sky_dir)
        views = [view]
        if case in ("night", "water"):
            control_id = (
                "white-sands-moon-beam-zero"
                if case == "night"
                else "cape-point-moon-beam-zero"
            )
            control = view | {"id": control_id}
            with np.load(sky) as archive:
                without = {k: archive[k] for k in archive.files}
            without["cloud_moon"] = 0.0
            np.savez(sky_dir / (control["id"] + "-sky.npz"), **without)
            views.append(control)
        for backend in args.backend:
            for view in views:
                png = root / backend / (view["id"] + ".png")
                if not args.skip_existing or not png.is_file():
                    render_scene(
                        view,
                        config,
                        png,
                        backend=backend,
                        blender=args.blender.resolve(),
                        sky_dir=sky_dir,
                    )


if __name__ == "__main__":
    main()
