"""Replay the Cape Point panorama sector with measured aerosol and its control."""

import argparse
import json
from dataclasses import asdict, replace
from datetime import datetime
from math import atan2, degrees, hypot
from pathlib import Path

from outshine.rendering.glsl import export_sky
from outshine.rendering.image import gl_context, render_scene
from outshine.world.scene import ReferenceScene

from lib.tests.fixtures.weather.era5 import load_era5_series

RECEIPT = Path("lib/tests/fixtures/weather/cape-point-2017-09-06-haze.json")
SOURCE = Path("lib/tests/fixtures/vegetation/cape-point.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("build/shots/2375/cape-point-aerosol/initial"),
    )
    parser.add_argument(
        "--backend", nargs="+", choices=("glsl", "blender"), default=("glsl", "blender")
    )
    parser.add_argument(
        "--blender",
        type=Path,
        default=Path("build/2086-tools/blender-5.2.5-linux-x64/blender"),
    )
    parser.add_argument(
        "--pins",
        type=Path,
        default=Path("/tmp/outshine-2375-cape-point-geometry-pins.json"),
    )
    parser.add_argument("--pin", action="store_true")
    parser.add_argument("--skip-existing", action="store_true")
    parser.add_argument(
        "--variant",
        nargs="+",
        choices=("measured", "zero"),
        default=("measured", "zero"),
    )
    args = parser.parse_args()
    receipt = json.loads(RECEIPT.read_text())
    capture = receipt["capture"]
    time = datetime.fromisoformat(capture["utc"])
    config = json.loads(SOURCE.read_text())
    config.pop("source_pins", None)
    config["source_cache"] = str(Path("build/vegetation-pilot-sources").resolve())
    config["utc"] = time.isoformat()
    config["seed"] = capture["scene_seed"]
    camera = capture["camera"]
    config["vertical_fov_deg"] = camera["vertical_fov_deg"]
    view = camera | {
        "id": "cape-point-reference",
        "utc": time.isoformat(),
        "weather": "broken-cloud",
    }
    if args.pin:
        world = ReferenceScene(view, config)
        pins = {row["url"]: row["sha256"] for row in world.source_receipts}
        args.pins.write_text(json.dumps(pins, indent=2, sort_keys=True) + "\n")
        print(
            json.dumps(
                {"source_count": len(pins), "eye_m": world.eye[2] + world.source.datum}
            ),
            flush=True,
        )
        return
    config["source_pins"] = json.loads(args.pins.read_text())
    observed = load_era5_series(RECEIPT).at(time)
    aerosol = receipt["aerosol"]
    east, north = observed.wind_east_m_s, observed.wind_north_m_s
    view["water_wind"] = {
        "speed_m_s": hypot(east, north),
        "towards_deg": degrees(atan2(east, north)) % 360,
    }
    output = args.output.resolve()
    sky_dir = output / "sky"
    for label in args.variant:
        depth = aerosol["optical_depth_550"] if label == "measured" else 0.0
        state = replace(
            observed,
            aerosol_optical_depth_550=depth,
            aerosol_elevation_m=aerosol["elevation_m"],
        )
        place = view | {"id": f"cape-point-{label}", "observed_weather": asdict(state)}
        sky = sky_dir / (place["id"] + "-sky.npz")
        if not args.skip_existing or not sky.is_file():
            with gl_context() as context:
                export_sky(context, place, config, sky_dir)
        for backend in args.backend:
            target = output / backend / (place["id"] + ".png")
            if not args.skip_existing or not target.is_file():
                render_scene(
                    place,
                    config,
                    target,
                    backend=backend,
                    blender=args.blender.resolve(),
                    sky_dir=sky_dir,
                )


if __name__ == "__main__":
    main()
