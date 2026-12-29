"""Reuse crossing grades, their access ramps and retaining walls on identical ground."""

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
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import face_polygons
from outshine.geometry.partition_cache import cache_digest, store_partition
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import ROUTE_MATERIALS


def _sampling(surface):
    return surface.xy_tolerance_m, surface.height_tolerance_m, surface.max_faces


def crossing_key(
    crossings, routes, pavement, surfaces, meshes, ground_faces,
    extent, reserved, covered_sources, plinths,
    *, ramps=(), approaches=(), ramp_approaches=(), service_walks=(),
):
    if plinths is None:
        return None
    # Bump for grading, clearance, drainage or frontage rule changes.
    recipe = (
        "ground-crossings-v15-ramp-contacts", np.__version__, scipy.__version__, clarabel.__version__,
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
        if isinstance(value, SurfaceSampler):
            return {"sampler": (value.mesh, *_sampling(value))}
        if isinstance(value, frozenset):
            return {"frozenset": sorted(value)}
        if is_dataclass(value):
            return {type(value).__qualname__: [getattr(value, f.name) for f in fields(value)]}
        if isinstance(value, slice):
            return {"slice": (value.start, value.stop, value.step)}
        if isinstance(value, np.ndarray):
            if value.dtype.hasobject and value.ndim == 1:
                return {"breaks": value.tolist()}
            array(value)
            return {"array": value.shape}
        if isinstance(value, np.generic):
            return value.item()
        raise TypeError

    inputs = (
        crossings, routes, pavement, extent, reserved, ground_faces,
        tuple(c.source in covered_sources for c in crossings),
        plinths.fixed, plinths.reserved, plinths.water, tuple(plinths.eligible),
        plinths.forms, plinths.features, ramps, approaches, ramp_approaches, service_walks,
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


def _wkb(geometry):
    if geometry is None:
        return None
    if shapely.get_precision(geometry):
        raise ValueError("cannot preserve fixed precision in WKB")
    return shapely.to_wkb(geometry, hex=True, include_srid=True)


def _breaks(mesh):
    return shapely.boundary(face_polygons(mesh.vertices[mesh.triangles, :2]))


def _store_route(arrays, prefix, source, route):
    if source is route:
        return None
    # Receiver fits may extend the line and shift its rest landings.
    changed = {"line", "station", "sections", "footprint", "floor", "level_intervals"}
    if any(
        getattr(route, f.name) is not getattr(source, f.name)
        for f in fields(route) if f.name not in changed
    ):
        raise ValueError("new passage constraints")
    arrays[prefix + "station"] = route.station
    arrays[prefix + "sections"] = route.sections
    arrays[prefix + "floor"] = route.floor
    return _wkb(route.line), _wkb(route.footprint), route.level_intervals


def _read_route(data, prefix, source, record):
    if record is None:
        return source
    line, area, levels = record
    line, area = shapely.from_wkb(line), shapely.from_wkb(area)
    station = data[prefix + "station"]
    sections = data[prefix + "sections"]
    floor = data[prefix + "floor"]
    if (
        not isinstance(line, shapely.LineString) or not isinstance(area, shapely.Polygon)
        or station.ndim != 1 or len(station) < 2 or not np.isfinite(station).all()
        or sections.shape != (len(station), 2, 2) or not np.isfinite(sections).all()
        or floor.shape != station.shape or np.isnan(floor).any()
    ):
        raise ValueError("invalid fitted ramp route")
    return replace(
        source, line=line, footprint=area, station=station, sections=sections,
        floor=floor, level_intervals=tuple((a, b) for a, b in levels),
    )


def _store_ramps(arrays, ramps, fitted):
    records = []
    for i, ((start, sides), (floor, walls)) in enumerate(zip(ramps, fitted, strict=True)):
        if floor is start and walls is sides:
            records.append(None)
            continue
        mesh = floor.surface.mesh
        if not np.array_equal(floor.breaks, _breaks(mesh)):
            raise ValueError("independent ramp breaks")
        prefix = f"r{i}_"
        route = _store_route(arrays, prefix, start.route, floor.route)
        arrays[prefix + "vertices"] = mesh.vertices
        arrays[prefix + "faces"] = mesh.triangles
        for j, (edges, heights) in enumerate(walls):
            arrays[prefix + f"edges{j}"] = edges
            arrays[prefix + f"heights{j}"] = heights
        records.append((
            route, _sampling(floor.surface), _wkb(floor.joined_edge),
            [_wkb(x) for x in floor.side_openings], _wkb(floor.receiving_branch), len(walls),
        ))
    return records


def _read_ramps(data, ramps, records):
    for i, (ramp, record) in enumerate(zip(ramps, records, strict=True)):
        if record is None:
            yield ramp
            continue
        floor, _ = ramp
        route, sampling, edge, openings, branch, count = record
        prefix = f"r{i}_"
        mesh = Mesh(data[prefix + "vertices"], data[prefix + "faces"])
        floor = replace(
            floor, route=_read_route(data, prefix, floor.route, route),
            surface=SurfaceSampler(mesh, *sampling), breaks=_breaks(mesh),
            joined_edge=shapely.from_wkb(edge), receiving_branch=shapely.from_wkb(branch),
            side_openings=tuple(shapely.from_wkb(item) for item in openings),
        )
        walls = []
        if count < 0:
            raise ValueError("invalid ramp wall count")
        for j in range(count):
            edges, heights = data[prefix + f"edges{j}"], data[prefix + f"heights{j}"]
            if (
                edges.shape != (len(edges), 2, 3) or heights.shape != edges.shape[:2]
                or not np.isfinite(edges).all() or not np.isfinite(heights).all()
            ):
                raise ValueError("invalid ramp wall")
            walls.append((edges, heights))
        yield floor, tuple(walls)


def store_crossings(path, key, original, result, edits):
    crossings, ramps, approaches = original
    built, fitted, revised = result
    # Omitted crossings and revised approaches need a fresh search.
    if len(crossings) != len(built) or tuple(approaches) != revised:
        return
    profiles = []
    for source, product in zip(crossings, built, strict=True):
        if replace(
            source, walking_profile=product.walking_profile,
            connected_course=product.connected_course, profile_change_m=product.profile_change_m,
        ) != product:
            return
        try:
            profiles.append((
                _wkb(product.walking_profile), _wkb(product.connected_course), product.profile_change_m,
            ))
        except ValueError:
            return
    arrays = {}
    for i, (vertices, faces) in enumerate(edits.values()):
        arrays[f"v{i}"] = vertices
        arrays[f"f{i}"] = faces
    try:
        records = _store_ramps(arrays, ramps, fitted)
    except ValueError:
        return
    metadata = json.dumps((profiles, list(edits), records))
    store_partition(path, key, metadata=np.array(metadata), **arrays)


def read_crossings(path, key, original, names):
    crossings, ramps, approaches = original
    try:
        with np.load(path, allow_pickle=False) as data:
            if data["key"].item() != key:
                return None
            profiles, materials, records = json.loads(data["metadata"].item())
            products = []
            for source, (line, course, change) in zip(crossings, profiles, strict=True):
                profile = shapely.from_wkb(line)
                connected = shapely.from_wkb(course)
                if (
                    not isinstance(profile, shapely.LineString)
                    or (connected is not None and not isinstance(connected, shapely.LineString))
                    or not np.isfinite(change)
                ):
                    return None
                products.append(replace(
                    source, walking_profile=profile, connected_course=connected, profile_change_m=change,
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
            fitted = tuple(_read_ramps(data, ramps, records))
            with suppress(OSError):
                utime(path)
            return (tuple(products), fitted, tuple(approaches)), edits
    except (
        OSError, ValueError, TypeError, LookupError, EOFError, BadZipFile, shapely.errors.GEOSException,
    ):
        return None
