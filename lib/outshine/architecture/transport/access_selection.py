"""Select access links used by the operational transport plan."""

from collections import defaultdict, deque
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import shape

from outshine.geometry.geodesy import metres_at
from outshine.sources.tiles import tile_geography
from outshine.terrain.ground_surface import at_grade_width


@dataclass(frozen=True, slots=True)
class AccessOmission:
    tile: tuple[int, int, int]
    source_id: int
    vertices: tuple[tuple[int, int], ...]
    reason: str = "parking branch without a required destination"


def _parking_detail(feature):
    tags = feature["properties"]
    return (
        feature.get("id")
        and tags.get("class") == "service"
        and tags.get("service") == "parking_aisle"
        and not any(tags.get(key) for key in ("brunnel", "layer", "level", "indoor"))
        and all(
            tags.get(mode) in (None, "no", "private")
            for mode in ("foot", "bicycle", "horse", "wheelchair")
        )
        and feature["geometry"]["type"] == "LineString"
        and at_grade_width(tags) is not None
    )


def _line_vertices(feature):
    geometry = feature["geometry"]
    if geometry["type"] == "LineString":
        yield from map(tuple, geometry["coordinates"])
    elif geometry["type"] == "MultiLineString":
        for line in geometry["coordinates"]:
            yield from map(tuple, line)


def _building_access(data, tile, extent, candidates, features):
    buildings = data.get("building")
    if not buildings or not buildings["features"]:
        return ()
    scale = extent / buildings["extent"]
    footprints = shapely.transform(
        [shape(f["geometry"]) for f in buildings["features"]], lambda xy: xy * scale
    )
    index = shapely.STRtree(footprints)
    lat, _ = tile_geography([(0, 0), (extent, extent)], extent, tile)
    longitude_span = 360 / (1 << tile[0])
    metres_per_cell = (
        np.min(metres_at(lat), axis=1) * [longitude_span, abs(lat[1] - lat[0])] / extent
    ).min()
    return tuple(
        i
        for i in candidates
        if index.query(
            shape(features[i]["geometry"]),
            "dwithin",
            distance=at_grade_width(features[i]["properties"]) / metres_per_cell,
        ).size
    )


def select_transport_access(data, tile):
    layer = data.get("transportation")
    if layer is None:
        return data, ()
    features, extent = layer["features"], layer["extent"]
    candidates, buffer_copies = {}, set()
    for i, feature in enumerate(features):
        if not _parking_detail(feature):
            continue
        vertices = tuple(_line_vertices(feature))
        if len(vertices) < 2:
            continue
        x, y = zip(*vertices, strict=True)
        if max(x) < 0 or max(y) < 0 or min(x) > extent or min(y) > extent:
            buffer_copies.add(i)
        elif min(x) > 0 and min(y) > 0 and max(x) < extent and max(y) < extent:
            candidates[i] = vertices

    if candidates:
        for i in _building_access(data, tile, extent, candidates, features):
            del candidates[i]
    omitted = (
        _unused_branches(candidates, features, buffer_copies) if candidates else set()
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


def _unused_branches(candidates, features, buffer_copies):
    incident = defaultdict(set)
    for i, vertices in candidates.items():
        for point in vertices:
            incident[point].add(i)
    fixed, protected_arms = set(), set()
    for i, feature in enumerate(features):
        if i in candidates or i in buffer_copies:
            continue
        anchors = {point for point in _line_vertices(feature) if point in incident}
        fixed.update(anchors)
        tags = feature["properties"]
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
    return omitted
