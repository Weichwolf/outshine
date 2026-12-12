"""Fit narrow station structures spanning evidenced surface tracks."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.rail_approaches import rail_neighbors
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.viaducts import LOWER_CLEARANCE

from .rail_station import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    CONTACT_TOLERANCE,
    MAXIMUM_COVER_RISE_M,
    MINIMUM_LINTEL,
    PLATFORM_REACH_M,
    TRACK_HALF_WIDTH,
    StationHall,
)

MAX_COVER_DEPTH_M = 3 * TRACK_HALF_WIDTH
MAX_UNSUPPORTED_WIDTH_M = 4 * TRACK_HALF_WIDTH
STATION_CONTEXT_M = 20.0


def _crossings(outline, tracks, platforms):
    for axis in tracks.geometries[tracks.query(outline, "crosses")]:
        span = axis.intersection(outline)
        if span.geom_type != "LineString" or not 1 < span.length <= MAX_COVER_DEPTH_M:
            continue
        ends = shapely.points(np.asarray(span.coords)[[0, -1]])
        if not shapely.dwithin(ends, outline.boundary, CONTACT_TOLERANCE).all():
            continue
        station = axis.project(span.centroid)
        lead = substring(
            axis, max(0, station - STATION_CONTEXT_M), station + STATION_CONTEXT_M
        )
        if len(platforms.query(lead, "dwithin", PLATFORM_REACH_M)):
            yield span


def _cover(form, tracks, platforms, maximum_ground):
    outline = form.polygon
    spans = tuple(_crossings(outline, tracks, platforms))
    if len(spans) < 2:
        return None
    directions = np.asarray([np.subtract(l.coords[-1], l.coords[0]) for l in spans])
    directions /= np.linalg.norm(directions, axis=1)[:, None]
    if np.min(abs(directions @ directions[0])) < 0.95:
        return None
    lateral = directions[0, ::-1] * [-1, 1]
    centres = shapely.get_coordinates(shapely.centroid(spans)) @ lateral
    if np.min(np.diff(np.sort(centres))) < BALLAST_WIDTH:
        return None
    if np.ptp(centres) + 2 * TRACK_HALF_WIDTH > MAX_UNSUPPORTED_WIDTH_M:
        return None
    nearby = tracks.geometries[tracks.query(outline, "dwithin", TRACK_HALF_WIDTH)]
    openings = outline.intersection(
        shapely.union_all(
            shapely.buffer(
                nearby, TRACK_HALF_WIDTH, cap_style="flat", join_style="mitre"
            ),
            grid_size=1e-6,
        ),
        grid_size=1e-6,
    )
    seats = outline.difference(openings, grid_size=1e-6).buffer(-MINIMUM_LINTEL)
    if seats.is_empty:
        return None
    sides = shapely.get_coordinates(seats) @ lateral
    if sides.min() >= centres.min() or sides.max() <= centres.max():
        return None
    ceiling = (
        maximum_ground(openings)
        + BALLAST_DEPTH
        + RAIL_TOP_ABOVE_BED
        + LOWER_CLEARANCE["rail"]
        + 0.15
    )
    if ceiling + MINIMUM_LINTEL > form.top + MAXIMUM_COVER_RISE_M:
        return None
    return StationHall(openings, openings, form.bottom, ceiling, roof=openings)


def plan_cross_track_covers(features, forms, extent, routes, maximum_ground):
    platforms = shapely.STRtree(
        [
            geom
            for name, geom, tags in features
            if name == "transportation"
            and tags.get("subclass") == "platform"
            and not tags.get("brunnel")
            and geom.geom_type.endswith("Polygon")
        ]
    )
    if not forms or not len(platforms.geometries):
        return {}
    if routes is None:
        _, raw = rail_neighbors(features)
        routes = shapely.get_parts(
            shapely.line_merge(shapely.MultiLineString(list(raw.geometries)))
        )
    tracks = shapely.STRtree(routes)
    return {
        form.polygon: cover
        for form in forms
        if not (form.minimum_height or form.passages)
        and extent.covers(form.polygon)
        and (cover := _cover(form, tracks, platforms, maximum_ground)) is not None
    }


@dataclass(frozen=True, slots=True)
class RailOverhang:
    footprint: shapely.Polygon
    bottom: float

    supports = ()

    @property
    def lower_routes(self):
        return self.footprint

    def soffit(self, xy):
        return np.full(len(xy), self.bottom)


def raised_track_covers(forms, courses, features):
    """Use the constructed underside for raised volumes over surface tracks."""
    clearance = LOWER_CLEARANCE["rail"] + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED
    candidates = [
        f
        for f in forms
        if f.minimum_height >= clearance and not f.passages and f.station is None
    ]
    if not candidates:
        return {}
    if courses:
        tracks = shapely.STRtree([axis for _, axis in courses])
    else:
        _, tracks = rail_neighbors(features)
    return {
        id(f.polygon): RailOverhang(f.polygon, f.bottom)
        for f in candidates
        if len(tracks.query(f.polygon, "intersects"))
    }
