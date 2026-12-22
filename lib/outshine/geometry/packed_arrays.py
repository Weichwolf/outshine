"""Optional lossless packing for numeric fields in local NPZ caches."""

from math import prod

import numpy as np

try:
    import imagecodecs
except ImportError:
    _blosc = None
else:
    _blosc = imagecodecs if imagecodecs.BLOSC.available else None


def _packed_name(name, shape, dtype):
    # The packed bytes no longer carry an ndarray header. Bind the member
    # to its exact layout so a same-size field cannot be reinterpreted.
    dimensions = "x".join(map(str, shape))
    return f"{name}.{np.dtype(dtype).str}.{dimensions}.blosc"


def add_field(arrays, name, field, *, level, typesize):
    if _blosc is not None and 32768 <= field.nbytes < 1 << 30 and field.dtype.kind in "buif":
        try:
            packed = _blosc.blosc_encode(
                np.ascontiguousarray(field).view(np.uint8), level, compressor="lz4", shuffle="shuffle",
                typesize=typesize, numthreads=1,
            )
        except _blosc.BloscError:
            pass
        else:
            if len(packed) < field.nbytes:
                arrays[_packed_name(name, field.shape, field.dtype)] = np.frombuffer(packed, np.uint8)
                return
    arrays[name] = field


def read_field(data, name, shape, dtype):
    if name in data:
        field = data[name]
    elif _blosc is not None:
        packed = data[_packed_name(name, shape, dtype)]
        if packed.dtype != np.uint8 or packed.ndim != 1:
            raise ValueError("invalid packed array")
        # Only the requested layout determines the size of the output buffer.
        output = np.empty(shape, dtype=dtype)
        try:
            raw = _blosc.blosc_decode(packed, out=output.view(np.uint8).ravel(), numthreads=1)
        except _blosc.BloscError as error:
            raise ValueError("invalid compressed array") from error
        if raw.nbytes != output.nbytes:
            raise ValueError("incomplete array")
        return output
    else:
        raise KeyError(name)
    if field.shape != shape or field.dtype != dtype:
        raise ValueError("invalid array")
    return field


def add_mesh_buffer(arrays, name, indices):
    # Consecutive indices share high bytes even when entire triangles differ.
    if indices.dtype.kind in "iu":
        add_field(arrays, name, indices, level=1, typesize=indices.itemsize)
    else:
        arrays[name] = indices


def read_mesh_buffer(data, name):
    if name in data:
        return data[name]
    # Mesh buffers have variable lengths. Accept only a flat index stream
    # or a triangle table within the same byte bound as the writer.
    for member in data.files:
        if member.startswith(name + ".") and member.endswith(".blosc"):
            _, kind, dimensions, _ = member.split(".")
            if len(kind) != 3 or kind[0] not in "<>|" or kind[1] not in "iu" or kind[2] not in "1248":
                raise ValueError("invalid index type")
            shape = tuple(map(int, dimensions.split("x")))
            if not (len(shape) == 1 or (len(shape) == 2 and shape[1] == 3)):
                raise ValueError("invalid index shape")
            dtype = np.dtype(kind)
            if not 32768 <= prod(shape) * dtype.itemsize < 1 << 30:
                raise ValueError("invalid index size")
            return read_field(data, name, shape, dtype)
    raise KeyError(name)
