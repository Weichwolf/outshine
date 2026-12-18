"""Bounded storage of unplaced woodland meshes shared across reference views."""

from contextlib import contextmanager, suppress
from contextvars import ContextVar
from functools import wraps
from hashlib import sha256
from os import utime
from pathlib import Path
from zipfile import BadZipFile

import numpy as np
import scipy

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.partition_cache import store_partition

_directory = ContextVar("woodland_templates", default=None)


@contextmanager
def woodland_templates(source_cache):
    """Scope reuse to the current render, including nested crown projections."""
    directory = None if source_cache is None else Path(source_cache) / "derived" / "woodland-templates"
    token = _directory.set(directory)
    try:
        yield
    finally:
        _directory.reset(token)


def _read(path, key):
    with np.load(path, allow_pickle=False) as data:
        if data["key"].item() != key:
            return None
        meshes = MeshBuffers()
        materials = data["materials"]
        if materials.ndim != 1 or materials.dtype.kind != "U":
            return None
        for i, name in enumerate(materials.tolist()):
            points, faces = data[f"points{i}"], data[f"faces{i}"]
            if (
                points.ndim != 2 or points.shape[1] != 3 or points.dtype.kind != "f"
                or faces.ndim != 2 or faces.shape[1] != 3 or faces.dtype.kind not in "iu"
                or (faces.size and (faces.min() < 0 or faces.max() >= len(points)))
            ):
                return None
            meshes[name] = points, faces
            if f"blend{i}" in data.files:
                blend = data[f"blend{i}"]
                if blend.shape != (len(points),) or blend.dtype.kind != "f":
                    return None
                meshes.surface_blends[name] = blend
    with suppress(OSError):
        utime(path)
    return meshes


def cached_template(build):
    """Store only template geometry. Root contacts and placements stay live."""
    defaults = build.__kwdefaults__ or {}

    @wraps(build)
    def geometry(plant, step, **options):
        directory = _directory.get()
        if directory is None:
            return build(plant, step, **options)
        # Revise when changing mesh generation outside the versioned plant recipe.
        parameters = defaults | options
        # Stand arrays supply NumPy integer season indices, regional draws use the default.
        if isinstance(parameters.get("season"), np.integer):
            parameters["season"] = int(parameters["season"])
        recipe = (
            "tree-mesh-v1", np.__version__, scipy.__version__, plant.identity,
            step, sorted(parameters.items()),
        )
        key = sha256(repr(recipe).encode()).hexdigest()
        path = directory / f"{key}.npz"
        try:
            meshes = _read(path, key)
            if meshes is not None:
                return meshes
        except (OSError, BadZipFile, ValueError, EOFError, KeyError, TypeError):
            pass
        meshes = build(plant, step, **options)
        arrays = {}
        for i, (name, (points, faces)) in enumerate(meshes.items()):
            arrays[f"points{i}"] = np.asarray(points)
            arrays[f"faces{i}"] = np.asarray(faces)
            if name in meshes.surface_blends:
                arrays[f"blend{i}"] = np.asarray(meshes.surface_blends[name])
        store_partition(path, key, materials=np.asarray(list(meshes), dtype=str), **arrays)
        return meshes

    return geometry
