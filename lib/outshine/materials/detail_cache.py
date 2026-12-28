"""Persist deterministic material tiles shared by the reference renderers."""

from contextlib import contextmanager, suppress
from contextvars import ContextVar
from functools import cache
from hashlib import sha256
from os import utime
from pathlib import Path
from zipfile import BadZipFile

import numpy as np
import scipy

from outshine.geometry.partition_cache import store_partition

_directory = ContextVar("material_tiles", default=None)


@contextmanager
def material_tiles(source_cache):
    directory = None if source_cache is None else Path(source_cache) / "derived" / "material-tiles"
    token = _directory.set(directory)
    try:
        yield
    finally:
        _directory.reset(token)


@cache
def _recipes():
    # Include edits to shared bakers and species recipes across development runs.
    # Bump the revision for changes to imported constants outside these modules.
    root = Path(__file__).resolve().parents[1]
    digest = sha256(repr(("detail-v1", np.__version__, scipy.__version__)).encode())
    paths = [
        *(root / "materials").rglob("*.py"),
        *(root / "vegetation/plants").rglob("*.py"),
        root / "vegetation/plant_materials.py",
    ]
    for path in sorted(paths):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def material_tile(name, side, bake):
    directory = _directory.get()
    if directory is None:
        return bake(name)
    try:
        recipe = _recipes(), str(name), side
    except OSError:
        return bake(name)
    key = sha256(repr(recipe).encode()).hexdigest()
    path = directory / f"{key}.npz"
    try:
        with path.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
            if data["key"].item() == key:
                pixels = data["pixels"]
                if pixels.shape == (side, side, 4) and pixels.dtype == np.float32:
                    with suppress(OSError):
                        utime(path)
                    return pixels
    except (OSError, BadZipFile, ValueError, KeyError, EOFError, TypeError):
        pass
    pixels = bake(name)
    store_partition(path, key, pixels=pixels)
    return pixels
