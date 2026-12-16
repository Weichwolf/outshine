"""Recognize rail covers with boarding areas and joined surface leads."""

import numpy as np
import shapely

from outshine.architecture.transport.rail_approaches import rail_neighbors
from outshine.architecture.transport.rail_parameters import PLATFORM_REACH_M

from .rail_station import (
    MINIMUM_COVERED_FRACTION,
    MINIMUM_TRACK_ALIGNMENT,
    surface_platform_index,
)

MAXIMUM_MOUTH_OFFSET_M = 8.0
MINIMUM_COVER_LENGTH_M = 12.0
MAXIMUM_COVER_LENGTH_M = 120.0


def _covered_rail_spans(features, extent, routes):
    ends = {point for route in routes for point in (route.coords[0], route.coords[-1])}
    spans = {}
    unlayered = set()
    for name, geom, tags in features:
        if (
            name != "transportation"
            or tags.get("class") != "rail"
            or tags.get("brunnel") != "tunnel"
            or tags.get("layer") not in (None, -1)
        ):
            continue
        for part in shapely.get_parts(geom):
            if part.geom_type != "LineString" or part.length < MINIMUM_COVER_LENGTH_M:
                continue
            if tags.get("layer") is None:
                if not tags.get("service") and (
                    part.coords[0] in ends or part.coords[-1] in ends
                ):
                    axis = shapely.normalize(part)
                    unlayered.add(axis)
                    spans[axis] = True
            elif (
                part.length <= MAXIMUM_COVER_LENGTH_M
                and part.coords[0] in ends
                and part.coords[-1] in ends
                and extent.covers(part)
            ):
                spans[shapely.normalize(part)] = not tags.get("service")
    return spans, unlayered, ends


def _platform_run(span, outline, reach, extent, ends):
    inside = span.intersection(outline)
    return (
        inside.geom_type == "LineString"
        and inside.length >= MINIMUM_COVER_LENGTH_M
        and inside.intersects(extent)
        and span.crosses(outline)
        and all(
            outline.covers(end)
            or not extent.covers(end)
            or end.dwithin(outline, MAXIMUM_MOUTH_OFFSET_M)
            for end in shapely.get_parts(span.boundary)
            if end.coords[0] not in ends
        )
        and inside.intersection(reach).length
        >= MINIMUM_COVERED_FRACTION * inside.length
    )


def _is_cover(span, outline):
    if outline.intersection(span).length < MINIMUM_COVERED_FRACTION * span.length:
        return False
    ends = shapely.points(np.asarray(span.coords)[[0, -1]])
    return shapely.dwithin(ends, outline.boundary, MAXIMUM_MOUTH_OFFSET_M).all()


def covered_station_rails(features, forms, extent, routes):
    platforms = surface_platform_index(features)
    if not forms or not len(platforms.geometries):
        return routes, {}
    if routes is None:
        _, raw = rail_neighbors(features)
        routes = tuple(
            shapely.get_parts(
                shapely.line_merge(shapely.MultiLineString(list(raw.geometries)))
            )
        )
    spans, unlayered, ends = _covered_rail_spans(features, extent, routes)
    if not spans:
        return routes, {}
    index = shapely.STRtree(list(spans))
    covers = {}
    for form in sorted(forms, key=lambda item: -item.polygon.area):
        outline = form.polygon
        if form.minimum_height or form.passages or not extent.intersects(outline):
            continue
        boarding = platforms.geometries[platforms.query(outline, "intersects")]
        if not len(boarding):
            continue
        reach = shapely.union_all(shapely.make_valid(boarding)).buffer(PLATFORM_REACH_M)
        selected = tuple(
            span
            for span in index.geometries[index.query(outline, "intersects")]
            if (
                _platform_run(span, outline, reach, extent, ends)
                if span in unlayered
                else extent.covers(outline) and _is_cover(span, outline)
            )
        )
        primary = [
            span
            for span in selected
            if spans[span] and shapely.dwithin(boarding, span, PLATFORM_REACH_M).any()
        ]
        if len(primary) >= 2:
            bearings = np.array(
                [np.subtract(span.coords[-1], span.coords[0]) for span in primary]
            )
            bearings /= np.linalg.norm(bearings, axis=1, keepdims=True)
            if np.min(np.abs(bearings @ bearings[0])) < MINIMUM_TRACK_ALIGNMENT:
                continue
            covers[outline] = selected
    return routes, covers


def join_covered_rail_axes(routes, covered):
    return tuple(
        shapely.get_parts(
            shapely.line_merge(
                shapely.MultiLineString([*routes, *dict.fromkeys(covered)])
            )
        )
    )
