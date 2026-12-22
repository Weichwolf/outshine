"""Reuse finished regional meshes after live view refinement and seam fitting."""

import json
from itertools import chain

import numpy as np
import scipy
import shapely

from outshine.architecture.transport.bridge_approach import BridgeApproach
from outshine.architecture.transport.bridge_contacts import BankCut
from outshine.architecture.transport.endpoint_grades import EndpointTransition
from outshine.architecture.transport.water_span import WaterSpan
from outshine.geometry.partition_cache import cache_digest
from outshine.sources.elevation import Elevation
from outshine.sources.tile_rings import TileRings
from outshine.water.axis_channels import ChannelProfile
from outshine.water.connected_water import InletProfile
from outshine.water.river_control import RiverControl, RiverProfile


def _ring_key(coordinates):
    """Hash the same ring and shell boundaries for packed and nested MVT data."""
    if isinstance(coordinates, TileRings):
        xy, rings, polygons = coordinates.xy, coordinates.rings, coordinates.polygons
    else:
        parts = list(chain.from_iterable(coordinates))
        xy = np.asarray(list(chain.from_iterable(parts)))
        rings = np.cumsum([0, *map(len, parts)], dtype=np.int64)
        polygons = np.cumsum([0, *map(len, coordinates)], dtype=np.int64)
    digest = cache_digest()
    for values in (xy, rings, polygons):
        if values.dtype.kind not in "iuf":
            raise TypeError("numeric tile coordinates required")
        digest.update(repr((values.dtype.str, values.shape)).encode())
        digest.update(np.ascontiguousarray(values))
    return digest.hexdigest()


def _building_key(layer):
    # Hash packed rings without expanding every XY pair into a Python list.
    # Keep feature order, IDs, properties and all other geometry in the key.
    if layer:
        features = []
        for feature in layer["features"]:
            geometry = feature["geometry"]
            if geometry["type"] == "MultiPolygon":
                geometry = geometry | {"coordinates": _ring_key(geometry["coordinates"])}
                feature = feature | {"geometry": geometry}
            features.append(feature)
        layer = layer | {"features": features}
    return json.dumps(layer, separators=(",", ":")).encode()


def surface_key(
    source, dem, tile_id, radius, focal, buildings, terrain, cells, labels, footprints,
    bank_cover, breaks, shore, tile_water, stage_contacts, routes, crossings,
    *, graded, raster,
):
    """Bind only inputs consumed after the current terrain was triangulated."""
    if type(dem) is not Elevation or dem.detail is not None or getattr(source, "surveyed_bank_weight", None):
        return None
    # Bump for changes to partitions, shoreline fitting or building construction.
    recipe = (
        "regional-mesh-v4", np.__version__, scipy.__version__, shapely.__version__, shapely.geos_version,
        source.lon, source.lat, source.datum, tuple(source.metres), tuple(tile_id), radius, focal,
        tuple((tile, row["sha256"]) for tile, row in dem.receipts.items()),
        tuple(footprints), tuple(bank_cover), len(breaks), tuple(tile_water), len(shore.contacts),
        shore.neighbor is not None, tuple(graded), bool(raster),
    )
    digest = cache_digest(repr(recipe).encode())
    try:
        digest.update(_building_key(buildings))
    except (TypeError, ValueError):
        return None

    def array(values):
        digest.update(repr((values.dtype.str, values.shape)).encode())
        digest.update(np.ascontiguousarray(values))

    # Distant roofs and walls use the original grid before stitching and refinement.
    for field in (terrain, cells, labels, *raster):
        array(field)
    shapes = [
        *footprints.values(), *bank_cover.values(), *breaks, *shore.contacts,
        shore.protection.footprint, shore.revetments, routes.get("sidewalk"), routes.get("paving"),
    ]
    for work, material in graded.values():
        if type(work) is BankCut:
            span = work.deck
            digest.update(repr(("cut", material, work.depth)).encode())
        elif type(work) is BridgeApproach and type(work.profile) is EndpointTransition:
            span = work.span
            digest.update(repr(("approach", material)).encode())
            shapes.append(work.mouth_edge)
            for field in (work.origin, work.direction, work.profile.breaks, work.profile.coefficients):
                array(field)
        else:
            return None
        if type(span) is not WaterSpan:
            return None
        shapes.append(work.retaining_edge)
        array(span.origin)
        array(span.direction)
        digest.update(repr((span.elevation, span.grade, span.crown)).encode())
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
        control = body.control
        digest.update(repr(control is not None).encode())
        if control is not None:
            if type(control) is not RiverControl:
                return None
            digest.update(repr((control.upstream_m, control.retaining_limits_m)).encode())
            if control.retaining_limits_m is not None:
                # The retaining taper depends on the gate and downstream direction.
                array(np.stack(control.section_frame(source)))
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
