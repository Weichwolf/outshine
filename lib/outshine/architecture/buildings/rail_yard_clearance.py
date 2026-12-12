"""Reserve through yard tracks at the corners of unclassified sheds."""

import shapely

from ..transport.rail_parameters import RAIL_CONTACT_TOLERANCE_M, TRACK_HALF_WIDTH
from ..transport.rail_route_contacts import BRANCH_SERVICES
from .building_footprints import UNTYPED_BUILDING_FIELDS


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
            tags.keys() - UNTYPED_BUILDING_FIELDS
            or tags.get("building") not in (None, "yes")
            or tags.get("render_min_height", 0)
            or outline.interiors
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
