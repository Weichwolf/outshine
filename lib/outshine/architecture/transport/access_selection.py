"""Select access links used by the operational transport plan."""

from collections import defaultdict, deque
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import shape

from outshine.geometry.geodesy import metres_at
from outshine.sources.tiles import tile_geography
from outshine.sources.vector_geometry import tile_shapes
from outshine.terrain.ground_surface import GroundRouteReplacement, at_grade_width


@dataclass(frozen=True, slots=True)
class AccessOmission:
    tile: tuple[int, int, int]
    source_id: int
    vertices: tuple[tuple[int, int], ...]
    reason: str = "parking branch without a required destination"
    replacement_ids: tuple[int, ...] = ()


def _optional_parking(tags):
    return (
        tags.get("class") == "service"
        and tags.get("service") == "parking_aisle"
        and tags.get("subclass") != "corridor"
        and not any(tags.get(key) for key in ("level", "indoor", "junction"))
        and all(
            tags.get(mode) in (None, "no", "private")
            for mode in ("foot", "bicycle", "horse", "wheelchair")
        )
    )


def auxiliary_parking_aisle(feature):
    return (
        feature.get("id")
        and _optional_parking(feature["properties"])
        and feature["geometry"]["type"] == "LineString"
    )


def line_vertices(feature):
    geometry = feature["geometry"]
    if geometry["type"] == "LineString":
        yield from map(tuple, geometry["coordinates"])
    elif geometry["type"] == "MultiLineString":
        for line in geometry["coordinates"]:
            yield from map(tuple, line)


def tile_cell_metres(tile, extent):
    lat, _ = tile_geography([(0, 0), (extent, extent)], extent, tile)
    longitude_span = 360 / (1 << tile[0])
    return float(
        (
            np.min(metres_at(lat), axis=1)
            * [longitude_span, abs(lat[1] - lat[0])]
            / extent
        ).min()
    )


def _tile_geometry(layer, extent):
    if layer and layer["features"]:
        scale = extent / layer["extent"]
        return shapely.transform(
            tile_shapes([f["geometry"] for f in layer["features"]]), lambda xy: xy * scale
        )
    return ()


def building_index(data, extent):
    return shapely.STRtree(_tile_geometry(data.get("building"), extent))


def building_access(data, tile, extent, candidates, features):
    index = shapely.STRtree(
        [
            *_tile_geometry(data.get("building"), extent),
            *_tile_geometry(data.get("poi"), extent),
        ]
    )
    if not len(index):
        return ()
    metres_per_cell = tile_cell_metres(tile, extent)
    return tuple(
        i
        for i in candidates
        if index.query(
            shape(features[i]["geometry"]),
            "dwithin",
            distance=at_grade_width(
                features[i]["properties"] | {"layer": 0, "brunnel": None}
            )
            / metres_per_cell,
        ).size
    )


def select_transport_access(data, tile):
    layer = data.get("transportation")
    if layer is None:
        return data, ()
    features, extent = layer["features"], layer["extent"]
    candidates, buffer_copies = {}, set()
    for i, feature in enumerate(features):
        tags = feature["properties"]
        if not auxiliary_parking_aisle(feature):
            continue
        vertices = tuple(line_vertices(feature))
        if len(vertices) < 2:
            continue
        x, y = zip(*vertices, strict=True)
        if max(x) < 0 or max(y) < 0 or min(x) > extent or min(y) > extent:
            buffer_copies.add(i)
        elif (
            not tags.get("brunnel")
            and at_grade_width(tags) is not None
            and min(x) > 0
            and min(y) > 0
            and max(x) < extent
            and max(y) < extent
        ):
            candidates[i] = vertices

    if candidates:
        for i in building_access(data, tile, extent, candidates, features):
            del candidates[i]
    omitted = (
        _unused_branches(
            candidates,
            (
                (line_vertices(feature), feature["properties"])
                for i, feature in enumerate(features)
                if i not in candidates and i not in buffer_copies
            ),
        )
        if candidates
        else set()
    )
    excluded = omitted | buffer_copies
    if not excluded:
        return data, ()
    retained = [f for i, f in enumerate(features) if i not in excluded]
    return (
        data | {"transportation": layer | {"features": retained}},
        tuple(
            AccessOmission(tile, features[i]["id"], candidates[i])
            for i in sorted(omitted)
        ),
    )


def select_site_access(routes, destinations, domain):
    candidates = {}
    sites = shapely.STRtree(destinations)
    boundary = domain.boundary
    for i, (axis, tags) in enumerate(routes):
        if (
            not tags.get("id")
            or not _optional_parking(tags)
            or axis.geom_type != "LineString"
            or tags.get("brunnel")
            or (width := at_grade_width(tags)) is None
            or not domain.contains_properly(axis)
            or boundary.distance(axis) <= width
            or len(sites.query(axis, "dwithin", distance=width))
        ):
            continue
        vertices = tuple(map(tuple, shapely.get_coordinates(axis)))
        if len(vertices) >= 2:
            candidates[i] = vertices
    if not candidates:
        return ()
    required = (
        (map(tuple, shapely.get_coordinates(axis)), tags)
        for i, (axis, tags) in enumerate(routes)
        if i not in candidates and axis.geom_type in ("LineString", "MultiLineString")
    )
    retired = _unused_branches(candidates, required)
    return tuple(
        GroundRouteReplacement(tags["id"], axis)
        for i in sorted(retired)
        for axis, tags in (routes[i],)
    )


def _unused_branches(candidates, required):
    incident = defaultdict(set)
    for i, vertices in candidates.items():
        for point in vertices:
            incident[point].add(i)
    fixed, protected_arms = set(), set()
    for vertices, tags in required:
        anchors = {point for point in vertices if point in incident}
        fixed.update(anchors)
        if (
            tags.get("brunnel")
            or tags.get("layer")
            or tags.get("class")
            in {
                "rail",
                "transit",
            }
        ):
            protected_arms.update(i for point in anchors for i in incident[point])
    degree = {
        i: sum(point in fixed or len(incident[point]) > 1 for point in set(vertices))
        for i, vertices in candidates.items()
    }
    pending = deque(i for i in candidates if degree[i] < 2 and i not in protected_arms)
    omitted = set()
    while pending:
        i = pending.popleft()
        omitted.add(i)
        for point in set(candidates[i]):
            peers = incident[point]
            peers.remove(i)
            if point not in fixed and len(peers) == 1:
                (peer,) = peers
                degree[peer] -= 1
                if degree[peer] == 1 and peer not in protected_arms:
                    pending.append(peer)
    remaining = candidates.keys() - omitted
    while remaining:
        seed = remaining.pop()
        component, points = {seed}, set()
        pending = [seed]
        while pending:
            fresh = set(candidates[pending.pop()]) - points
            points.update(fresh)
            for point in fresh - fixed:
                peers = incident[point] & remaining
                remaining.difference_update(peers)
                pending.extend(peers)
                component.update(peers)
        if len(points & fixed) <= 1 and component.isdisjoint(protected_arms):
            omitted.update(component)
    return omitted
