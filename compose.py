"""Build the visual sheets from final clear and overcast control frames."""

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps


def compose(path, rows):
    width, height, label_height = 720, 405, 24
    sheet = Image.new("RGB", (2 * width, len(rows) * (height + label_height)))
    draw = ImageDraw.Draw(sheet)
    for row, items in enumerate(rows):
        for column, (label, source) in enumerate(items):
            x, y = column * width, row * (height + label_height)
            draw.text((x + 10, y + 4), label, fill="white")
            with Image.open(source) as image:
                pane = ImageOps.fit(image.convert("RGB"), (width, height))
            sheet.paste(pane, (x, y + label_height))
    sheet.save(path)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("current", type=Path)
    cli.add_argument("previous", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--photo", type=Path, required=True)
    args = cli.parse_args()
    name = "white-sands-moon-beam-zero.png"
    compose(
        args.output / "clear-diffuse-controls.png",
        [
            [
                (f"{label}, solar sky", args.previous / engine / name),
                (f"{label}, solar and lunar sky", args.current / engine / name),
            ]
            for label, engine in (("GLSL", "glsl"), ("EEVEE", "blender"))
        ],
    )
    compose(
        args.output / "overcast-diffuse-controls.png",
        [
            [
                (
                    f"{label}, solar sky",
                    args.current / engine / "white-sands-overcast-solar-only.png",
                ),
                (
                    f"{label}, solar and lunar sky",
                    args.current / engine / "white-sands-overcast-lunar-sky.png",
                ),
            ]
            for label, engine in (("GLSL", "glsl"), ("EEVEE", "blender"))
        ],
    )
    compose(
        args.output / "twilight-diffuse-comparison.png",
        [
            [
                ("US National Park Service, 20 June 2016", args.photo),
                ("EEVEE, +11.44 EV", args.current / "blender/white-sands-moonrise.png"),
            ],
            [
                ("GLSL, +11.44 EV", args.current / "glsl/white-sands-moonrise.png"),
                (
                    "EEVEE, direct Moon at +14 EV",
                    args.current / "blender/white-sands-moonlit.png",
                ),
            ],
        ],
    )


if __name__ == "__main__":
    main()
