"""Render the pinned development fog time and its atmospheric controls."""

import argparse
import json
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path

from outshine import WeatherSeries
from outshine.rendering.glsl import export_sky
from outshine.rendering.image import gl_context, render_scene
from outshine.world.scene import ReferenceScene

MANIFEST = Path("lib/tests/fixtures/weather/innsbruck-2026-01-31-fog.json")
DEFAULT_OUTPUT = Path("build/shots/2375/innsbruck-fog/pinned")
DEFAULT_BLENDER = Path("build/2086-tools/blender-5.2.5-linux-x64/blender")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    parser.add_argument("--blender", type=Path, default=DEFAULT_BLENDER)
    parser.add_argument("--pins", type=Path)
    parser.add_argument(
        "--backend", nargs="+", choices=("glsl", "blender"), default=("glsl", "blender")
    )
    parser.add_argument(
        "--site-only", action="store_true", help="Write geometry receipt pins"
    )
    parser.add_argument("--skip-existing", action="store_true")
    args = parser.parse_args()
    manifest = json.loads(MANIFEST.read_text())
    series = WeatherSeries(**manifest["series"])
    camera = manifest["camera"]
    prefix = "innsbruck"
    config = {
        "source_cache": str(args.cache.resolve()),
        "source_snapshot": manifest["source_snapshot"],
        "eye_height_m": 1.7,
        "vertical_fov_deg": camera["vertical_fov_deg"],
        "seed": 2083,
    }
    out = args.output.resolve()
    pins = args.pins or (out / "geometry-pins.json")
    for capture in manifest["captures"]:
        clock = datetime.fromisoformat(capture["utc"])
        observed = series.at(clock)
        view = camera | {
            "id": f"{prefix}-{capture['id']}",
            "utc": clock.isoformat(),
            "weather": "overcast",
            "observed_weather": asdict(observed),
        }
        config["utc"] = view["utc"]
        if args.site_only:
            pins.parent.mkdir(parents=True, exist_ok=True)
            world = ReferenceScene(view, config)
            receipts = {row["url"]: row["sha256"] for row in world.source_receipts}
            pins.write_text(json.dumps(receipts, indent=2, sort_keys=True) + "\n")
            return
        config["source_pins"] = json.loads(pins.read_text())
        sky_dir = out / "sky"
        sky_path = sky_dir / f"{view['id']}-sky.npz"
        if not args.skip_existing or not sky_path.is_file():
            with gl_context() as ctx:
                export_sky(ctx, view, config, sky_dir)

        views = [(view, view["id"])]
        if observed.fog_extinction_per_km:
            without_fog = replace(observed, fog_extinction_per_km=0)
            views.append(
                (
                    view | {"observed_weather": asdict(without_fog)},
                    view["id"] + "-control",
                )
            )
        for backend in args.backend:
            for scene, name in views:
                target = out / backend / f"{name}.png"
                if not args.skip_existing or not target.is_file():
                    render_scene(
                        scene,
                        config,
                        target,
                        backend=backend,
                        sky_dir=sky_dir,
                        blender=args.blender.resolve(),
                    )


if __name__ == "__main__":
    main()
