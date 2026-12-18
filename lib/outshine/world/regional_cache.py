"""Reuse finished regional meshes after live view refinement and seam fitting."""

import json
from contextlib import suppress
from hashlib import sha256
from os import utime
from zipfile import BadZipFile

import numpy as np
import scipy
import shapely

from outshine.geometry.partition_cache import store_partition
from outshine.sources.elevation import Elevation
from outshine.water.axis_channels import ChannelProfile
from outshine.water.connected_water import InletProfile
from outshine.water.river_control import RiverProfile


def surface_key(
    source, dem, tile_id, radius, focal, buildings, terrain, cells, labels, footprints,
    bank_cover, breaks, shore, tile_water, stage_contacts, routes, crossings,
):
    """Bind only inputs consumed after the current terrain was triangulated."""
    if type(dem) is not Elevation or dem.detail is not None or getattr(source, "surveyed_bank_weight", None):
        return None
    # Bump for changes to partitions, shoreline fitting or building construction.
    recipe = (
        "regional-mesh-v1", np.__version__, scipy.__version__, shapely.__version__, shapely.geos_version,
        source.lon, source.lat, source.datum, tuple(source.metres), tuple(tile_id), radius, focal,
        tuple((tile, row["sha256"]) for tile, row in dem.receipts.items()),
        tuple(footprints), tuple(bank_cover), len(breaks), tuple(tile_water), len(shore.contacts),
        shore.neighbor is not None,
    )
    digest = sha256(repr(recipe).encode())
    try:
        digest.update(json.dumps(buildings, separators=(",", ":")).encode())
    except (TypeError, ValueError):
        return None

    def array(values):
        digest.update(repr((values.dtype.str, values.shape)).encode())
        digest.update(np.ascontiguousarray(values))

    for field in (terrain, cells, labels):
        array(field)
    shapes = [
        *footprints.values(), *bank_cover.values(), *breaks, *shore.contacts,
        shore.protection.footprint, shore.revetments, routes["sidewalk"], routes["paving"],
    ]
    if shore.neighbor is not None:
        protection, seam = shore.neighbor
        shapes.extend((protection.footprint, seam))
    bodies = list(shore.bodies)
    for body, _ in tile_water.values():
        peers = stage_contacts.get(id(body), ())
        digest.update(repr((len(peers),)).encode())
        bodies.append(body)
        for lower, rim in peers:
            bodies.append(lower)
            shapes.append(rim)
    for body in bodies:
        profile = body.profile
        if body.control is not None:
            return None
        digest.update(repr((body.level, body.water_class, type(profile).__name__)).encode())
        if profile is None:
            continue
        if type(profile) in (RiverProfile, ChannelProfile):
            shapes.append(profile.axis)
            array(profile.stations_m)
            array(profile.drops_m)
            if isinstance(profile, ChannelProfile):
                digest.update(repr((profile.junction_group,)).encode())
        elif type(profile) is InletProfile:
            shapes.append(profile.mouth)
            digest.update(repr((profile.rise,)).encode())
        else:
            return None
        array(profile.origin)
        array(profile.metres)
    shapes.extend(deck.footprint for deck in crossings)
    array(shapely.get_precision(shapes))
    for data in shapely.to_wkb(shapes, include_srid=True):
        if data is None:
            digest.update(b'\0' * 8)
        else:
            digest.update(len(data).to_bytes(8, "little"))
            digest.update(data)
    return digest.hexdigest()


def read_surface(directory, key):
    path = directory / f"{key}.npz"
    try:
        with np.load(path, allow_pickle=False) as saved:
            if saved["key"].item() != key:
                return None
            names = [
                name if scalar else str(name)
                for name, scalar in zip(saved["names"], saved["numpy_names"], strict=True)
            ]
            products = [(name, saved[f"v{i}"], saved[f"f{i}"]) for i, name in enumerate(names)]
            with suppress(OSError):
                utime(path)
            return products
    except (OSError, BadZipFile, ValueError, EOFError, KeyError, TypeError):
        return None


def store_surface(directory, key, products):
    arrays = {}
    for i, (_, vertices, faces) in enumerate(products):
        arrays[f"v{i}"] = vertices
        arrays[f"f{i}"] = faces
    names = np.asarray([name for name, _, _ in products])
    numpy_names = np.asarray([isinstance(name, np.str_) for name, _, _ in products])
    store_partition(directory / f"{key}.npz", key, names=names, numpy_names=numpy_names, **arrays)
