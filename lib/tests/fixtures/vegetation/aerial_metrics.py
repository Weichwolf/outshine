"""Compare registered aerial frames in physical space against pinned imagery."""

import argparse
import json
from itertools import pairwise
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter, grey_closing, label, map_coordinates
from scipy.optimize import minimize_scalar
from scipy.stats import spearmanr

from .aerial_registration import (
    reference_image,
    resample_projection,
    terrain_registration,
)
from .catalog import ROOT, load_sites, site_views

SCALES_M = (8.0, 32.0, 64.0)
WAVELENGTH_M = (2.0, 4.0, 8.0, 16.0, 32.0, 64.0)
PATCH_SIGMA_M = (0.0, 0.65, 2.0, 5.0, 11.0, 22.0)
LIGHTNESS_BINS = np.linspace(0, 100, 11)
CHROMA_BINS = (-np.inf, -32, -16, -8, 0, 8, 16, 24, 32, 48, 64, np.inf)
TRANSECT_M = np.arange(-28, 28.01, 0.25)


def lab_image(image, shape):
    rgb = np.asarray(image.convert("RGB").resize(shape, Image.Resampling.BOX)) / 255
    srgb = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    xyz = srgb @ np.array(
        (
            (0.4124564, 0.2126729, 0.0193339),
            (0.3575761, 0.7151522, 0.1191920),
            (0.1804375, 0.0721750, 0.9503041),
        )
    )
    relative = xyz / np.array((0.95047, 1.0, 1.08883))
    x, y, z = np.where(
        relative > (6 / 29) ** 3,
        np.cbrt(relative),
        relative / (3 * (6 / 29) ** 2) + 4 / 29,
    ).transpose(2, 0, 1)
    return np.stack(
        (np.clip(116 * y - 16, 0, 100), 500 * (x - y), 200 * (y - z)), axis=-1
    )


def overlap(first, second):
    total_first, total_second = first.sum(), second.sum()
    if total_first <= 0 or total_second <= 0:
        return None
    return float(np.minimum(first / total_first, second / total_second).sum())


def colour_agreement(first, second):
    luminance = [
        np.histogram(image[..., 0], LIGHTNESS_BINS)[0] for image in (first, second)
    ]
    chroma = [
        np.histogram2d(
            image[..., 1].ravel(), image[..., 2].ravel(), (CHROMA_BINS, CHROMA_BINS)
        )[0]
        for image in (first, second)
    ]
    return overlap(*luminance), overlap(*chroma)


def window_agreement(first, second, step_xy):
    nx, ny = step_xy
    width, height = first.shape[1], first.shape[0]
    total = np.zeros(2)
    for y in range(0, height, ny):
        for x in range(0, width, nx):
            window = np.s_[y : y + ny, x : x + nx]
            target, actual = first[window], second[window]
            total += (
                target.shape[0]
                * target.shape[1]
                * np.array(colour_agreement(target, actual))
            )
    return (total / (width * height)).tolist()


def wavelength_power(lightness, pixel_m, wavelength_bounds):
    if np.ptp(lightness) < 1e-9:
        return np.zeros(max(0, len(wavelength_bounds) - 1))
    height, width = lightness.shape
    taper = np.hanning(height)[:, None] * np.hanning(width)[None, :]
    centred = (lightness - np.sum(lightness * taper) / taper.sum()) * taper
    power = np.abs(np.fft.fft2(centred)) ** 2
    x = np.fft.fftfreq(width, d=pixel_m[0])
    y = np.fft.fftfreq(height, d=pixel_m[1])
    frequency = np.hypot(x[None, :], y[:, None])
    return np.array(
        [
            power[(frequency > 1 / high) & (frequency <= 1 / low)].sum()
            for low, high in pairwise(wavelength_bounds)
        ]
    )


def corridor_lightness(lightness, span, bearing_deg):
    angle = np.deg2rad(bearing_deg)
    tangent = np.array([np.sin(angle), -np.cos(angle)])
    normal = np.array([-tangent[1], tangent[0]])
    size = np.array(lightness.shape[::-1])
    available = span / 2 - TRANSECT_M[-1] * np.abs(normal) - span / size
    half_span = min(0.38 * span[0], min(available / np.maximum(np.abs(tangent), 1e-12)))
    if half_span <= 0:
        raise ValueError("corridor transects do not fit the common aerial footprint")
    along = np.linspace(-half_span, half_span, 71)
    points = along[:, None, None] * tangent + TRANSECT_M[None, :, None] * normal
    pixels = (points / span + 0.5) * size - 0.5
    coordinates = pixels.transpose(2, 0, 1)[::-1]
    return np.median(map_coordinates(lightness, coordinates, order=1), axis=0)


def normalized_corridor(profile):
    background = np.median(profile[np.abs(TRANSECT_M) > 20])
    contrast = float(profile.max() - background)
    if contrast < 1e-9:
        return np.zeros_like(profile), {
            "centre_m": None,
            "width_m": 0.0,
            "contrast": 0.0,
        }
    normalized = (profile - background) / contrast
    inside = TRANSECT_M[normalized >= 0.5]
    return normalized, {
        "centre_m": float((inside[0] + inside[-1]) / 2),
        "width_m": float(inside[-1] - inside[0] + 0.25),
        "contrast": contrast,
    }


def corridor_agreement(first, second, span, corridor):
    bearing = corridor["bearing_deg"]
    expected, reference = normalized_corridor(corridor_lightness(first, span, bearing))
    actual, render = normalized_corridor(corridor_lightness(second, span, bearing))
    falloff = None
    if reference["centre_m"] is not None:
        shoulder = np.maximum(
            np.abs(TRANSECT_M - reference["centre_m"]) - corridor["tread_width_m"] / 2,
            0,
        )

        def loss(apron):
            t = np.clip(shoulder / apron, 0, 1)
            model = 1 - t * t * (3 - 2 * t)
            return np.mean((expected - model) ** 2)

        fit = minimize_scalar(loss, bounds=(1, 18), method="bounded")
        falloff = float(fit.x) if fit.success else None
    return {
        "reference": reference,
        "render": render,
        "normalized_lightness_rmse": float(np.sqrt(np.mean((expected - actual) ** 2))),
        "fit_initial_falloff_m": falloff,
    }


def offroad_selection(shape, span, step, corridor):
    height, width = shape
    x = (np.arange(width) + 0.5) * step[0] - span[0] / 2
    y = (np.arange(height) + 0.5) * step[1] - span[1] / 2
    angle = np.deg2rad(corridor["bearing_deg"])
    distance = np.abs(x[None, :] * np.cos(angle) + y[:, None] * np.sin(angle))
    low, high = corridor["offroad_distance_m"]
    interior = (np.abs(x)[None, :] < 0.44 * span[0]) & (
        np.abs(y)[:, None] < 0.44 * span[1]
    )
    sample = (distance > low) & (distance < high) & interior
    if not sample.any():
        raise ValueError("no common samples in the declared off-road comparison strip")
    return sample


def offroad_dark_patches(first, second, span, step, corridor):
    sample = offroad_selection(first.shape, span, step, corridor)
    window = tuple(2 * np.maximum(1, np.rint(3.25 / step[::-1]).astype(int)) + 1)
    deficits = []
    for lightness in (first, second):
        substrate = gaussian_filter(
            grey_closing(lightness, size=window, mode="nearest"), 0.65 / step[::-1]
        )
        deficits.append((substrate - lightness) / np.maximum(substrate, 20))
    result = {}
    for threshold in (0.105, 0.23):
        fractions = []
        for deficit in deficits:
            requested = deficit >= threshold
            groups, _ = label(requested)
            counts = np.bincount(groups.ravel())
            visible = requested & (counts[groups] >= 2) & sample
            fractions.append(float(visible.sum() / sample.sum()))
        result[str(threshold)] = fractions
    return {"sample_area_m2": float(sample.sum() * step.prod()), "fractions": result}


def offroad_appearance(first, second, span, step, corridor):
    sample = offroad_selection(first.shape[:2], span, step, corridor)
    support = sample.astype(float)
    sigmas = np.asarray(PATCH_SIGMA_M[1:])[:, None] / step[::-1]
    weights = [gaussian_filter(support, sigma)[sample] for sigma in sigmas]
    bands = []
    for image in (first, second):
        lightness = image[..., 0]
        selected = lightness * support
        levels = [lightness[sample]] + [
            gaussian_filter(selected, sigma)[sample] / weight
            for sigma, weight in zip(sigmas, weights, strict=True)
        ]
        bands.append(
            [float((finer - coarser).std()) for finer, coarser in pairwise(levels)]
        )
    return {
        "lab_p10_p50_p90": [
            np.percentile(image[sample], (10, 50, 90), axis=0).tolist()
            for image in (first, second)
        ],
        "blur_sigma_m": PATCH_SIGMA_M,
        "lightness_band_stddev": bands,
    }


def compare_images(reference, render, span_m, source_resolution_m, *, corridor=None):
    if reference.width * render.height != render.width * reference.height:
        raise ValueError(
            "registered render and reference must have the same aspect ratio"
        )
    span = np.asarray(span_m)
    pixel_m = max(
        float(source_resolution_m), max(span / reference.size), max(span / render.size)
    )
    shape = tuple((span / pixel_m).astype(int))
    if min(shape) < 8:
        raise ValueError(
            "the common grid needs at least eight samples in each direction"
        )
    step = span / shape
    first, second = (lab_image(image, shape) for image in (reference, render))
    low = max(2 * max(step), WAVELENGTH_M[0])
    high = min(min(span) / 2, WAVELENGTH_M[-1])
    wavelength_bounds = []
    if low < high:
        internal_bounds = [metres for metres in WAVELENGTH_M if low < metres < high]
        wavelength_bounds = [float(low), *internal_bounds, float(high)]
    spectrum = None
    if len(wavelength_bounds) >= 3:
        spectrum = overlap(
            *(
                wavelength_power(image[..., 0], step, wavelength_bounds)
                for image in (first, second)
            )
        )
    green_red = [image[..., 1].ravel() for image in (first, second)]
    colour_rank = (
        float(spearmanr(*green_red).statistic)
        if all(np.ptp(channel) > 1e-9 for channel in green_red)
        else None
    )
    report = {
        "pixel_m": step.tolist(),
        "lightness_mean": [float(image[..., 0].mean()) for image in (first, second)],
        "lightness_stddev": [float(image[..., 0].std()) for image in (first, second)],
        "global_lightness_chroma_overlap": colour_agreement(first, second),
        "green_red_rank_correlation": colour_rank,
        "window_lightness_chroma_overlap": {
            str(window): window_agreement(
                first, second, np.maximum(1, np.rint(window / step).astype(int))
            )
            for window in SCALES_M
            if window >= max(step)
        },
        "wavelength_bounds_m": wavelength_bounds,
        "spectrum_overlap": spectrum,
    }
    if corridor is not None:
        report["corridor"] = corridor_agreement(
            first[..., 0], second[..., 0], span, corridor
        )
        if "offroad_distance_m" in corridor:
            report["offroad_dark_patches"] = offroad_dark_patches(
                first[..., 0], second[..., 0], span, step, corridor
            )
            report["offroad_appearance"] = offroad_appearance(
                first, second, span, step, corridor
            )
    return report


def compare_renders(
    references, render_root, cache, *, registrations=None, paired_backend=None,
):
    results = {}
    suffix = f"-{paired_backend}.png" if paired_backend else ".png"
    for record in references:
        name = record["view"]
        with (
            reference_image(record, cache) as reference,
            Image.open(render_root / f"{name}{suffix}") as render,
        ):
            if reference.size != tuple(record["size_px"]):
                raise ValueError(f"{name}: reference image dimensions changed")
            registered = record.get("registration") == "solved_ground"
            if registered:
                if registrations is None or name not in registrations:
                    raise ValueError(f"{name}: solved-ground registration is required")
                matrix, terrain, flat, diagnostic = registrations[name]
                selected = resample_projection(render, matrix, terrain, reference.size)
                plane = resample_projection(render, matrix, flat, reference.size)
            else:
                selected = render
            results[name] = compare_images(
                reference,
                selected,
                record["span_m"],
                record["source_resolution_m"],
                corridor=record.get("corridor"),
            )
            if registered:
                results[name]["registration"] = diagnostic
                results[name]["flat_ground_diagnostic"] = compare_images(
                    reference, plane, record["span_m"], record["source_resolution_m"],
                    corridor=record.get("corridor"),
                )
    return results


def candidate_score(results):
    agreement = []
    for view in results.values():
        spectral = view["spectrum_overlap"]
        if spectral is None:
            return None
        target, actual = view["lightness_stddev"]
        contrast = min(target, actual) / max(target, actual)
        window = view["window_lightness_chroma_overlap"].get("32.0")
        if window is None:
            return None
        chroma = window[1]
        agreement.append((chroma, spectral, contrast))
    return float(np.mean(agreement))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sites = {
        name: site
        for name, site in load_sites().items()
        if site.get("aerial_references")
    }
    parser.add_argument("--site", required=True, choices=sites)
    parser.add_argument("--renders", action="append", required=True, type=Path)
    parser.add_argument("--cache", type=Path, default=ROOT / "build/aerial-references")
    parser.add_argument("--vegetation-atlas", type=Path)
    parser.add_argument("--paired-backend", choices=("glsl", "eevee", "cycles"))
    args = parser.parse_args()
    references = sites[args.site]["aerial_references"]
    registrations = {}
    required = {row["view"]: row for row in references if row.get("registration") == "solved_ground"}
    if required:
        from outshine.world.scene import prepare_view

        for view, config in site_views(sites[args.site], {}):
            if view["id"] not in required:
                continue
            if args.vegetation_atlas is not None:
                config = config | {"vegetation_atlas": str(args.vegetation_atlas.resolve())}
            registrations[view["id"]] = terrain_registration(
                prepare_view(view, config), required[view["id"]],
            )
    candidates = []
    for directory in dict.fromkeys(args.renders):
        results = compare_renders(
            references, directory, args.cache,
            registrations=registrations, paired_backend=args.paired_backend,
        )
        candidates.append(
            {
                "renders": str(directory),
                "score": candidate_score(results),
                "views": results,
            }
        )
    candidates.sort(
        key=lambda item: item["score"] if item["score"] is not None else -1,
        reverse=True,
    )
    print(json.dumps(candidates, indent=2))


if __name__ == "__main__":
    main()
