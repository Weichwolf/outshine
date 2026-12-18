"""Reuse terrain cover fields while their sampled world inputs agree."""

from contextlib import suppress
from hashlib import sha256
from os import utime
from zipfile import BadZipFile

import numpy as np
import scipy
import shapely

from outshine.geometry.partition_cache import store_partition


def cover_key(source, recipe, inputs):
    """Hash shared inputs once when a field spans multiple tiles."""
    versions = (np.__version__, scipy.__version__, shapely.__version__, shapely.geos_version)
    digest = sha256(repr((versions, source.lat, source.lon, recipe)).encode())
    for values in inputs:
        array = np.ascontiguousarray(values)
        digest.update(repr((array.dtype.str, array.shape)).encode())
        digest.update(array)
    return digest.hexdigest()


def _read(path, key, fields):
    try:
        with path.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
            if data["key"].item() != key:
                return None
            result = []
            for name, shape, dtype in fields:
                field = data[name]
                if field.shape != shape or field.dtype != dtype:
                    return None
                result.append(field)
            with suppress(OSError):
                utime(path)
            return result
    except (OSError, ValueError, KeyError, EOFError, BadZipFile, TypeError):
        return None


def cached_cover(source, recipe, inputs, shape, dtype, build):
    """Store matching raster channels together in the bounded cover directory."""
    directory = getattr(source, "cover_cache", None)
    if directory is None:
        return build()
    key = cover_key(source, recipe, inputs)
    path = directory / f"{key}.npz"
    saved = _read(path, key, [("field", shape, dtype)])
    if saved is not None:
        return saved[0]
    field = build()
    store_partition(path, key, field=field)
    return field


def update_projection(source, key, paths, stands, pixels, profile, paint):
    """Reuse the last projection only where every sight-line sample is unchanged."""
    path = source.cover_cache / f"{key}.npz"
    arrays = {"nodes": paths.nodes, "pixels": pixels, "profile": profile}
    saved = _read(path, key, [(name, a.shape, a.dtype) for name, a in arrays.items()])
    if saved is not None:
        previous, colour, crowns = saved
        changed = paths.changed_cells(previous) & stands
        if not changed.any():
            pixels[:] = colour
            profile[:] = crowns
            return
        # Changed texels still need the original material as their base.
        np.copyto(pixels, colour, where=~changed[..., None])
        profile[:] = crowns
        stands = changed
    paint(stands)
    store_partition(path, key, **arrays)
