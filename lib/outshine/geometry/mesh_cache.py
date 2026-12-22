"""Store ordered mesh parts in one flat buffer per numeric type."""

import json
from contextlib import suppress
from os import utime
from zipfile import BadZipFile

import numpy as np

from outshine.geometry.packed_arrays import add_mesh_buffer, read_mesh_buffer
from outshine.geometry.partition_cache import store_partition
from outshine.geometry.triangle_indices import is_sequential, sequential_faces


def store_surface(directory, key, products, *, shared_vertices=None):
    groups = {}

    def describe(array):
        kind = array.dtype.str
        groups.setdefault(kind, []).append(array)
        return kind, array.shape

    parts = [
        (
            int(name) if isinstance(name, np.integer) else name, isinstance(name, np.str_),
            None if vertices is shared_vertices else describe(vertices),
            None if vertices is not shared_vertices and is_sequential(faces, vertices) else describe(faces),
        )
        for name, vertices, faces in products
    ]
    buffers = {}
    for kind, arrays in groups.items():
        add_mesh_buffer(buffers, kind, np.concatenate(arrays, axis=None, dtype=kind))
    store_partition(directory / f"{key}.npz", key, parts=np.asarray(json.dumps(parts)), **buffers)


def read_surface(directory, key, *, shared_vertices=None):
    path = directory / f"{key}.npz"
    try:
        with np.load(path, allow_pickle=False) as saved:
            if saved["key"].item() != key:
                return None
            remaining = {}

            def take(description):
                kind, shape = description
                if kind not in remaining:
                    remaining[kind] = read_mesh_buffer(saved, kind)
                data = remaining[kind]
                if data.dtype.str != kind or data.ndim != 1:
                    raise ValueError("invalid mesh buffer")
                rows, columns = shape
                size = rows * columns
                remaining[kind] = data[size:]
                return data[:size].reshape(shape)

            def points(description):
                if description is not None:
                    return take(description)
                if shared_vertices is None:
                    raise ValueError("missing shared terrain vertices")
                return shared_vertices

            products = []
            for name, scalar, vertices, faces in json.loads(saved["parts"].item()):
                xyz = points(vertices)
                if faces is None:
                    if vertices is None or len(xyz) % 3:
                        return None
                    indices = sequential_faces(len(xyz) // 3)
                else:
                    indices = take(faces)
                products.append((np.str_(name) if scalar else name, xyz, indices))
            if any(len(data) for data in remaining.values()):
                return None
            with suppress(OSError):
                utime(path)
            return products
    except (OSError, BadZipFile, ValueError, EOFError, KeyError, TypeError, OverflowError):
        return None
