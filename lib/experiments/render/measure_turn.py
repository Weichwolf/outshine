"""Measure a completed offscreen turn or out-and-back walk from a GLSL PNG reference."""

import argparse
import json
import resource
import sys
from pathlib import Path
from time import perf_counter

import numpy as np
from experiments.render.measure_frames import metadata
from outshine.rendering.image import resident_scene
from outshine.world.view import direction
from PIL import Image


def measure(reference, cache, steps, *, travel=None, rotate=False, panorama=True, laps=1, serial=False):
    if laps < 1:
        raise ValueError("A resident measurement needs at least one lap")
    if travel is not None:
        if steps < 2 or steps % 2 or np.shape(travel) != (2,) or not np.isfinite(travel).all():
            raise ValueError("A walk requires a finite displacement and a positive even step count")
        travel = np.asarray(travel)
    if (travel is None or rotate) and steps < 3:
        raise ValueError("A turn requires at least three distinct headings")
    with Image.open(reference) as image:
        record = metadata(image)
    place = record["place"]
    config = record["config"] | {"source_cache": str(cache)}
    origin = np.asarray(place.get("offset_east_north_m", (0., 0.)))

    def heading(index):
        angle = 360 * index / steps if travel is None or rotate else 0.
        return place["heading_deg"] + angle

    def poses():
        for frame in range(1, laps * steps + 1):
            index = frame % steps
            xy = None
            if travel is not None:
                fraction = 2 * min(index, steps - index) / steps
                xy = origin + fraction * travel
            yield direction(heading(index), place["pitch_deg"]), xy

    start = perf_counter()
    with resident_scene(
        place, config, street_sky=record["renderer"].get("street_sky", False), panorama=panorama,
    ) as draw:
        ready = perf_counter()
        _, first = draw(direction(place["heading_deg"], place["pitch_deg"]))
        moving = perf_counter()
        frames, peaks = [], []
        previous = moving
        complete = (
            (draw(look, offset_east_north_m=xy) for look, xy in poses())
            if serial else draw.sequence(poses())
        )
        for frame, (_, metrics) in enumerate(complete, 1):
            now = perf_counter()
            index = frame % steps
            frames.append({"heading_deg": heading(index), "elapsed_ms": 1000 * (now - previous), **metrics})
            previous = now
            if index == 0:
                rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                peaks.append(rss if sys.platform == "darwin" else rss * 1024)
        times = [frame["elapsed_ms"] for frame in frames]
        latency = [frame["latency_ms"] for frame in frames]
        return {
            "initialization_s": ready - start,
            "first": {"elapsed_ms": 1000 * (moving - ready), **first},
            "offscreen_fps": len(frames) / (previous - moving),
            "frames_in_flight": 1 if serial else draw.SLOTS,
            "median_p95_p99_ms": np.percentile(times, [50, 95, 99]).tolist(),
            "latency_median_p95_p99_ms": np.percentile(latency, [50, 95, 99]).tolist(),
            "peak_rss_bytes": peaks[-1],
            "lap_peak_rss_bytes": peaks,
            "frames": frames,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--steps", type=int, default=36)
    parser.add_argument("--laps", type=int, default=1, help="Repeat the same route without resetting the scene")
    parser.add_argument("--geometry", action="store_true", help="Shade the geometry directly on every frame")
    parser.add_argument("--serial", action="store_true", help="Drain the GPU before submitting the next pose")
    parser.add_argument("--travel", type=float, nargs=2, metavar=("EAST", "NORTH"),
                        help="Walk this displacement in metres and back")
    parser.add_argument("--rotate", action="store_true", help="Include a full turn while walking")
    args = parser.parse_args()
    print(json.dumps(measure(
        args.reference, args.cache, args.steps, travel=args.travel, rotate=args.rotate, panorama=not args.geometry,
        laps=args.laps, serial=args.serial,
    )))
