"""Export or replay identical overcast cameras at three Karekare Sun elevations."""

import argparse
from pathlib import Path

from outshine.rendering.glsl import export_sky
from outshine.rendering.image import gl_context, render_scene
from replay import BLENDER, camera_case

CASES = {
    "karekare-twilight": ("2025-05-27T18:55:00Z", 8.0),
    "karekare-dawn": ("2025-05-27T19:23:00Z", 4.0),
    "karekare-day": ("2025-05-28T00:00:00Z", 0.0),
}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--stage", choices=("sky", "render", "both"), default="both")
    cli.add_argument(
        "--backend", nargs="+", choices=("glsl", "blender"), default=("glsl", "blender")
    )
    cli.add_argument("--case", nargs="+", choices=CASES, default=tuple(CASES))
    cli.add_argument("--blender", type=Path, default=BLENDER)
    args = cli.parse_args()
    root = args.output.resolve()
    sky_dir = root / "sky"
    for case in args.case:
        utc, exposure = CASES[case]
        view, config = camera_case("karekare-cloud", exposure)
        view.update(id=case, utc=utc)
        config["utc"] = utc
        if args.stage != "render":
            with gl_context() as ctx:
                export_sky(ctx, view, config, sky_dir)
        if args.stage != "sky":
            for backend in args.backend:
                render_scene(
                    view,
                    config,
                    root / backend / f"{case}.png",
                    backend=backend,
                    blender=args.blender.resolve(),
                    sky_dir=sky_dir,
                )


if __name__ == "__main__":
    main()
