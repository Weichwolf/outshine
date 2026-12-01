"""Render a dated 24-hour weather comparison from pinned geodetic inputs."""

import argparse
import hashlib
import json
from dataclasses import asdict
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from outshine.rendering.image import gl_context, render_scene
from outshine.rendering.sky_environment import environment_path

from .era5 import load_era5_series


def hourly_times(manifest, sequence):
    """Verify the dated observations against consecutive local and UTC hours."""
    midnight = datetime.combine(
        date.fromisoformat(sequence["local_date"]),
        time.min,
        ZoneInfo(manifest["timezone"]),
    )
    times = [(midnight + timedelta(hours=hour)).astimezone(UTC) for hour in range(25)]
    if any(b - a != timedelta(hours=1) for a, b in pairwise(times)):
        raise ValueError("the selected day must contain 24 consecutive clock hours")
    declared = [
        datetime.fromisoformat(capture["utc"]) for capture in sequence["photos"]
    ]
    if declared != times[:-1]:
        raise ValueError(
            "the photos must cover the 24 local hours in chronological order"
        )
    return times[:-1]


def weather_series(path, sequence):
    receipt = path.parent / sequence["era5_receipt"]
    with receipt.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != sequence["era5_sha256"]:
        raise ValueError(f"weather receipt SHA-256 mismatch in {receipt}")
    return load_era5_series(receipt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--sequence", action="append")
    parser.add_argument("--hour", type=int, action="append", choices=range(24))
    parser.add_argument("--backend", choices=("glsl", "blender"), action="append")
    parser.add_argument("--blender", type=Path)
    parser.add_argument(
        "--linear", action="store_true", help="write scene-linear RGB NPY"
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    args = parser.parse_args()

    manifest = json.loads(args.manifest.read_text())
    sequences = manifest["sequences"]
    selection = list(dict.fromkeys(args.sequence or sequences))
    if unknown := set(selection) - sequences.keys():
        parser.error(f"unknown sequence {', '.join(sorted(unknown))}")
    pins = args.manifest.parent / manifest["source_pins"]
    config = {
        "source_pins": json.loads(pins.read_text()),
        "source_snapshot": manifest["source_snapshot"],
        "source_cache": str(args.cache.resolve()),
        "vertical_fov_deg": manifest["camera"]["vertical_fov_deg"],
        "eye_height_m": 1.7,
        "seed": manifest["seed"],
    }
    hours = list(dict.fromkeys(args.hour or range(24)))
    backends = list(dict.fromkeys(args.backend or ("glsl", "blender")))
    suffix = ".npy" if args.linear else ".png"
    from outshine.rendering.glsl import export_sky
    from outshine.world.scene import prepare_view

    for name in selection:
        sequence = sequences[name]
        times = hourly_times(manifest, sequence)
        series = weather_series(args.manifest, sequence)
        directory = args.output / name
        for hour in hours:
            instant = times[hour]
            utc = instant.isoformat()
            view = manifest["camera"] | {
                "id": f"{manifest['site_id']}-{instant:%Y%m%dT%H%M%SZ}",
                "utc": utc,
                "observed_weather": asdict(series.at(instant)),
                "exposure_ev": sequence["exposure_ev"],
            }
            view_config = config | {"utc": utc}
            sky_dir = directory / "sky"
            archive = environment_path(sky_dir, view)
            if not archive.is_file():
                sky_dir.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(dir=sky_dir, prefix=".sky-") as staging:
                    staged = Path(staging)
                    with gl_context() as ctx:
                        export_sky(ctx, prepare_view(view, view_config), view, staged)
                    environment_path(staged, view).replace(archive)
            for backend in backends:
                render_scene(
                    view,
                    view_config,
                    directory / backend / (view["id"] + suffix),
                    backend=backend,
                    blender=args.blender,
                    sky_dir=sky_dir,
                    linear=args.linear,
                )


if __name__ == "__main__":
    main()
