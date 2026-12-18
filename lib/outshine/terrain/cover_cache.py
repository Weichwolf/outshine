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


def cached_cover(source, recipe, inputs, shape, dtype, build):
    """Store matching raster channels together in the bounded cover directory."""
    directory = getattr(source, "cover_cache", None)
    if directory is None:
        return build()
    key = cover_key(source, recipe, inputs)
    path = directory / f"{key}.npz"
    try:
        with path.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
            if data["key"].item() == key:
                field = data["field"]
                if field.shape == shape and field.dtype == dtype:
                    with suppress(OSError):
                        utime(path)
                    return field
    except (OSError, ValueError, KeyError, EOFError, BadZipFile, TypeError):
        pass
    field = build()
    store_partition(path, key, field=field)
    return field
