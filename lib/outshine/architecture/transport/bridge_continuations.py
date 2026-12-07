"""Resolve untyped links between observed bridge carriageways."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise

from .road_grades import GRADE_LIMITS
from .route_graph import _attributes
from .route_tiles import opposing_spokes


@dataclass(frozen=True, slots=True)
class BridgeContinuation:
    tile: tuple[int, int, int]
    source_id: int
    between: tuple[int, int]


def _lines(feature):
    geometry = feature["geometry"]
    if geometry["type"] == "LineString":
        return (geometry["coordinates"],)
    if geometry["type"] == "MultiLineString":
        return geometry["coordinates"]
    return ()


def _road(feature):
    attributes = _attributes(feature["properties"])
    family, layer, _, floor, indoor = attributes.domain
    if (
        attributes.kind in GRADE_LIMITS
        and family == "land"
        and layer is not None
        and layer > 0
        and not (floor or indoor)
    ):
        return attributes
    return None


def _continued_bridge(index, vertices, road, incidence, features):
    level = road.domain[1]
    if any(len(incidence[level, p]) != 2 for p in vertices):
        return None
    identifiers = []
    for endpoint, neighbour, towards in (
        (vertices[0], vertices[1], 1),
        (vertices[-1], vertices[-2], -1),
    ):
        others = [arm for arm in incidence[level, endpoint] if arm[0] != index]
        if len(others) != 1:
            return None
        ((other, spoke, branch, direction),) = others
        if (
            branch.domain[2] != "bridge"
            or road.kind != branch.kind
            or not opposing_spokes(endpoint, neighbour, spoke)
            or not road.modes_in(towards) <= branch.modes_in(-direction)
            or not road.modes_in(-towards) <= branch.modes_in(direction)
            or not features[other].get("id")
        ):
            return None
        identifiers.append(features[other]["id"])
    return tuple(identifiers)


def select_bridge_continuations(data, tile):
    layer = data.get("transportation")
    if layer is None:
        return data, ()
    features, extent = layer["features"], layer["extent"]
    candidates, roads = {}, {}
    for i, feature in enumerate(features):
        tags = feature["properties"]
        if (
            not tags.get("layer")
            or tags.get("class") not in GRADE_LIMITS
            or not (lines := _lines(feature))
        ):
            continue
        if (road := _road(feature)) is None:
            continue
        roads[i] = road, lines
        if (
            len(lines) == 1
            and feature.get("id")
            and not tags.get("brunnel")
            and "motor" in road.public_modes
        ):
            vertices = tuple(dict.fromkeys(map(tuple, lines[0])))
            if (
                len(vertices) == len(lines[0])
                and len(vertices) >= 2
                and all(0 < x < extent and 0 < y < extent for x, y in vertices)
            ):
                candidates[i] = vertices
    if not candidates:
        return data, ()

    targets = {
        (roads[i][0].domain[1], p) for i, line in candidates.items() for p in line
    }
    incidence = defaultdict(list)
    for i, (road, lines) in roads.items():
        level = road.domain[1]
        for line in lines:
            for a, b in pairwise(map(tuple, line)):
                if a == b:
                    continue
                for p, q, direction in ((a, b, 1), (b, a, -1)):
                    if (level, p) in targets:
                        incidence[level, p].append((i, q, road, direction))

    decided = {}
    for i, vertices in candidates.items():
        between = _continued_bridge(i, vertices, roads[i][0], incidence, features)
        if between is not None:
            decided[i] = BridgeContinuation(tile, features[i]["id"], between)
    if not decided:
        return data, ()
    planned = [
        row | {"properties": row["properties"] | {"brunnel": "bridge"}}
        if i in decided
        else row
        for i, row in enumerate(features)
    ]
    return data | {"transportation": layer | {"features": planned}}, tuple(
        sorted(
            decided.values(),
            key=lambda decision: (decision.source_id, decision.between),
        )
    )
