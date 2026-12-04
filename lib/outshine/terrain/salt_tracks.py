"""Shallow vehicle wear on mapped salt crust."""

from dataclasses import dataclass, field

import numpy as np
import shapely

from outshine.vegetation.plant_sites import patch_density

from .ground_surface import at_grade_width, route_area
from .native_tracks import native_tracks

TRACK_MARGIN_M = 0.68
TRACK_BREAKS_M = (0.15, 0.30, 0.48, TRACK_MARGIN_M)
REGIONAL_TREAD_FRACTION = 0.18


def ramp(value):
    t = np.clip(value, 0, 1)
    return t * t * (3 - 2 * t)


@dataclass(frozen=True, slots=True)
class SaltWear:
    traces: shapely.Geometry
    footprint: shapely.Geometry
    end_fade_m: float = 3.0
    _tips: shapely.Geometry = field(init=False)

    def __post_init__(self):
        shapely.prepare(self.footprint)
        lines = shapely.get_parts(self.traces)
        tips = shapely.union_all(shapely.boundary(lines))
        object.__setattr__(self, "_tips", tips)

    def breaks(self):
        edges = (
            self.traces,
            *(self.traces.buffer(width, quad_segs=3).boundary for width in TRACK_BREAKS_M),
        )
        return tuple(
            shapely.segmentize(edge.intersection(self.footprint), 1.2)
            for edge in edges
        )

    def fields(self, source, xy, seed):
        """Return metre-scale rut elevation and the fraction of disturbed crust."""
        depth = np.zeros(len(xy), dtype="f4")
        abrasion = np.zeros(len(xy), dtype="f4")
        inside = shapely.intersects_xy(self.footprint, *xy.T)
        if not inside.any():
            return depth, abrasion
        near = xy[inside]
        points = shapely.points(near)
        distance = shapely.distance(points, self.traces)
        width = 0.23 + 0.26 * patch_density(source, near, seed ^ 0xA713, scale=0.57)
        pressure = patch_density(source, near, seed ^ 0xD571, scale=0.30)
        older_marks = patch_density(source, near, seed ^ 0x411F, scale=0.12)
        edge = ramp(shapely.distance(points, self.footprint.boundary) / 0.28)
        if not self._tips.is_empty:
            edge *= ramp(shapely.distance(points, self._tips) / self.end_fade_m)
        trough = ramp(1 - distance / width)
        frayed = ramp((width + 0.13 - distance) / (0.79 * width))
        abrasion[inside] = edge * (0.48 + 0.51 * pressure) * frayed * (0.62 + 0.38 * older_marks)
        depth[inside] = -edge * (0.010 + 0.018 * pressure) * trough
        return depth, abrasion


def salt_road_wear(features, road, salt_area):
    """Reuse paired wheel offsets on eligible at-grade tracks inside observed salt."""
    domain = road.intersection(salt_area)
    if domain.is_empty:
        return None
    eligible, reserved = [], []
    for geometry, tags in features:
        if tags.get("surface") in (None, "unpaved", "ground", "dirt", "earth"):
            eligible.append((geometry, tags))
        elif (width := at_grade_width(tags)) is not None and geometry.distance(domain) < width:
            reserved.append(route_area(geometry, width))
    domain = domain.difference(shapely.union_all(reserved))
    tracks = native_tracks(eligible, domain, allow_generic_roads=False)
    if tracks is None or tracks.tyres.is_empty:
        return None
    return SaltWear(tracks.tyres, tracks.footprint)


def observed_salt_wear(source, records, day, salt, domain, water):
    traces = []
    for record in records:
        if record["date"] == day:
            for points in record["traces"]:
                longitude, latitude = np.asarray(points, dtype=float).T
                traces.append(shapely.LineString(source.metric(longitude, latitude)))
    if not traces:
        return None
    traces = shapely.union_all(traces)
    footprint = traces.buffer(TRACK_MARGIN_M + 0.15, quad_segs=4).intersection(
        domain.intersection(salt.interior)
    )
    if footprint.is_empty:
        return None
    reserved = [body.footprint for body in water]
    for layer, geometry, tags in source.features:
        if layer in ("building", "water") and geometry.intersects(footprint):
            reserved.append(shapely.make_valid(geometry))
        elif layer == "transportation":
            width = at_grade_width(tags)
            if width is not None and geometry.distance(footprint) < width:
                reserved.append(route_area(geometry, width))
    footprint = footprint.difference(shapely.union_all(reserved).buffer(0.18))
    traces = traces.intersection(footprint)
    if traces.is_empty or not traces.length:
        return None
    return SaltWear(traces, footprint, end_fade_m=12.0)
