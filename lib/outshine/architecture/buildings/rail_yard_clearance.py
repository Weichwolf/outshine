"""Fit unclassified building footprints around through tracks."""

import shapely

from ..transport.rail_parameters import RAIL_CONTACT_TOLERANCE_M, TRACK_HALF_WIDTH
from ..transport.rail_route_contacts import BRANCH_SERVICES
from ..transport.route_class import route_storey
from ..transport.route_graph import NON_PUBLIC
from .building_footprints import untyped_ground_lot


def fit_yard_corners(features, footprints, rail_lines, aliases):
    if rail_lines is None:
        return footprints
    yards, platforms = [], []
    for name, geometry, tags in features:
        if name != "transportation":
            continue
        if tags.get("subclass") == "platform":
            platforms.append(geometry)
        elif tags.get("class") == "rail" and tags.get("service") in BRANCH_SERVICES:
            yards.append(geometry)
    if not yards:
        return footprints
    tracks = shapely.STRtree(rail_lines)
    services = shapely.STRtree(yards)
    stations = shapely.STRtree(platforms)
    shared = {alias.covering for alias in aliases}

    def fit(outline, tags):
        if (
            not untyped_ground_lot(outline, tags)
            or outline in shared
            or stations.query(outline, "intersects").size
        ):
            return outline
        hits = tracks.query(outline, "intersects")
        if hits.size != 1:
            return outline
        axis = tracks.geometries[hits[0]]
        span = axis.intersection(outline)
        if (
            span.geom_type != "LineString"
            or span.is_empty
            or axis.boundary.intersects(outline)
            or not axis.crosses(outline)
        ):
            return outline
        nearby = services.query(span, "intersects")
        if not any(
            services.geometries[i].buffer(RAIL_CONTACT_TOLERANCE_M).covers(span)
            for i in nearby
        ):
            return outline
        remainder = outline.difference(
            axis.buffer(TRACK_HALF_WIDTH, join_style="mitre")
        )
        if remainder.geom_type != "MultiPolygon" or len(remainder.geoms) != 2:
            return outline
        main = max(remainder.geoms, key=shapely.area)
        if main.area < 0.9 * outline.area:
            return outline
        return shapely.orient_polygons(main)

    return tuple((fit(outline, tags), tags) for outline, tags in footprints)


def rail_walk_conflicts(transport, footprints, rail_lines, aliases):
    """Measure buildable area left at public crossings of through tracks."""
    if rail_lines is None or not len(rail_lines) or not footprints:
        return {}
    spans, lots = [], []
    tracks = shapely.STRtree(rail_lines)
    shared = {alias.covering for alias in aliases}
    for outline, tags in footprints:
        if (
            outline.area > (2 * TRACK_HALF_WIDTH) ** 2
            or outline in shared
            or not untyped_ground_lot(outline, tags)
        ):
            continue
        for i in tracks.query(outline, "crosses"):
            axis = tracks.geometries[i]
            if axis.boundary.intersects(outline):
                continue
            span = axis.intersection(outline)
            if span.geom_type != "LineString":
                continue
            spans.append(span)
            lots.append((outline, axis))
    if not spans:
        return {}
    index = shapely.STRtree(spans)
    conflicts = {}
    for geometry, tags in transport:
        if (
            tags.get("class") != "path"
            or tags.get("subclass") not in {"footway", "pedestrian", "path", "crossing"}
            or tags.get("brunnel")
            or str(tags.get("layer", 0)) != "0"
            or route_storey(tags) != ("", False)
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
        ):
            continue
        for line in shapely.get_parts(geometry):
            if line.geom_type == "LineString":
                for i in index.query(line, "crosses"):
                    outline, axis = lots[i]
                    area = outline.difference(axis.buffer(TRACK_HALF_WIDTH)).area
                    conflicts[outline] = min(area, conflicts.get(outline, area))
    return conflicts
