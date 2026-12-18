"""Bounded storage shared by fitted surface partitions and projected boundaries."""

from contextlib import suppress
from os import utime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

import numpy as np
import shapely

_CACHE_BYTES = 1 << 30


def _make_room(destination, incoming):
    sizes = []
    remaining = _CACHE_BYTES - incoming
    for path in destination.parent.glob("*.npz"):
        # Atomic replacement releases the previous record at this path.
        if path == destination:
            continue
        info = path.stat()
        remaining -= info.st_size
        sizes.append((info.st_mtime_ns, path, info.st_size))
    for _, path, size in sorted(sizes):
        if remaining >= 0:
            break
        path.unlink()
        remaining += size


def store_partition(path, key, **arrays):
    if sum(a.nbytes for a in arrays.values()) > _CACHE_BYTES:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as directory:
            target = Path(directory) / path.name
            np.savez(target, key=key, **arrays)
            if target.stat().st_size <= _CACHE_BYTES:
                _make_room(path, target.stat().st_size)
                target.replace(path)
    except OSError:
        pass


def cached_boundary(directory, key, build):
    """Store only floating precision results because WKB drops the GEOS grid."""
    path = directory / f"{key}.npz"
    try:
        with path.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
            if data["key"].item() == key:
                result = shapely.from_wkb(data["boundary"].tobytes())
                with suppress(OSError):
                    utime(path)
                return result
    except (OSError, BadZipFile, ValueError, EOFError, KeyError, TypeError, shapely.errors.GEOSException):
        pass
    result = build()
    if shapely.get_precision(result) == 0:
        boundary = shapely.to_wkb(result, include_srid=True)
        store_partition(path, key, boundary=np.frombuffer(boundary, dtype=np.uint8))
    return result
