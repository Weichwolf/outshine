"""Reuse absolute street profiles before solving the shared crown vertices."""

import json
from contextlib import suppress
from hashlib import sha256
from os import utime
from zipfile import BadZipFile

import clarabel
import numpy as np
import scipy
import shapely

from outshine.architecture.transport.crown_constraints import CrownConstraints
from outshine.geometry.partition_cache import store_partition

from .crown_surface import CrownPatch


def patch_inputs(source, vectors):
    """Include the entire available halo, after access selection and tag enrichment."""
    options = source._route_window_options
    elevation = [(tile, row["sha256"]) for tile, row in source.dem.receipts.items()]
    detail = [(row.get("tile"), row["sha256"]) for row in source.detail_receipts]
    # Bump when changing grade, tram alignment or crossfall construction.
    recipe = (
        "road-patch-v3", np.__version__, scipy.__version__, clarabel.__version__,
        shapely.__version__, shapely.geos_version, elevation, detail,
        options["detail_provider"], options["detail_raster"], sorted(source.dry_intermittent_ids),
    )
    digest = sha256(repr(recipe).encode())
    protection = getattr(source.dem.detail, "route_weight", None)
    if protection is not None:
        digest.update(repr((protection.shape, protection.dtype.str)).encode())
        digest.update(np.ascontiguousarray(protection))
    for tile, layers in vectors.items():
        digest.update(repr(tile).encode())
        try:
            digest.update(json.dumps(layers, separators=(",", ":")).encode())
        except (TypeError, ValueError):
            # An extension may provide non-JSON attributes. Fit those directly.
            return None
    return digest


def _read(path, key, shape):
    try:
        with np.load(path, allow_pickle=False) as data:
            if data["key"].item() != key:
                return None
            prior, target = data["prior"], data["target"]
            if any(a.shape != shape or not np.isfinite(a).all() for a in (prior, target)):
                return None
            constraints = None
            if data["constrained"].item():
                constraints = CrownConstraints(
                    data["vertices"], data["coefficients"], data["lower"], data["upper"],
                )
                nodes = constraints.vertices
                if (
                    nodes.shape != (len(constraints.lower), 3)
                    or constraints.coefficients.shape != nodes.shape
                    or constraints.upper.shape != constraints.lower.shape
                    or nodes.dtype.kind not in "iu"
                    or np.any((nodes < 0) | (nodes >= prior.size))
                ):
                    return None
            with suppress(OSError):
                utime(path)
            return CrownPatch(prior, target, constraints)
    except (OSError, BadZipFile, ValueError, EOFError, KeyError, TypeError):
        return None


def cached_patch(directory, inputs, tile, axes, build):
    digest = inputs.copy()
    digest.update(repr(tile).encode())
    for axis in axes:
        digest.update(np.ascontiguousarray(axis))
    key = digest.hexdigest()
    path = directory / f"{key}.npz"
    patch = _read(path, key, (len(axes[1]), len(axes[0])))
    if patch is not None:
        return *axes, patch
    result = build(tile)
    if result is not None:
        patch = result[2]
        constraints = patch.constraints
        arrays = {}
        if constraints is not None:
            arrays = {
                "vertices": constraints.vertices, "coefficients": constraints.coefficients,
                "lower": constraints.lower, "upper": constraints.upper,
            }
        store_partition(
            path, key, prior=patch.prior, target=patch.target,
            constrained=np.asarray(constraints is not None), **arrays,
        )
    return result
