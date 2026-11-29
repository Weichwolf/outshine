"""Compare the two archive revisions and the matched EEVEE and GLSL views."""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageOps

LUMA = (0.2126, 0.7152, 0.0722)
ENGINES = (("glsl", "GLSL"), ("blender", "EEVEE"))


def image_at(directory, renderer, name):
    with Image.open(directory / renderer / f"{name}.png") as image:
        return image.convert("RGB")


def comparison(output, first, second, case, sample_from):
    sheet = Image.new("RGB", (1440, 858))
    labels = ImageDraw.Draw(sheet)
    report = {}
    for row, (engine, label) in enumerate(ENGINES):
        report[engine] = {}
        for col, (directory, stage) in enumerate(
            ((first, "before"), (second, "corrected"))
        ):
            x, y = col * 720, row * 429
            frame = image_at(directory, engine, case)
            ground = np.asarray(frame, dtype=float)[sample_from:] @ LUMA
            report[engine][stage] = {
                "ground_median": float(np.median(ground)),
                "ground_p95": float(np.quantile(ground, 0.95)),
            }
            labels.text((x + 10, y + 5), f"{label} / {stage}", fill="white")
            sheet.paste(frame.resize((720, 405), Image.Resampling.LANCZOS), (x, y + 24))
    sheet.save(output / f"{case}-comparison.png")
    return report


def archive_comparison(first, second, case):
    paths = [root / "sky" / f"{case}-sky.npz" for root in (first, second)]
    with (
        np.load(paths[0], allow_pickle=False) as old,
        np.load(paths[1], allow_pickle=False) as new,
    ):
        report = {}
        for stage, sky in (("before", old), ("corrected", new)):
            values = sky["radiance"] @ LUMA
            split = len(values) // 2
            report[stage] = {
                "upper_max": float(values[split:].max()),
                "lower_max": float(values[:split].max()),
            }
        keys = ("cloud_sun", "cloud_moon", "cloud_sun_map", "cloud_transmission")
        report["equal_cloud_transmission"] = {
            key: np.array_equal(old[key], new[key]) for key in keys if key in old
        }
    return report


def photo_comparison(photo, current, output):
    sheet = Image.new("RGB", (2160, 429))
    labels = ImageDraw.Draw(sheet)
    with Image.open(photo) as image:
        reference = image.convert("RGB")
    panes = [("US National Park Service photograph", reference)]
    panes.extend(
        (label, image_at(current, engine, "white-sands-moonrise"))
        for engine, label in ENGINES
    )
    for i, (label, image) in enumerate(panes):
        labels.text((i * 720 + 10, 5), label, fill="white")
        sheet.paste(ImageOps.fit(image, (720, 405)), (i * 720, 24))
    sheet.save(output / "white-sands-dated-twilight.png")


def moon_comparison(current, output):
    sheet = Image.new("RGB", (1440, 858))
    labels = ImageDraw.Draw(sheet)
    report = {}
    for row, (engine, title) in enumerate(ENGINES):
        report[engine] = {}
        for col, (case, label) in enumerate(
            (
                ("white-sands-moon-beam-zero", "diffuse sky"),
                ("white-sands-moonlit", "diffuse sky and direct Moon"),
            )
        ):
            frame = image_at(current, engine, case)
            sand = np.asarray(frame, dtype=float)[360:] @ LUMA
            report[engine][label] = float(np.median(sand))
            x, y = col * 720, row * 429
            labels.text((x + 10, y + 5), title + " / " + label, fill="white")
            sheet.paste(frame.resize((720, 405), Image.Resampling.LANCZOS), (x, y + 24))
    sheet.save(output / "white-sands-moonlight.png")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("karekare_before", type=Path)
    cli.add_argument("current", type=Path)
    cli.add_argument("photo", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    report = {}
    for case in ("karekare", "karekare-cloud"):
        report[case] = {
            "archive": archive_comparison(args.karekare_before, args.current, case),
            "display": comparison(
                args.output, args.karekare_before, args.current, case, 590
            ),
        }
    white_sands = args.current / "white-sands"
    report["white_sands_moonlight"] = moon_comparison(white_sands, args.output)
    photo_comparison(args.photo, white_sands, args.output)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
