"""Bounded storage shared by fitted surface partitions and projected boundaries."""

from collections import OrderedDict
from contextlib import suppress
from os import scandir, utime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

import numpy as np
import shapely

# Only for disposable local products. Source receipts and asset checks
# keep their published digests. Different key lengths force a cache miss.
try:
    from xxhash import xxh3_128 as cache_digest
except ImportError:
    from hashlib import sha256 as cache_digest

_CACHE_BYTES = 1 << 30

# Upper bounds for recent directories. Eviction always reads current access stamps.
_usage = OrderedDict()


def _stamp(directory):
    info = directory.stat()
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns


def _make_room(destination, incoming):
    sizes = []
    used = incoming
    with scandir(destination.parent) as entries:
        for entry in entries:
            if entry.name == destination.name or not entry.name.endswith(".npz"):
                continue
            info = entry.stat()
            used += info.st_size
            sizes.append((info.st_mtime_ns, entry.name, info.st_size))
    if used > _CACHE_BYTES:
        for _, name, size in sorted(sizes):
            (destination.parent / name).unlink()
            used -= size
            if used <= _CACHE_BYTES:
                break
    return used


def store_partition(path, key, **arrays):
    if sum(a.nbytes for a in arrays.values()) > _CACHE_BYTES:
        return
    try:
        parent = path.parent
        parent.mkdir(parents=True, exist_ok=True)
        stamp, used = _usage.pop(parent, (None, None))
        if stamp != _stamp(parent):
            used = None
        with TemporaryDirectory(dir=parent) as directory:
            target = Path(directory) / path.name
            stamp = _stamp(parent)
            np.savez(target, key=key, **arrays)
            incoming = target.stat().st_size
            if incoming > _CACHE_BYTES:
                return
            # All cache writers publish by atomic replacement. A changed
            # directory or a tight budget needs a fresh inventory.
            if used is None or used + incoming > _CACHE_BYTES or stamp != _stamp(parent):
                used = _make_room(path, incoming)
            else:
                # Count replacements in full until the next inventory.
                used += incoming
            target.replace(path)
        if len(_usage) >= 16:
            _usage.popitem(last=False)
        _usage[parent] = _stamp(parent), used
    except OSError:
        pass


def geometry_key(digest, shapes):
    digest.update(shapely.get_precision(shapes))
    for data in shapely.to_wkb(shapes, include_srid=True):
        digest.update(len(data).to_bytes(8, "little"))
        digest.update(data)
    return digest.hexdigest()


def cached_layout(cache, recipe, shapes, build):
    if cache is None or not len(shapes):
        return build()
    key = geometry_key(cache_digest(repr(recipe).encode()), shapes)
    return cached_boundary(cache, key, build)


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
