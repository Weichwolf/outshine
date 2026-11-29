"""Compose the opened star controls and align the dated mosaic to the reference crop."""

import argparse
import json
from math import cos, radians, sin
from pathlib import Path

from PIL import Image, ImageDraw
from replay_photo import FIXTURE


def sheet(path, rows, size):
    w, h = size
    image = Image.new("RGB", (w * len(rows[0]), (h + 24) * len(rows)), "#151515")
    labels = ImageDraw.Draw(image)
    for y, row in enumerate(rows):
        for x, (label, view) in enumerate(row):
            offset = x * w, y * (h + 24)
            labels.text((offset[0] + 8, offset[1] + 7), label, fill="white")
            image.paste(
                view.resize(size, Image.Resampling.LANCZOS), (offset[0], offset[1] + 24)
            )
    image.save(path)


def rendered(shots, engine, name):
    return Image.open(shots / engine / f"{name}.png").convert("RGB")


def aligned_photo(path):
    source = Image.open(path).convert("RGB")
    w, h = source.size
    render_height = 720
    crop_width = round(w * render_height / h)
    scale = h / render_height
    record = json.loads(FIXTURE.read_text())
    angle = radians(record["projection_fit"]["photo_roll_deg"])
    c, s = scale * cos(angle), scale * sin(angle)
    image = source.transform(
        (crop_width, render_height),
        Image.Transform.AFFINE,
        (
            c,
            -s,
            (w - c * crop_width + s * render_height) / 2,
            s,
            c,
            (h - s * crop_width - c * render_height) / 2,
        ),
        resample=Image.Resampling.BICUBIC,
    )
    return image


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("shots", type=Path)
    cli.add_argument("photo", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    engines = (("glsl", "GLSL"), ("blender", "EEVEE"))
    sheet(
        args.output / "white-sands-orion.png",
        [
            [
                (label + " / +15 EV", rendered(args.shots, engine, "white-sands"))
                for engine, label in engines
            ]
        ],
        (768, 432),
    )
    sheet(
        args.output / "karekare-crux-controls.png",
        [
            [
                (label + " / " + title, rendered(args.shots, engine, name))
                for name, title in (
                    ("karekare", "clear"),
                    ("karekare-bright", "18 mag/arcsec2"),
                    ("karekare-cloud", "overcast"),
                )
            ]
            for engine, label in engines
        ],
        (576, 324),
    )
    reference = aligned_photo(args.photo)
    ref_width = reference.width
    origin = (1280 - ref_width) // 2
    images = [("Thomas Bresson / rotated and cropped / CC BY 2.0", reference)]
    for engine, label in engines:
        image = rendered(args.shots, engine, "belfort-orion")
        images.append(
            (
                label + " / EXIF +15.03 EV",
                image.crop((origin, 0, origin + ref_width, 720)),
            )
        )
    sheet(args.output / "belfort-orion-comparison.png", [images], (624, 600))


if __name__ == "__main__":
    main()
