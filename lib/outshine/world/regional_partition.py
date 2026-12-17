"""Reuse regional terrain cuts before bank grading and tile stitching."""

from contextlib import suppress
from hashlib import sha256
from os import utime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

import numpy as np
import shapely

from outshine.terrain.ground_surface import partition_triangles, terrain_triangles

_CACHE_BYTES = 1 << 30


def _make_room(directory, incoming):
    sizes = []
    remaining = _CACHE_BYTES - incoming
    for path in directory.glob("*.npz"):
        info = path.stat()
        remaining -= info.st_size
        sizes.append((info.st_mtime_ns, path, info.st_size))
    for _, path, size in sorted(sizes):
        if remaining >= 0:
            break
        path.unlink()
        remaining += size


def _identity(vertices, triangles, base, footprints, breaks, cover_base):
    digest = sha256()
    versions = (
        "partition-v1",
        shapely.__version__,
        shapely.geos_version,
        np.__version__,
    )
    digest.update(repr((versions, tuple(footprints), cover_base)).encode())
    for values in (vertices, triangles, base):
        digest.update(repr((values.dtype.str, values.shape)).encode())
        digest.update(np.ascontiguousarray(values))
    return _geometry_key(digest, [*footprints.values(), *breaks])


def _geometry_key(digest, shapes):
    digest.update(shapely.get_precision(shapes))
    for data in shapely.to_wkb(shapes, include_srid=True):
        digest.update(len(data).to_bytes(8, "little"))
        digest.update(data)
    return digest.hexdigest()


def _read(path, key, vertices):
    try:
        with path.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
            if data["key"].item() != key:
                return None
            parts = [
                (label, data[f"v{i}"] if cut else vertices, data[f"f{i}"])
                for i, (label, cut) in enumerate(data["parts"])
            ]
            with suppress(OSError):
                utime(path)
            return parts
    except (OSError, BadZipFile, ValueError, EOFError, KeyError, TypeError):
        return None


def _write(path, key, vertices, parts):
    arrays = {}
    labels = []
    for i, (label, points, faces) in enumerate(parts):
        labels.append((label, points is not vertices))
        if points is not vertices:
            arrays[f"v{i}"] = points
        arrays[f"f{i}"] = faces
    _store(path, key, parts=np.asarray(labels), **arrays)


def _store(path, key, **arrays):
    if sum(a.nbytes for a in arrays.values()) > _CACHE_BYTES:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as directory:
            target = Path(directory) / path.name
            np.savez(target, key=key, **arrays)
            if target.stat().st_size <= _CACHE_BYTES:
                _make_room(path.parent, target.stat().st_size)
                target.replace(path)
    except OSError:
        pass


def tile_reservation(shapes, *, cache, grid_size=None, margin=None):
    """Reuse the exact dissolved obstacle boundary across view-dependent cuts."""
    if cache is not None and len(shapes):
        recipe = ("reservation-v1", shapely.__version__, shapely.geos_version, grid_size, margin)
        key = _geometry_key(sha256(repr(recipe).encode()), shapes)
        path = cache / f"{key}.npz"
        try:
            with path.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
                if data["key"].item() == key:
                    result = shapely.from_wkb(data["boundary"].tobytes())
                    with suppress(OSError):
                        utime(path)
                    return result
        except (OSError, BadZipFile, ValueError, EOFError, KeyError, TypeError, shapely.errors.GEOSException):
            pass
    result = shapely.union_all(shapes, grid_size=grid_size)
    if margin is not None:
        result = result.buffer(margin, quad_segs=2)
    # WKB has no GEOS precision model. Keep snapped results in memory only.
    if cache is not None and len(shapes) and shapely.get_precision(result) == 0:
        boundary = shapely.to_wkb(result, include_srid=True)
        _store(path, key, boundary=np.frombuffer(boundary, dtype=np.uint8))
    return result


def partition_tile(
    vertices, cells, base, names, footprints, *, breaks=(), cover_base=None, cache=None
):
    if cells.shape[1] == 4:
        cells = terrain_triangles(cells)
        base = np.repeat(base, 2)
    if cache is None:
        yield from partition_triangles(
            vertices,
            cells,
            base,
            names,
            footprints,
            breaks=breaks,
            cover_base=cover_base,
        )
        return
    key = _identity(vertices, cells, base, footprints, breaks, cover_base)
    path = cache / f"{key}.npz"
    parts = _read(path, key, vertices)
    if parts is None:
        parts = list(
            partition_triangles(
                vertices,
                cells,
                base,
                {i: i for i in names} if isinstance(names, dict) else range(len(names)),
                footprints,
                breaks=breaks,
                cover_base=cover_base,
            )
        )
        _write(path, key, vertices, parts)
    for label, points, faces in parts:
        yield names[label], points, faces
