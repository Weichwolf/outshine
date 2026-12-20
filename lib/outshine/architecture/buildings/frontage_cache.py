"""Reuse entrance plans across views of the same fitted building sites."""

import json
from contextlib import suppress
from dataclasses import fields
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from os import utime
from zipfile import BadZipFile

import numpy as np
import scipy
import shapely

from outshine.contracts import Mesh
from outshine.geometry.partition_cache import store_partition
from outshine.terrain.ground_surface import SOIL_MATERIALS

from .entrance_walks import FIT_BUDGET, EntranceWalk, walk_timeout
from .entrances import EntranceFloor, Frontage, frontages


def _key(forms, neighbours, features, water, ground, pavement, wall_ground):
    """Bind the inputs read by frontages before camera-dependent facade drawing."""
    try:
        solver = version("clarabel")
    except PackageNotFoundError:
        return None
    # Bump when the entrance, stair or walk fitting rules change.
    recipe = (
        "frontages-v3", np.__version__, scipy.__version__, shapely.__version__,
        shapely.geos_version, solver, FIT_BUDGET, wall_ground is not None,
    )
    digest = sha256(repr(recipe).encode())

    def array(values):
        values = np.ascontiguousarray(values)
        digest.update(repr((values.shape, values.dtype.str)).encode())
        digest.update(values)

    shapes = [water]
    for form, adjacent in zip(forms, neighbours, strict=True):
        piers = form.piers if form.passages else ()
        digest.update(repr((
            form.bottom, form.top, bool(form.foundation), form.group, form.station is not None,
            tuple(bool(item.ground_branches) for item in form.passages),
            form.soffit, len(piers), len(adjacent),
        )).encode())
        shapes.extend((form.polygon, *piers))
        for volume, owns_face in adjacent:
            digest.update(repr((volume.bottom, volume.top, owns_face)).encode())
            shapes.append(volume.footprint)
    for layer, geometry, tags in features:
        if layer in ("transportation", "poi"):
            digest.update(repr((layer, tags)).encode())
            shapes.append(geometry)
    array(shapely.get_precision(shapes))
    for data in shapely.to_wkb(shapes, include_srid=True):
        digest.update(len(data).to_bytes(8, "little"))
        digest.update(data)

    supports = (*SOIL_MATERIALS, "rail ballast", "tram slab")
    for surfaces, names in ((ground, supports), (pavement, tuple(pavement))):
        digest.update(repr(tuple(name for name in names if name in surfaces)).encode())
        for name in names:
            if name in surfaces:
                for values in surfaces[name]:
                    array(values)
    if wall_ground is not None:
        # This index may predate the current paving. Bind its actual triangles.
        array(shapely.get_coordinates(wall_ground.index.geometries))
        array(wall_ground.origins)
        array(wall_ground.slopes)
        array(wall_ground.maximum)
    return digest.hexdigest()


def _encode(fronts):
    # Multiple entrances may share a single court. Preserve that identity so
    # pave_entrances emits the fitted surface and its retaining edges only once.
    walks = {}

    def encode(value):
        if isinstance(value, EntranceWalk):
            if id(value) in walks:
                return {"ref": walks[id(value)]}
            walks[id(value)] = len(walks)
        if isinstance(value, (Frontage, EntranceFloor, EntranceWalk, Mesh)):
            return {type(value).__name__: [encode(getattr(value, f.name)) for f in fields(value)]}
        if isinstance(value, shapely.Geometry):
            return {
                "shape": shapely.to_wkb(value, hex=True, include_srid=True),
                "grid": shapely.get_precision(value),
            }
        if isinstance(value, (np.ndarray, np.generic)):
            return {"dtype": value.dtype.str, "size": value.shape, "data": value.tobytes().hex()}
        if isinstance(value, tuple):
            return [encode(item) for item in value]
        return value

    return json.dumps([(int(i), encode(front)) for i, front in fronts.items()], allow_nan=False).encode()


def _decode(payload):
    walks = []
    classes = {cls.__name__: cls for cls in (Frontage, EntranceFloor, EntranceWalk, Mesh)}

    def decode(value):
        if isinstance(value, list):
            return tuple(map(decode, value))
        if not isinstance(value, dict):
            return value
        if "ref" in value:
            return walks[value["ref"]]
        if "shape" in value:
            geometry = shapely.from_wkb(value["shape"])
            if value["grid"]:
                geometry = shapely.set_precision(geometry, value["grid"], mode="pointwise")
            return geometry
        if "dtype" in value:
            dtype = np.dtype(value["dtype"])
            if dtype.kind not in "biuf":
                raise ValueError("Expected numeric entrance data")
            array = np.frombuffer(bytes.fromhex(value["data"]), dtype=dtype)
            return array.reshape(value["size"]).copy() if value["size"] else array[0]
        name, = value
        item = classes[name](*map(decode, value[name]))
        if isinstance(item, EntranceWalk):
            walks.append(item)
        return item

    return {i: decode(front) for i, front in json.loads(payload)}


def _read(path, key):
    try:
        with np.load(path, allow_pickle=False) as data:
            if data["key"].item() != key:
                return None
            payload = data["plans"].tobytes()
            if sha256(payload).hexdigest() != data["digest"].item():
                return None
            result = _decode(payload)
        with suppress(OSError):
            utime(path)
        return result
    except (OSError, BadZipFile, EOFError, KeyError, ValueError, TypeError, IndexError, shapely.errors.GEOSException):
        return None


def fitted_frontages(forms, neighbours, features, water, ground, pavement, wall_ground, *, cache):
    args = forms, neighbours, features, water, ground, pavement, wall_ground
    key = _key(*args) if cache is not None and forms else None
    if key is None:
        return frontages(*args, cache=cache)
    path = cache / f"{key}.npz"
    saved = _read(path, key)
    if saved is not None:
        return saved
    token = walk_timeout.set(False)
    try:
        result = frontages(*args, cache=cache)
        if result and not walk_timeout.get():
            payload = _encode(result)
            # Reapplying a GEOS precision grid can move a coordinate by an ulp.
            if _encode(_decode(payload)) == payload:
                store_partition(
                    path, key, plans=np.frombuffer(payload, dtype=np.uint8),
                    digest=np.array(sha256(payload).hexdigest()),
                )
        return result
    finally:
        walk_timeout.reset(token)
