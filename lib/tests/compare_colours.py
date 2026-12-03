"""Screen colour differences on paired patches of a dated photo and its renders."""

import argparse
import io
import json
from pathlib import Path

import numpy as np
from outshine.rendering.render_metadata import PNG_KEYWORD
from PIL import ExifTags, Image, ImageCms, ImageOps

from .fixtures.vegetation.aerial_metrics import colour_agreement, lab_image

QUANTILES = (10, 50, 90)
LAB_BINS = {
    "lightness": np.linspace(0, 100, 21),
    "green_red": np.linspace(-128, 128, 33),
    "blue_yellow": np.linspace(-128, 128, 33),
    "chroma": np.linspace(0, 160, 21),
}
SCREENING = {
    "lightness": 8.0,
    "chroma": 5.0,
    "cast": 5.0,
    "overlap": 0.55,
    "clipping_pp": 5.0,
}
FRAME = (0.0, 0.0, 1.0, 1.0)
WHOLE_FRAME = "whole frame"
EXIF_FIELDS = {
    "DateTimeOriginal": "time_local",
    "OffsetTimeOriginal": "utc_offset",
    "WhiteBalance": "white_balance",
    "LightSource": "light_source",
    "ExposureTime": "exposure_s",
    "FNumber": "f_number",
    "ISOSpeedRatings": "iso",
}


def read_image(path):
    with Image.open(path) as source:
        exif = source.getexif()
        tags = {**exif, **exif.get_ifd(ExifTags.IFD.Exif)}
        metadata = {"path": str(path), "input_size_px": list(source.size)}
        for tag, value in tags.items():
            field = EXIF_FIELDS.get(ExifTags.TAGS.get(tag))
            if field and isinstance(value, str):
                metadata[field] = value.strip("\0 ")
            elif field and isinstance(value, (int, float)):
                metadata[field] = value
            elif field and hasattr(value, "denominator") and value.denominator:
                metadata[field] = float(value)
        if encoded := source.info.get(PNG_KEYWORD):
            parameters = json.loads(encoded)
            resolved = parameters.get("resolved", {})
            metadata.update(
                render_time_utc=resolved.get("utc"),
                weather=resolved.get("weather"),
                camera_exposure_ev=resolved.get("camera", {}).get("exposure_ev"),
                renderer=parameters.get("renderer"),
                display=parameters.get("display"),
                sky_sha256=parameters.get("sources", {})
                .get("sky_archive", {})
                .get("sha256"),
            )
        view = ImageOps.exif_transpose(source)
        if ("A" in view.getbands() or "transparency" in view.info) and view.convert(
            "RGBA"
        ).getchannel("A").getextrema()[0] != 255:
            raise ValueError(f"{path}: composite transparency before comparing colours")
        if profile := source.info.get("icc_profile"):
            if view.mode not in {"RGB", "L", "LAB", "CMYK"}:
                view = view.convert("RGB")
            image = ImageCms.profileToProfile(
                view,
                io.BytesIO(profile),
                ImageCms.createProfile("sRGB"),
                outputMode="RGB",
            )
            metadata["colour_profile"] = "Embedded ICC converted to sRGB"
        else:
            image = view.convert("RGB")
            metadata["colour_profile"] = "sRGB assumed"
        image.thumbnail((1024, 1024), Image.Resampling.BOX)
        return image, metadata


def region_box(text):
    try:
        box = tuple(map(float, text.split(",")))
    except ValueError as error:
        raise ValueError(f"invalid region coordinates {text!r}") from error
    if len(box) != 4 or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
        raise ValueError(f"expected left,top,right,bottom within [0, 1], got {text!r}")
    return box


def sample(image, box):
    crop = image.crop(
        tuple(round(value * size) for value, size in zip(box, image.size * 2))
    )
    if min(crop.size) < 4:
        raise ValueError(
            "each comparison rectangle needs at least four pixels on each side"
        )
    return np.asarray(crop), lab_image(crop, crop.size)


def summary(rgb, lab):
    flat = lab.reshape(-1, 3)
    chroma = np.hypot(flat[:, 1], flat[:, 2])
    channels = (*flat.T, chroma)
    histograms = {}
    for values, (name, bins) in zip(channels, LAB_BINS.items(), strict=True):
        counts, _ = np.histogram(values, bins)
        histograms[name] = {
            "edges": bins.tolist(),
            "fractions": (counts / len(values)).tolist(),
        }
    return {
        "pixels": len(flat),
        "lab_p10_p50_p90": np.percentile(flat, QUANTILES, axis=0).round(3).tolist(),
        "chroma_p10_p50_p90": np.percentile(chroma, QUANTILES).round(3).tolist(),
        "rgb8_p10_p50_p90": np.percentile(rgb, QUANTILES, axis=(0, 1))
        .round(2)
        .tolist(),
        "bright_channel_clip_pct": 100 * float((rgb >= 254).any(axis=-1).mean()),
        "near_black_pct": 100 * float((rgb <= 1).all(axis=-1).mean()),
        "histograms": histograms,
    }


def compare(reference, render, ref_lab, render_lab, *, neutral, screen=True):
    delta = np.array(render["lab_p10_p50_p90"][1]) - reference["lab_p10_p50_p90"][1]
    chroma = render["chroma_p10_p50_p90"][1] - reference["chroma_p10_p50_p90"][1]
    overlap = colour_agreement(ref_lab, render_lab)
    result = {
        "delta_median_lab_render_minus_photo": delta.round(3).tolist(),
        "delta_median_chroma": round(chroma, 3),
        "lightness_histogram_overlap": overlap[0],
        "joint_chroma_histogram_overlap": overlap[1],
        "screening_hints": None,
        "neutral_patch": neutral,
    }
    if not screen:
        return result

    hints = []
    if abs(delta[0]) >= SCREENING["lightness"]:
        hints.append("lighter" if delta[0] > 0 else "darker")
    if abs(chroma) >= SCREENING["chroma"]:
        hints.append("stronger chroma" if chroma > 0 else "weaker chroma")
    if np.hypot(*delta[1:]) >= SCREENING["cast"]:
        hints.append(
            "shift on neutral patch" if neutral else "different colour balance"
        )
    if min(overlap) < SCREENING["overlap"]:
        hints.append("different histogram")
    for field, label in (
        ("bright_channel_clip_pct", "bright clipping"),
        ("near_black_pct", "near black"),
    ):
        if abs(render[field] - reference[field]) >= SCREENING["clipping_pp"]:
            hints.append(f"different {label} fraction")
    result["screening_hints"] = hints
    return result


def format_line(name, photo, render, result):
    dl, da, db = result["delta_median_lab_render_minus_photo"]
    dc = result["delta_median_chroma"]
    l_hist, ab_hist = (
        result["lightness_histogram_overlap"],
        result["joint_chroma_histogram_overlap"],
    )
    hints = result["screening_hints"]
    findings = (
        "composition diagnostic"
        if hints is None
        else ", ".join(hints) or "within screening thresholds"
    )
    print(
        f"  {name}: ΔL* {dl:+.1f}  Δa* {da:+.1f}  Δb* {db:+.1f}  ΔC* {dc:+.1f}"
        f"  overlap L*/a*b* {l_hist:.2f}/{ab_hist:.2f}  {findings}"
    )
    if result["neutral_patch"]:
        first, second = (row["lab_p10_p50_p90"][1][1:] for row in (photo, render))
        print(
            f"    Neutral patch a*, b*   photo {first[0]:+.1f}, {first[1]:+.1f}"
            f"   render {second[0]:+.1f}, {second[1]:+.1f}"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("renders", nargs="+", type=Path)
    parser.add_argument(
        "--region",
        action="append",
        nargs=3,
        default=[],
        metavar=("NAME", "PHOTO_BOX", "RENDER_BOX"),
        help="compare named rectangles with normalized left,top,right,bottom coordinates",
    )
    parser.add_argument(
        "--neutral-region",
        action="append",
        default=[],
        metavar="NAME",
        help="identify a region containing a known neutral surface in both images",
    )
    parser.add_argument(
        "--json", type=Path, help="write metrics, histogram bins and image metadata"
    )
    args = parser.parse_args()
    try:
        regions = {WHOLE_FRAME: (FRAME, FRAME)}
        for name, first, second in args.region:
            if name in regions:
                raise ValueError(f"duplicate region name {name!r}")
            regions[name] = region_box(first), region_box(second)
        neutral = set(args.neutral_region)
        if not neutral.issubset(regions.keys() - {WHOLE_FRAME}):
            raise ValueError("neutral regions must be named comparison rectangles")
        reference, metadata = read_image(args.reference)
        first = {name: sample(reference, boxes[0]) for name, boxes in regions.items()}
        first_summary = {name: summary(*values) for name, values in first.items()}
        report = {
            "screening_thresholds": SCREENING,
            "reference": metadata,
            "reference_metrics": first_summary,
            "renders": [],
        }
        print(
            f"Photo  {args.reference}  {metadata.get('time_local', 'capture time unavailable')}"
        )
        balance = {0: "auto", 1: "manual"}.get(
            metadata.get("white_balance"), "unavailable"
        )
        print(f"  EXIF white balance {balance}  |  {metadata['colour_profile']}")
        for path in args.renders:
            image, info = read_image(path)
            print(
                f"Render {path}  {info.get('render_time_utc', 'scene time unavailable')}"
            )
            if display := info.get("display"):
                print(
                    f"  {display.get('view_transform', 'display transform unavailable')}"
                    f"  |  display EV {display.get('exposure_ev', 'unavailable')}"
                    f"  |  weather {info.get('weather') or 'unavailable'}"
                )
            findings = {}
            for name, boxes in regions.items():
                rgb, lab = sample(image, boxes[1])
                current = summary(rgb, lab)
                result = compare(
                    first_summary[name],
                    current,
                    first[name][1],
                    lab,
                    neutral=name in neutral,
                    screen=name != WHOLE_FRAME,
                )
                format_line(name, first_summary[name], current, result)
                findings[name] = {
                    "photo_box": boxes[0],
                    "render_box": boxes[1],
                    "metrics": current,
                    "differences": result,
                }
            report["renders"].append({"image": info, "regions": findings})
        if args.json:
            args.json.write_text(
                json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
            )
    except (OSError, ValueError, ImageCms.PyCMSError) as error:
        parser.error(str(error))
    print(
        "Review colour on paired patches under comparable light, season and exposure. "
        "Check source processing before changing materials."
    )


if __name__ == "__main__":
    main()
