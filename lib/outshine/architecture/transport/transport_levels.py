"""Locate stacked transport observations for site review."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import shape

from outshine.geometry.polygons import polygons
from outshine.terrain.ground_surface import ROAD_WIDTH, at_grade_width, path_width

from .access_selection import tile_cell_metres
from .rail_parameters import BALLAST_WIDTH
from .tram_routes import TRAM_BED_WIDTH_M


@dataclass(frozen=True, slots=True)
class TransportLevelOverlap:
    footprint: shapely.Geometry
    sources_by_level: tuple[tuple[int, tuple[int, ...]], ...]


def _transport_corridors(features, metres_per_cell):
    axes, widths, levels, owners = [], [], [], []
    for i, feature in enumerate(features):
        tags, geometry = feature["properties"], feature["geometry"]
        if geometry["type"] not in ("LineString", "MultiLineString"):
            continue
        kind = tags.get("class")
        if kind in ROAD_WIDTH:
            width = at_grade_width(tags | {"brunnel": None, "layer": 0})
        elif kind == "path":
            width = path_width(tags)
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
    return axes, widths, levels, owners


def _buffers(axes, widths):
    return shapely.buffer(axes, np.asarray(widths) / 2, cap_style="flat", quad_segs=2)


def _bounds(axes, widths):
    return shapely.box(
        *(shapely.bounds(axes) + widths[:, None] * [-0.5, -0.5, 0.5, 0.5]).T
    )


def _level_overlaps(levels):
    occupied = shapely.Polygon()
    pairs = shapely.Polygon()
    triples = shapely.Polygon()
    for level in levels:
        triples = triples.union(pairs.intersection(level))
        pairs = pairs.union(occupied.intersection(level))
        occupied = occupied.union(level)
    return pairs, triples


def transport_level_overlaps(layer, tile, *, window=None):
    features, extent = layer["features"], layer["extent"]
    axes, widths, levels, owners = _transport_corridors(
        features, tile_cell_metres(tile, extent)
    )
    if len(set(levels)) < 3:
        return ()

    core = shapely.box(0, 0, extent, extent)
    if window is not None:
        core = core.intersection(shapely.box(*window))
    axes = np.asarray([shape(geometry) for geometry in axes], dtype=object)
    widths = np.asarray(widths)
    boxes = _bounds(axes, widths)
    groups = defaultdict(list)
    for i in np.flatnonzero(shapely.intersects(core, boxes)):
        groups[levels[i]].append(i)
    if len(groups) < 3:
        return ()

    dominant = max(groups, key=lambda level: (len(groups[level]), level))
    local = groups.pop(dominant)
    bands = {
        level: _buffers(axes[indices], widths[indices])
        for level, indices in groups.items()
    }
    pairs, triples = _level_overlaps(
        shapely.union_all(bands[level]) for level in sorted(bands)
    )
    pair_scope = pairs.intersection(core)
    if pair_scope.area > 0:
        tree = shapely.STRtree(boxes[local])
        candidates = np.unique(tree.query(list(polygons(pair_scope)), "intersects")[1])
        local = np.asarray(local)[candidates]
        groups[dominant] = local
        bands[dominant] = _buffers(axes[local], widths[local])
        triples = triples.union(
            pair_scope.intersection(shapely.union_all(bands[dominant]))
        )

    parts = sorted(polygons(triples.intersection(core)), key=lambda p: p.bounds)
    if not parts:
        return ()
    indices = sorted(bands)
    trees = {level: shapely.STRtree(bands[level]) for level in indices}
    conflicts = []
    for area in parts:
        sources = []
        for level in indices:
            tree = trees[level]
            ids = tree.query(area, "intersects")
            overlap = shapely.area(shapely.intersection(area, tree.geometries[ids])) > 0
            if overlap.any():
                source_ids = {
                    identifier
                    for i in ids[overlap]
                    if (identifier := features[owners[groups[level][i]]].get("id"))
                    is not None
                }
                sources.append((level, tuple(sorted(source_ids))))
        conflicts.append(TransportLevelOverlap(shapely.normalize(area), tuple(sources)))
    return tuple(conflicts)
