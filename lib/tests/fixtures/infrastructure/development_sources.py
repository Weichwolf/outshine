"""Verify or restore the pinned tiles used by development scene assemblies."""

import argparse
import gzip
import hashlib
import io
import json
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from outshine.sources.tiles import (
    _retain,
    acquire,
    archive_range,
    receipt_bytes,
    tile_cache_path,
    tile_source,
)
from outshine.world.sources import (
    crossfall_tiles,
    elevation_tiles,
    terrain_halo,
    terrain_tiles,
)

HERE = Path(__file__).parent
EDITION = "20261122_124456_pt"
ARCHIVE = f"https://btrfs.openfreemap.com/areas/planet/{EDITION}/tiles.pmtiles"


def requirements(catalog):
    """Include the pinned terrain halo that LocalScene reads beyond each crop."""
    receipts = {
        tuple(item["tile"]): (kind, item)
        for kind, group in catalog["sources"].items()
        for item in group
    }
    needs = {}
    for case in catalog["cases"]:
        if case["split"] != "development":
            continue
        ground = terrain_halo(terrain_tiles(*case["at"], case["radius_m"]))
        support = set(elevation_tiles(ground, 12)) | set(crossfall_tiles(ground))
        local = {tuple(map(int, key.split("/"))) for key in case["tiles"]}
        needs[case["id"]] = local | (support & receipts.keys())
    return needs, {t: receipts[t] for t in sorted(set().union(*needs.values()))}


@lru_cache(maxsize=32)
def _block(offset, size):
    return archive_range(ARCHIVE, offset, size)


def _archived(item):
    from pmtiles.reader import Reader

    compressed = Reader(_block).get(*item["tile"])
    if not compressed:
        raise ValueError("missing archive member")
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
        return stream.read(item["bytes"] + 1)


def _download(kind, item):
    tile = tuple(item["tile"])
    urls = [item["url"]]
    if kind == "vector":
        urls.insert(0, tile_source(kind, tile, EDITION)[2])
    with TemporaryDirectory() as staging:
        for url in urls:
            try:
                receipt = acquire((kind, tile, url), staging, fetch=True)
            except (ValueError, subprocess.CalledProcessError):
                continue
            if receipt.get("sha256") == item["sha256"]:
                return receipt_bytes(receipt), url
    if kind == "vector":
        return _archived(item), ARCHIVE
    raise ValueError("no matching elevation payload")


def verify(kind, item, cache, fetch):
    path = tile_cache_path(kind, item["url"], cache)
    if path.is_file():
        if path.stat().st_size != item["bytes"]:
            raise ValueError("cached size differs")
        data, origin = path.read_bytes(), "cache"
    elif fetch:
        data, origin = _download(kind, item)
    else:
        raise FileNotFoundError(path)
    if len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
        raise ValueError(f"payload differs at {origin}")
    if origin != "cache":
        _retain(path, data)
    return origin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    parser.add_argument("--fetch", action="store_true", help="restore missing files")
    args = parser.parse_args()
    needs, receipts = requirements(json.loads((HERE / "cases.json").read_text()))

    def check(tile):
        try:
            return verify(*receipts[tile], args.cache, args.fetch), None
        except (ValueError, OSError, ImportError, EOFError) as exc:
            return None, str(exc)

    failed = set()
    origins = Counter()
    with ThreadPoolExecutor(4) as pool:
        for tile, (origin, error) in zip(
            receipts, pool.map(check, receipts), strict=True
        ):
            if error is not None:
                failed.add(tile)
                print(json.dumps({"tile": tile, "error": error}))
            else:
                origins["cache" if origin == "cache" else "restored"] += 1
                if origin != "cache":
                    print(json.dumps({"tile": tile, "origin": origin}))
    blocked = [name for name, tiles in needs.items() if failed & tiles]
    print(
        json.dumps(
            {
                "tiles": len(receipts),
                **origins,
                "ready": len(needs) - len(blocked),
                "blocked": blocked,
            }
        )
    )
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
