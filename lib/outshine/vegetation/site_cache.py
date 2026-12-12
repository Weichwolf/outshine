"""Reusable tile-local positions and marks before any habitat or camera tests."""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

import numpy as np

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
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as staging:
            output = Path(staging) / path.name
            np.savez(
                output, plan=plan.identity, bounds=(lower, upper), xy=xy, marks=marks
            )
            if output.stat().st_size <= _SLOT_BYTES:
                output.replace(path)
    except OSError:
        pass
