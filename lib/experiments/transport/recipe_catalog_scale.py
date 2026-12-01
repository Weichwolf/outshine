"""Measure indexed construction recipes with independently generated catalogs."""

import argparse
import json
import random
import resource
import statistics
import sys
import tracemalloc
from pathlib import Path
from time import perf_counter_ns

from outshine.architecture.compile_recipes import compile_recipes
from outshine.architecture.recipe_catalog import RecipeCatalog


def build(path, count):
    templates = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "outshine/architecture/data/construction-1.json"
        ).read_text(encoding="utf-8")
    )
    records = tuple(templates["types"].items())
    templates["types"] = {
        f"{records[i % len(records)][0]}.{i:06d}": records[i % len(records)][1]
        for i in range(count)
    }
    compile_recipes(templates, path)


def measure(path, count):
    types = (
        "bridge.concrete_slab",
        "bridge.masonry_arch",
        "bridge.steel_truss",
        "building.rendered_envelope",
    )
    indices = random.Random(137).sample(range(count), 256)
    identities = [f"{types[i % len(types)]}.{i:06d}" for i in indices]
    start = perf_counter_ns()
    catalog = RecipeCatalog(path)
    catalog.record("types", identities[0])
    first = perf_counter_ns() - start
    uncached, cached = [], []
    for identity in identities[1:]:
        start = perf_counter_ns()
        catalog.record("types", identity)
        uncached.append(perf_counter_ns() - start)
        start = perf_counter_ns()
        catalog.record("types", identity)
        cached.append(perf_counter_ns() - start)

    tracemalloc.start()
    sample = RecipeCatalog(path)
    for identity in identities:
        sample.record("types", identity)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    rss_bytes = rss if sys.platform == "darwin" else rss * 1024
    print(
        json.dumps(
            {
                "generated_recipes": count,
                "lookups": len(identities),
                "catalog_bytes": path.stat().st_size,
                "open_and_first_lookup_ms": round(first / 1e6, 3),
                "miss_p50_ms": round(statistics.median(uncached) / 1e6, 3),
                "miss_p99_ms": round(sorted(uncached)[252] / 1e6, 3),
                "hit_p50_us": round(statistics.median(cached) / 1e3, 3),
                "peak_python_bytes": peak,
                "process_peak_rss_bytes": rss_bytes,
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("build", "measure"))
    parser.add_argument("catalog", type=Path)
    parser.add_argument("count", type=int, choices=(10_000, 100_000))
    args = parser.parse_args()
    (build if args.action == "build" else measure)(args.catalog, args.count)
