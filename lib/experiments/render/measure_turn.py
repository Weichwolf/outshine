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


def measure(reference, cache, steps, *, travel=None, rotate=False, panorama=True):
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
    start = perf_counter()
    with resident_scene(
        place, config, street_sky=record["renderer"].get("street_sky", False), panorama=panorama,
    ) as draw:
        ready = perf_counter()
        _, first = draw(direction(place["heading_deg"], place["pitch_deg"]))
        moving = perf_counter()
        frames = []
        previous = moving
        for index in range(1, steps + 1):
            heading = place["heading_deg"]
            if travel is None or rotate:
                heading += 360 * (index % steps) / steps
            xy = None
            if travel is not None:
                fraction = 2 * min(index, steps - index) / steps
                xy = origin + fraction * travel
            _, metrics = draw(direction(heading, place["pitch_deg"]), offset_east_north_m=xy)
            now = perf_counter()
            frames.append({"heading_deg": heading, "elapsed_ms": 1000 * (now - previous), **metrics})
            previous = now
        times = [frame["elapsed_ms"] for frame in frames]
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return {
            "initialization_s": ready - start,
            "first": {"elapsed_ms": 1000 * (moving - ready), **first},
            "offscreen_fps": steps / (previous - moving),
            "median_p95_p99_ms": np.percentile(times, [50, 95, 99]).tolist(),
            "peak_rss_bytes": rss if sys.platform == "darwin" else rss * 1024,
            "frames": frames,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--steps", type=int, default=36)
    parser.add_argument("--geometry", action="store_true", help="Shade the geometry directly on every frame")
    parser.add_argument("--travel", type=float, nargs=2, metavar=("EAST", "NORTH"),
                        help="Walk this displacement in metres and back")
    parser.add_argument("--rotate", action="store_true", help="Include a full turn while walking")
    args = parser.parse_args()
    print(json.dumps(measure(
        args.reference, args.cache, args.steps, travel=args.travel, rotate=args.rotate, panorama=not args.geometry,
    )))
