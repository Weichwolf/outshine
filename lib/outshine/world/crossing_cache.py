"""Reuse a completed at-grade crossing plan on identical fitted surfaces."""

import json
from contextlib import suppress
from dataclasses import fields, is_dataclass, replace
from os import utime
from zipfile import BadZipFile

import clarabel
import numpy as np
import scipy
import shapely

from outshine.architecture.transport.pavement_junction_fit import JUNCTION_BUDGET
from outshine.geometry.partition_cache import cache_digest, store_partition
from outshine.terrain.ground_surface import ROUTE_MATERIALS


def crossing_key(
    crossings, routes, pavement, surfaces, meshes, ground_faces,
    extent, reserved, covered_sources, plinths,
):
    if plinths is None:
        return None
    # Bump for grading, clearance, drainage or frontage rule changes.
    recipe = (
        "ground-crossings-v13-walk-shoulders", np.__version__, scipy.__version__, clarabel.__version__,
        shapely.__version__, shapely.geos_version, JUNCTION_BUDGET,
    )
    digest = cache_digest(repr(recipe).encode())
    shapes = []

    def array(values):
        values = np.ascontiguousarray(values)
        if values.dtype.hasobject:
            raise TypeError
        digest.update(repr((values.dtype.str, values.shape)).encode())
        digest.update(values)

    def encode(value):
        if isinstance(value, shapely.Geometry):
            shapes.append(value)
            return {"geometry": len(shapes)}
        if is_dataclass(value):
            return {type(value).__qualname__: [getattr(value, f.name) for f in fields(value)]}
        if isinstance(value, slice):
            return {"slice": (value.start, value.stop, value.step)}
        if isinstance(value, np.ndarray):
            array(value)
            return {"array": value.shape}
        if isinstance(value, np.generic):
            return value.item()
        raise TypeError

    inputs = (
        crossings, routes, pavement, extent, reserved, ground_faces,
        tuple(c.source in covered_sources for c in crossings),
        plinths.fixed, plinths.reserved, plinths.water, tuple(plinths.eligible),
        plinths.forms, plinths.features,
    )
    try:
        digest.update(json.dumps(inputs, default=encode, allow_nan=False).encode())
        array(shapely.get_precision(shapes))
        for data in shapely.to_wkb(shapes, include_srid=True):
            digest.update(len(data).to_bytes(8, "little"))
            digest.update(data)
        # Plinth checks also read adjacent rail and pavement outside the edited set.
        extra = (*ROUTE_MATERIALS, "rail ballast", "tram slab")
        for name in dict.fromkeys((*surfaces, *extra)):
            if name in surfaces or name in meshes:
                digest.update(repr(name).encode())
                for values in surfaces[name] if name in surfaces else meshes[name]:
                    array(values)
    except (TypeError, ValueError):
        return None
    return digest.hexdigest()


def _line(geometry):
    if geometry is None:
        return None
    if shapely.get_precision(geometry):
        raise ValueError("cannot preserve fixed precision in WKB")
    return shapely.to_wkb(geometry, hex=True, include_srid=True)


def store_crossings(path, key, crossings, built, edits):
    # Keep the live source references. Only the fitted profiles and courses
    # may change in this record. Omitted crossings require a fresh search.
    if len(crossings) != len(built):
        return
    profiles = []
    for original, product in zip(crossings, built, strict=True):
        if replace(
            original, walking_profile=product.walking_profile,
            connected_course=product.connected_course, profile_change_m=product.profile_change_m,
        ) != product:
            return
        try:
            profiles.append((
                _line(product.walking_profile), _line(product.connected_course), product.profile_change_m,
            ))
        except ValueError:
            return
    arrays = {}
    for i, (vertices, faces) in enumerate(edits.values()):
        arrays[f"v{i}"] = vertices
        arrays[f"f{i}"] = faces
    metadata = json.dumps((profiles, list(edits)))
    store_partition(path, key, metadata=np.array(metadata), **arrays)


def read_crossings(path, key, crossings, names):
    try:
        with np.load(path, allow_pickle=False) as data:
            if data["key"].item() != key:
                return None
            profiles, materials = json.loads(data["metadata"].item())
            products = []
            for original, (line, course, change) in zip(crossings, profiles, strict=True):
                profile = shapely.from_wkb(line)
                connected = shapely.from_wkb(course)
                if (
                    not isinstance(profile, shapely.LineString)
                    or (connected is not None and not isinstance(connected, shapely.LineString))
                    or not np.isfinite(change)
                ):
                    return None
                products.append(replace(
                    original, walking_profile=profile, connected_course=connected, profile_change_m=change,
                ))
            edits = {}
            for i, name in enumerate(materials):
                vertices, faces = data[f"v{i}"], data[f"f{i}"]
                if (
                    name not in names or name in edits
                    or vertices.shape != (len(vertices), 3) or not np.isfinite(vertices).all()
                    or faces.shape != (len(faces), 3) or faces.dtype.kind not in "iu"
                    or np.any(faces < 0) or np.any(faces >= len(vertices))
                ):
                    return None
                edits[name] = vertices, faces
            with suppress(OSError):
                utime(path)
            return tuple(products), edits
    except (OSError, ValueError, TypeError, KeyError, EOFError, BadZipFile, shapely.errors.GEOSException):
        return None
