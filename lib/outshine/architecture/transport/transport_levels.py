"""Simplify local transport conflicts before fitting vertical profiles."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import chain

import numpy as np
import shapely
from shapely.geometry import shape

from outshine.terrain.ground_surface import ROAD_WIDTH, at_grade_width

from .access_selection import (
    AccessOmission,
    auxiliary_parking_aisle,
    building_access,
    line_vertices,
    tile_cell_metres,
)
from .rail_parameters import BALLAST_WIDTH
from .tram_routes import TRAM_BED_WIDTH_M


@dataclass(frozen=True, slots=True)
class LevelReduction:
    omitted: tuple[AccessOmission, ...]
    source_overlap: shapely.Geometry
    conflict_area_m2: float


def _parking_components(features, extent):
    candidates = {
        i: set(line_vertices(feature))
        for i, feature in enumerate(features)
        if auxiliary_parking_aisle(feature)
        and feature["properties"].get("brunnel") in {"bridge", "tunnel"}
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
        if len(ports) <= 1 and all(
            at_grade_width(features[i]["properties"]) is not None
            for i in chain.from_iterable(contacts[p] for p in ports)
        ):
            yield tuple(sorted(group))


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
        axes.append(shape(geometry))
        widths.append(width / metres_per_cell)
        levels.append(level)
        owners.append(i)
    bounds = shapely.bounds(axes) + np.asarray(widths)[:, None] * [-0.5, -0.5, 0.5, 0.5]
    boxes = shapely.box(*bounds.T)
    locations = dict(zip(owners, boxes, strict=True))
    focus = [locations[i] for i in chain.from_iterable(groups) if i in locations]
    if not focus:
        return (), (), ()
    selected = np.unique(shapely.STRtree(boxes).query(focus)[1])
    bands = shapely.buffer(
        np.asarray(axes, dtype=object)[selected],
        np.asarray(widths)[selected] / 2,
        cap_style="flat",
        quad_segs=2,
    )
    return bands, [levels[i] for i in selected], [owners[i] for i in selected]


def _three_level_overlap(intervals):
    occupied = shapely.Polygon()
    pairs = shapely.Polygon()
    triples = shapely.Polygon()
    for shapes in intervals.values():
        level = shapely.union_all(shapes)
        triples = triples.union(pairs.intersection(level))
        pairs = pairs.union(occupied.intersection(level))
        occupied = occupied.union(level)
    return triples


def select_parking_levels(data, tile):
    layer = data.get("transportation")
    if layer is None:
        return data, ()
    features, extent = layer["features"], layer["extent"]
    groups = tuple(_parking_components(features, extent))
    if not groups:
        return data, ()
    protected = set(
        building_access(data, tile, extent, chain.from_iterable(groups), features)
    )
    groups = sorted(
        (group for group in groups if not protected.intersection(group)),
        key=lambda group: sorted(
            (features[i]["id"], tuple(line_vertices(features[i]))) for i in group
        ),
    )
    if not groups:
        return data, ()
    cell_m = tile_cell_metres(tile, extent)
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
        overlap = _three_level_overlap(before)
        if overlap.area <= 1 or _three_level_overlap(after).area > 1:
            continue
        dropped.update(group)
        decisions.append(
            LevelReduction(
                tuple(
                    AccessOmission(
                        tile,
                        features[i]["id"],
                        tuple(line_vertices(features[i])),
                        "optional parking structure at a three-level conflict",
                    )
                    for i in group
                ),
                overlap,
                overlap.area * cell_m**2,
            )
        )
    if not dropped:
        return data, ()
    return (
        data
        | {
            "transportation": layer
            | {
                "features": [
                    feature for i, feature in enumerate(features) if i not in dropped
                ]
            }
        },
        tuple(decisions),
    )
