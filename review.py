"""Measure the sky archives and lay out the matched full-scene reviews."""

import argparse
import json
from math import asin, degrees
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageOps

LUMA = (0.2126, 0.7152, 0.0722)
RENDERERS = (("glsl", "GLSL"), ("blender", "EEVEE"))
CAJAS = "Toreadora-Stand-20230821T215844Z"


def images(root, case):
    return [
        [root / version / backend / f"{case}.png" for version in ("before", "after")]
        for backend, _ in RENDERERS
    ]


def open_rgb(path):
    with Image.open(path) as image:
        return image.convert("RGB")


def image_comparison(paths, output):
    review = Image.new("RGB", (1440, 858))
    labels = ImageDraw.Draw(review)
    values = {}
    for row, ((backend, label), pair) in enumerate(zip(RENDERERS, paths, strict=True)):
        values[backend] = {}
        for col, (path, version) in enumerate(
            zip(pair, ("before", "after"), strict=True)
        ):
            frame = open_rgb(path)
            x, y = col * 720, row * 429
            review.paste(
                frame.resize((720, 405), Image.Resampling.LANCZOS), (x, y + 24)
            )
            labels.text((x + 10, y + 5), f"{label} / {version}", fill="white")
            luma = np.asarray(frame, dtype=float) @ LUMA
            values[backend][version] = {
                "upper_patch": float(np.median(luma[48:180, 420:860])),
                "lower_patch": float(np.median(luma[590:, :])),
            }
    review.save(output)
    return values


def sky_comparison(root, case, subdir=""):
    previous = root / "before" / subdir / "sky" / f"{case}-sky.npz"
    current = root / "after" / subdir / "sky" / f"{case}-sky.npz"
    values = {}
    with (
        np.load(previous, allow_pickle=False) as baseline,
        np.load(current, allow_pickle=False) as candidate,
    ):
        for stage, sky in (("before", baseline), ("after", candidate)):
            luminance = sky["radiance"] @ LUMA
            mid = len(luminance) // 2
            latitudes = (np.arange(mid) + 0.5) * np.pi / (2 * mid)
            values[stage] = {
                "sun_elevation_deg": degrees(asin(float(sky["sun_enu"][2]))),
                "upper_mean_luma": float(
                    np.average(luminance[mid:].mean(axis=1), weights=np.cos(latitudes))
                ),
                "sun_transmission": float(sky["cloud_sun"]),
                "moon_transmission": float(sky["cloud_moon"]),
            }
        values["equal_angular_cloud_transmission"] = np.array_equal(
            baseline["cloud_transmission"], candidate["cloud_transmission"]
        )
        values["equal_spatial_solar_transmission"] = np.array_equal(
            baseline["cloud_sun_map"], candidate["cloud_sun_map"]
        )
    return values


def date_comparison(root, photo, output):
    frames = [open_rgb(photo)]
    frames.extend(
        open_rgb(root / "after" / "cajas" / backend / f"{CAJAS}.png")
        for backend, _ in RENDERERS
    )
    captions = ("Ymblanter / photograph crop / CC BY-SA 4.0", "GLSL", "EEVEE")
    image = Image.new("RGB", (2160, 429))
    labels = ImageDraw.Draw(image)
    for col, (frame, caption) in enumerate(zip(frames, captions, strict=True)):
        x = col * 720
        image.paste(ImageOps.fit(frame, (720, 405)), (x, 24))
        labels.text((x + 9, 5), caption, fill="white")
    image.save(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("photo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = {}
    for case in ("karekare-twilight", "karekare-dawn", "karekare-day"):
        report[case] = {"sky": sky_comparison(args.root, case)}
        if case != "karekare-dawn":
            report[case]["display"] = image_comparison(
                images(args.root, case),
                args.output / f"{case}.png",
            )
    report["cajas"] = {"sky": sky_comparison(args.root, CAJAS, "cajas")}
    paths = [
        [
            args.root / version / "cajas" / backend / f"{CAJAS}.png"
            for version in ("before", "after")
        ]
        for backend, _ in RENDERERS
    ]
    report["cajas"]["display"] = image_comparison(
        paths, args.output / "cajas-before-after.png"
    )
    date_comparison(args.root, args.photo, args.output / "cajas-dated-photo.png")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
