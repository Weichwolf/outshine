"""Simplify local transport conflicts before fitting vertical profiles."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import chain

import numpy as np
import shapely
from shapely.geometry import shape

from outshine.terrain.ground_surface import ROAD_WIDTH, at_grade_width, path_width

from .access_selection import (
    AccessOmission,
    auxiliary_parking_aisle,
    building_access,
    line_vertices,
    tile_cell_metres,
)
from .rail_parameters import BALLAST_WIDTH
from .route_graph import _attributes
from .tram_routes import TRAM_BED_WIDTH_M

SIDING_TAGS = frozenset({"brunnel", "class", "id", "layer", "service", "subclass"})


@dataclass(frozen=True, slots=True)
class LevelReduction:
    omitted: tuple[AccessOmission, ...]
    source_overlap: shapely.Geometry
    conflict_area_m2: float


def _siding(feature):
    tags = feature["properties"]
    return (
        feature.get("id")
        and tags.get("class") in {"rail", "transit"}
        and tags.get("service") == "siding"
        and tags.get("brunnel") in {"bridge", "tunnel"}
        and tags.keys() <= SIDING_TAGS
    )


def _siding_fragments(features):
    rows, ranges = [], []
    for feature in features:
        start = len(rows)
        geometry = feature["geometry"]
        if _siding(feature) and geometry["type"] == "MultiLineString":
            rows.extend(
                feature | {"geometry": {"type": "LineString", "coordinates": line}}
                for line in geometry["coordinates"]
            )
        else:
            rows.append(feature)
        ranges.append(range(start, len(rows)))
    return rows, ranges


def _selected_features(features, fragments, ranges, dropped):
    for feature, parts in zip(features, ranges, strict=True):
        kept = [i for i in parts if i not in dropped]
        if not kept:
            continue
        if len(kept) == len(parts):
            yield feature
        else:
            yield feature | {
                "geometry": {
                    "type": "MultiLineString",
                    "coordinates": [
                        fragments[i]["geometry"]["coordinates"] for i in kept
                    ],
                }
            }


def _optional_components(features, extent, *, siding):
    def candidate(feature):
        if siding:
            return _siding(feature) and feature["geometry"]["type"] == "LineString"
        return auxiliary_parking_aisle(feature) and feature["properties"].get(
            "brunnel"
        ) in {"bridge", "tunnel"}

    def valid_contact(feature):
        if siding:
            return feature["properties"].get("class") in {"rail", "transit"}
        return at_grade_width(feature["properties"]) is not None

    candidates = {
        i: set(line_vertices(feature))
        for i, feature in enumerate(features)
        if candidate(feature)
        and all(0 < x < extent and 0 < y < extent for x, y in line_vertices(feature))
    }
    if not candidates:
        return
    incidence = defaultdict(set)
    for i, vertices in candidates.items():
        for point in vertices:
            incidence[point].add(i)
    contacts = defaultdict(set)
    for i, feature in enumerate(features):
        if i in candidates:
            continue
        for point in line_vertices(feature):
            if point in incidence:
                contacts[point].add(i)
    remaining = set(candidates)
    for seed in candidates:
        if seed not in remaining:
            continue
        pending, group, visited = [seed], [], set()
        remaining.remove(seed)
        while pending:
            i = pending.pop()
            group.append(i)
            fresh = candidates[i] - visited
            visited.update(fresh)
            for point in fresh:
                peers = incidence[point] & remaining
                remaining.difference_update(peers)
                pending.extend(peers)
        ports = visited.intersection(contacts)
        if len(ports) > 1:
            continue
        neighbours = tuple(features[i] for point in ports for i in contacts[point])
        if not all(map(valid_contact, neighbours)):
            continue
        if (
            siding
            and len({_attributes(row["properties"]).domain for row in neighbours}) > 1
        ):
            continue
        yield tuple(sorted(group))


def _platform_tracks(features, groups, metres_per_cell):
    if not groups:
        return set()
    areas = []
    for feature in features:
        tags = feature["properties"]
        if "platform" not in (tags.get("class"), tags.get("subclass")):
            continue
        area = shape(feature["geometry"])
        if area.geom_type.endswith("LineString"):
            area = area.buffer(
                path_width(tags) / (2 * metres_per_cell), cap_style="flat"
            )
        areas.append(area)
    platforms = shapely.STRtree(areas)
    if platforms:
        distance = BALLAST_WIDTH / (2 * metres_per_cell)
        return {
            i
            for i in chain.from_iterable(groups)
            if platforms.query(
                shape(features[i]["geometry"]), "dwithin", distance=distance
            ).size
        }
    return set()


def _road_and_rail_bands(features, metres_per_cell, groups):
    axes, widths, levels, owners = [], [], [], []
    for i, feature in enumerate(features):
        tags, geometry = feature["properties"], feature["geometry"]
        if geometry["type"] not in ("LineString", "MultiLineString"):
            continue
        kind = tags.get("class")
        if kind in ROAD_WIDTH:
            width = at_grade_width(tags | {"brunnel": None, "layer": 0})
        elif kind in {"rail", "transit"}:
            width = (
                2 * TRAM_BED_WIDTH_M
                if tags.get("subclass") == "tram"
                else BALLAST_WIDTH
            )
        else:
            continue
        if width is None or tags.get("indoor") or tags.get("level"):
            continue
        default = {"bridge": 1, "tunnel": -1}.get(tags.get("brunnel"), 0)
        level = tags.get("layer", default)
        if type(level) is not int:
            continue
        axes.append(geometry)
        widths.append(width / metres_per_cell)
        levels.append(level)
        owners.append(i)
    if len(set(levels)) < 3:
        return (), (), ()
    axes = np.asarray([shape(geometry) for geometry in axes], dtype=object)
    bounds = shapely.bounds(axes) + np.asarray(widths)[:, None] * [-0.5, -0.5, 0.5, 0.5]
    boxes = shapely.box(*bounds.T)
    locations = dict(zip(owners, boxes, strict=True))
    focus = [locations[i] for i in chain.from_iterable(groups) if i in locations]
    if not focus:
        return (), (), ()
    selected = np.unique(shapely.STRtree(boxes).query(focus)[1])
    bands = shapely.buffer(
        axes[selected],
        np.asarray(widths)[selected] / 2,
        cap_style="flat",
        quad_segs=2,
    )
    return bands, [levels[i] for i in selected], [owners[i] for i in selected]


def _three_level_overlap(intervals):
    occupied = shapely.Polygon()
    pairs = shapely.Polygon()
    triples = shapely.Polygon()
    for order in sorted(intervals):
        level = shapely.union_all(intervals[order])
        triples = triples.union(pairs.intersection(level))
        pairs = pairs.union(occupied.intersection(level))
        occupied = occupied.union(level)
    return triples


def select_transport_levels(data, tile):
    layer = data.get("transportation")
    if layer is None:
        return data, ()
    observed, extent = layer["features"], layer["extent"]
    features, fragments = _siding_fragments(observed)
    parking = tuple(_optional_components(features, extent, siding=False))
    sidings = tuple(_optional_components(features, extent, siding=True))
    if not parking and not sidings:
        return data, ()
    cell_m = tile_cell_metres(tile, extent)
    protected = _platform_tracks(features, sidings, cell_m)
    if parking:
        protected.update(
            building_access(data, tile, extent, chain.from_iterable(parking), features)
        )
    groups = sorted(
        (
            group
            for group in chain(parking, sidings)
            if not protected.intersection(group)
        ),
        key=lambda group: sorted(
            (features[i]["id"], tuple(line_vertices(features[i]))) for i in group
        ),
    )
    if not groups:
        return data, ()
    areas, levels, owners = _road_and_rail_bands(features, cell_m, groups)
    by_feature = dict(zip(owners, areas, strict=True))
    index = shapely.STRtree(areas)
    core = shapely.box(0, 0, extent, extent)
    dropped, decisions = set(), []
    for group in groups:
        if any(i not in by_feature for i in group):
            continue
        scope = shapely.union_all([by_feature[i] for i in group])
        if not core.covers(scope):
            continue
        before, after = defaultdict(list), defaultdict(list)
        for i in sorted(index.query(scope, "intersects")):
            owner = owners[i]
            if owner in dropped:
                continue
            piece = scope.intersection(areas[i])
            if piece.area == 0:
                continue
            before[levels[i]].append(piece)
            if owner not in group:
                after[levels[i]].append(piece)
        if len(before) < 3:
            continue
        is_siding = _siding(features[group[0]])
        overlap = _three_level_overlap(before)
        remaining = _three_level_overlap(after)
        if not is_siding and remaining.area > 1:
            continue
        reduction = overlap.difference(remaining)
        if reduction.area <= 1:
            continue
        dropped.update(group)
        decisions.append(
            LevelReduction(
                tuple(
                    AccessOmission(
                        tile,
                        features[i]["id"],
                        tuple(line_vertices(features[i])),
                        (
                            "optional siding at a three-level conflict"
                            if is_siding
                            else "optional parking structure at a three-level conflict"
                        ),
                    )
                    for i in group
                ),
                reduction,
                reduction.area * cell_m**2,
            )
        )
    if not dropped:
        return data, ()
    return (
        data
        | {
            "transportation": layer
            | {
                "features": list(
                    _selected_features(observed, features, fragments, dropped)
                )
            }
        },
        tuple(decisions),
    )
