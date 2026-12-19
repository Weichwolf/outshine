"""Reuse terrain cover fields while their sampled world inputs agree."""

from contextlib import suppress
from hashlib import sha256
from math import gcd
from os import utime
from zipfile import BadZipFile

import numpy as np
import scipy
import shapely

from outshine.geometry.partition_cache import store_partition

try:
    import imagecodecs
except ImportError:
    _blosc = None
else:
    _blosc = imagecodecs if imagecodecs.BLOSC.available else None


def cover_key(source, recipe, inputs):
    """Hash shared inputs once when a field spans multiple tiles."""
    versions = (np.__version__, scipy.__version__, shapely.__version__, shapely.geos_version)
    digest = sha256(repr((versions, source.lat, source.lon, recipe)).encode())
    for values in inputs:
        array = np.ascontiguousarray(values)
        digest.update(repr((array.dtype.str, array.shape)).encode())
        digest.update(array)
    return digest.hexdigest()


def _packed_name(name, shape, dtype):
    # The packed bytes no longer carry an ndarray header. Bind the member
    # to its exact layout so a same-size field cannot be reinterpreted.
    dimensions = "x".join(map(str, shape))
    return f"{name}.{np.dtype(dtype).str}.{dimensions}.blosc"


def _store(path, key, **fields):
    """Keep overlapping terrain and canopy fields in the bounded cache."""
    arrays = {}
    for name, field in fields.items():
        if _blosc is not None and 32768 <= field.nbytes < 1 << 30 and field.dtype.kind in "buif":
            # Shuffle matching bytes across adjacent samples, including
            # interleaved channels. Keep high-entropy fields uncompressed.
            channels = field.shape[-1] if field.ndim > 1 and field.shape[-1] <= 16 else 1
            try:
                packed = _blosc.blosc_encode(
                    np.ascontiguousarray(field).view(np.uint8), 5, compressor="lz4", shuffle="shuffle",
                    typesize=channels * field.itemsize, numthreads=1,
                )
            except _blosc.BloscError:
                pass
            else:
                if len(packed) < field.nbytes:
                    arrays[_packed_name(name, field.shape, field.dtype)] = np.frombuffer(packed, np.uint8)
                    continue
        arrays[name] = field
    store_partition(path, key, **arrays)


def _field(data, name, shape, dtype):
    if name in data:
        field = data[name]
    elif _blosc is not None:
        packed = data[_packed_name(name, shape, dtype)]
        if packed.dtype != np.uint8 or packed.ndim != 1:
            raise ValueError("invalid packed terrain field")
        # Only the requested layout determines the size of the output buffer.
        output = np.empty(shape, dtype=dtype)
        try:
            raw = _blosc.blosc_decode(packed, out=output.view(np.uint8).ravel(), numthreads=1)
        except _blosc.BloscError as error:
            raise ValueError("invalid compressed terrain field") from error
        if raw.nbytes != output.nbytes:
            raise ValueError("incomplete terrain field")
        return output
    else:
        raise KeyError(name)
    if field.shape != shape or field.dtype != dtype:
        raise ValueError("invalid terrain field")
    return field


def _pack_roots(depth, weights):
    """Omit empty spans of the quarter grid without quantizing either field."""
    width = gcd(64, depth.size)
    active = ((depth != 0) | (weights != 0)).reshape(-1, width).any(axis=1)
    return {
        "active": active,
        "depth": depth.reshape(-1, width)[active],
        "weights": weights.reshape(-1, width)[active],
    }


def _unpack_roots(data, shape):
    size = 4 * shape[0] * shape[1]
    width = gcd(64, size)
    active = _field(data, "active", (size // width,), np.bool_)
    count = np.count_nonzero(active)
    for name, dtype in (("depth", np.float64), ("weights", np.float32)):
        spans = _field(data, name, (count, width), dtype)
        field = np.zeros((len(active), width), dtype=dtype)
        field[active] = spans
        yield field.reshape(shape[0], 2, shape[1], 2)


def _read(path, key, fields, *, root_shape=None):
    try:
        with path.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
            if data["key"].item() != key:
                return None
            result = [_field(data, *spec) for spec in fields]
            if root_shape is not None:
                result.extend(_unpack_roots(data, root_shape))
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
    _store(path, key, field=field)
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
    _store(path, key, **arrays)


def regional_projection(source, key, paths, ranges, near, omitted, roots, origin, pitch, radius):
    """Keep the last regional woodland sums and identify receivers to repaint."""
    path = source.cover_cache / f"{key}.npz"
    inputs = {"nodes": paths.nodes, "ranges": ranges[near], "omitted": omitted}
    shape = paths.shape
    fields = [(name, a.shape, a.dtype) for name, a in inputs.items()]
    fields.extend((
        ("alpha", shape, np.float32),
        ("optical", (*shape, 4), np.float32),
        ("profile", (*shape, 4), np.float32),
    ))
    saved = _read(path, key, fields, root_shape=shape)

    def save(alpha, optical, profile, grid):
        _store(
            path, key, **inputs, alpha=alpha, optical=optical, profile=profile,
            **_pack_roots(*grid),
        )

    if saved is None:
        return None, None, None, save
    nodes, previous, fractions, *sums, depth, weights = saved
    changed = paths.changed_cells(nodes)
    changed[near] |= inputs["ranges"] != previous
    # A geometry handover can change optical depth at every receiver under
    # the crown kernel, including quarters in neighbouring texels.
    dirty = np.zeros(shape, dtype=bool)
    moved = roots[fractions != omitted]
    if len(moved):
        if len(moved) > changed.size // 4:
            return None, None, None, save
        cells = np.floor((moved - origin) / pitch).astype(int)
        dx, dy = np.ceil(radius / pitch).astype(int)
        height, width = shape
        for x in range(-dx, dx + 1):
            cols = np.clip(cells[:, 0] + x, 0, width - 1)
            for y in range(-dy, dy + 1):
                rows = np.clip(cells[:, 1] + y, 0, height - 1)
                dirty[rows, cols] = True
        changed |= dirty
    for field in sums:
        field[changed] = 0
    return sums, changed, (depth, weights, dirty), save if changed.any() else None


def root_heights(source, meshes, xy, visible, sample):
    """Keep support for a stand while its visible subset changes with the eye."""
    directory = getattr(source, "cover_cache", None)
    if directory is None:
        return sample(meshes, xy[visible])
    # Bind every candidate in stand order, including currently hidden trees.
    # A change to any supporting vertex or face invalidates this stand.
    meshes = tuple(meshes)
    inputs = (xy, *(field for mesh in meshes for field in mesh))
    key = cover_key(source, "root-heights-v1", inputs)
    path = directory / f"{key}.npz"
    saved = _read(path, key, [("height", (len(xy),), np.float64)])
    # -inf is a sampled void. Only NaN denotes a site not yet visited.
    height = saved[0] if saved is not None else np.full(len(xy), np.nan)
    missing = visible & np.isnan(height)
    if missing.any():
        height[missing] = sample(meshes, xy[missing])
        _store(path, key, height=height)
    return height[visible]
