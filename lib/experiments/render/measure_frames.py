"""Replay a GLSL camera step in three processes with one fresh derived cache."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from PIL import Image, ImageChops

LIMIT_S = 60
OUTPUT = Path("build/shots/experiments")


def metadata(image):
    record = json.loads(image.info["Outshine.Render"])
    if image.size != (1280, 720) or record["renderer"]["backend"] != "glsl":
        raise ValueError("Expected a 1280 × 720 GLSL reference")
    if "vegetation_atlas" in record["sources"] or "sky_archive" in record["sources"]:
        raise ValueError("External render assets cannot be replayed from PNG metadata alone")
    return record


def inputs(record):
    # Receipts repeat when different layers request the same tile.
    return {(r["url"], r.get("sha256")) for r in record["sources"]["receipts"]}


def compare(reference, output, elapsed):
    with Image.open(reference) as before, Image.open(output) as after:
        original, current = metadata(before), metadata(after)
        receipts = current["sources"]["receipts"]
        local = all(
            r.get("origin") == "existing-source-cache" for r in receipts if r["kind"] in ("vector", "elevation")
        )
        matched = (
            bool(receipts)
            and original["place"] == current["place"]
            and original["config"] == current["config"]
            and original["renderer"].get("street_sky", False) == current["renderer"].get("street_sky", False)
            and inputs(original) == inputs(current)
        )
        changed = None
        if matched:
            delta = ImageChops.difference(before.convert("RGB"), after.convert("RGB"))
            red, green, blue = delta.split()
            maximum = ImageChops.lighter(ImageChops.lighter(red, green), blue)
            changed = maximum.width * maximum.height - maximum.histogram()[0]
        return {
            "output": str(output), "elapsed_s": elapsed, "under_limit": elapsed < LIMIT_S,
            "local": local, "matched_inputs": matched, "changed_pixels": changed,
            "device": current["renderer"]["device"],
        }


def render(reference, cache, output):
    from outshine.rendering.image import render_scene

    with Image.open(reference) as image:
        record = metadata(image)
    render_scene(
        record["place"], record["config"] | {"source_cache": str(cache)}, output,
        backend="glsl", street_sky=record["renderer"].get("street_sky", False),
    )


def derived_bytes(cache):
    """Count retained products after each export, excluding the linked source layers."""
    totals = {}
    root = cache / "derived"
    for path in root.rglob("*"):
        if path.is_file():
            layer = path.relative_to(root).parts[0]
            totals[layer] = totals.get(layer, 0) + path.stat().st_size
    return totals


def measure(first, step, cache):
    from outshine.sources.tiles import tile_cache_path

    with Image.open(first) as a, Image.open(step) as b:
        start, moved = metadata(a), metadata(b)
        if start["place"] == moved["place"] or start["config"] != moved["config"]:
            raise ValueError("Expected two different cameras with the same scene settings")
    for record in (start, moved):
        for receipt in record["sources"]["receipts"]:
            kind = receipt["kind"]
            if kind in ("vector", "elevation") and not receipt.get("missing"):
                path = tile_cache_path(kind, receipt["url"], cache)
                if not path.is_file():
                    raise FileNotFoundError(path)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    passed = True
    with TemporaryDirectory(prefix="frames-", dir="build") as folder:
        root = Path(folder).resolve()
        for layer in ("mapterhorn", "openfreemap", "surveys"):
            if (cache / layer).is_dir():
                (root / layer).symlink_to((cache / layer).resolve(), target_is_directory=True)
        for phase, reference in (("fresh", first), ("step", step), ("return", first)):
            output = OUTPUT / f"{root.name}-{phase}.png"
            started = perf_counter()
            subprocess.run([sys.executable, __file__, "--render", reference, root, output], check=True)
            result = compare(reference, output, perf_counter() - started)
            print(json.dumps({"phase": phase, **result, "derived_bytes": derived_bytes(root)}), flush=True)
            passed &= result["under_limit"] and result["local"] and result["matched_inputs"] and result["changed_pixels"] == 0
    return passed


if __name__ == "__main__":
    if sys.argv[1:2] == ["--render"]:
        render(*sys.argv[2:])
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("first", type=Path)
        parser.add_argument("step", type=Path)
        parser.add_argument("--cache", type=Path, required=True)
        args = parser.parse_args()
        sys.exit(0 if measure(args.first, args.step, args.cache) else 1)
