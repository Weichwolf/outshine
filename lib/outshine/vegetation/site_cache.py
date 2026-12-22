"""Bounded reuse of tile-local candidates and regional stem exclusions."""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

import numpy as np
import shapely

from outshine.geometry.partition_cache import cache_digest

# A rolling square of tiles keeps adjacent queries in separate slots.
# Larger batches still generate normally. The disposable store stays below 1 GiB.
_SLOT_SIDE = 16
_SLOT_BYTES = (1 << 30) // _SLOT_SIDE**2


def site_slot(directory, tile):
    _, x, y = tile
    return Path(directory) / f"{x % _SLOT_SIDE}-{y % _SLOT_SIDE}.npz"


def load_sites(path, plan, lower, upper):
    try:
        with path.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
            if data["plan"].item() != plan.identity or not np.array_equal(
                data["bounds"], (lower, upper)
            ):
                return None
            xy, marks = data["xy"], data["marks"]
            if (
                xy.dtype == marks.dtype == np.float64
                and xy.ndim == 2
                and xy.shape[1] == 2
                and marks.shape == (len(xy), 3)
            ):
                return xy, marks
    except (OSError, ValueError, KeyError, EOFError, BadZipFile, TypeError):
        pass
    return None


def store_sites(path, plan, lower, upper, sites):
    xy, marks = sites["xy"], sites["marks"]
    if xy.nbytes + marks.nbytes >= _SLOT_BYTES:
        return
    _store(path, plan=plan.identity, bounds=(lower, upper), xy=xy, marks=marks)


def _store(path, **arrays):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as staging:
            output = Path(staging) / path.name
            np.savez(output, **arrays)
            if output.stat().st_size <= _SLOT_BYTES:
                output.replace(path)
    except OSError:
        pass


def reuse_stem_mask(directory, xy, shapes, rules, generate):
    """Reuse a cohort's exclusions only for identical candidates and obstacles."""
    if directory is None or (len(xy) + 7) // 8 >= _SLOT_BYTES:
        return generate(xy)
    digest = cache_digest()
    digest.update(repr(("stem-v1", shapely.geos_version, shapely.__version__, rules)).encode())
    digest.update(repr((xy.dtype.str, xy.shape)).encode())
    digest.update(np.ascontiguousarray(xy))
    digest.update(shapely.get_precision(shapes))
    for geometry in shapely.to_wkb(shapes, include_srid=True):
        digest.update(len(geometry).to_bytes(8, "little"))
        digest.update(geometry)
    key = digest.hexdigest()
    # Sixteen slots bound this additional store to 64 MiB. Collisions rebuild.
    path = Path(directory) / f"stems-{key[0]}.npz"
    try:
        with path.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
            if data["key"].item() == key:
                mask = data["mask"]
                if mask.dtype == np.uint8 and mask.shape == ((len(xy) + 7) // 8,):
                    return np.unpackbits(mask, count=len(xy)).view(bool)
    except (OSError, ValueError, KeyError, EOFError, BadZipFile, TypeError):
        pass
    result = generate(xy)
    _store(path, key=key, mask=np.packbits(result))
    return result


def reuse_ground_light(directory, stand_key, points, generate):
    """Reuse exact receiver batches across surfaces and overlapping views."""
    size = len(points) * np.dtype(float).itemsize
    if size > _SLOT_BYTES or not size:
        return generate(points)
    digest = stand_key.copy()
    digest.update(repr((points.dtype.str, points.shape)).encode())
    digest.update(np.ascontiguousarray(points))
    key = digest.hexdigest()
    # Separate the common 16k surface batches from larger habitat fields.
    # Both pools are bounded to 256 MiB each. Collisions only cause a rebuild.
    small = size <= 128 * 1024
    slots = 2048 if small else 64
    slot = int(key[:8], 16) % slots
    path = Path(directory) / f"light-{slots}-{slot}.npz"
    try:
        with path.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
            if data["key"].item() == key:
                values = data["light"]
                if values.dtype == np.float64 and values.shape == (len(points),):
                    return values
    except (OSError, ValueError, KeyError, EOFError, BadZipFile, TypeError):
        pass
    result = generate(points)
    _store(path, key=key, light=result)
    return result
