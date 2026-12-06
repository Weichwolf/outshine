"""Fit wet ribbons to mapped open stream axes and the local elevation field."""

from collections import defaultdict
from dataclasses import dataclass
from math import isfinite

import numpy as np
import shapely

from outshine.architecture.transport.bridge_passages import route_sections
from outshine.architecture.transport.rail_parameters import BALLAST_WIDTH
from outshine.geometry.polygons import polygons
from outshine.terrain.ground_surface import at_grade_width, route_area
from outshine.water.connected_water import is_water_control, open_axes
from outshine.water.river_control import RiverProfile
from outshine.water.shore_grade import NATURAL_BANK_GRADE, SHORE_REACH_M

DEFAULT_STREAM_WIDTH_M = 1.4
STREAM_SURFACE_RECESS_M = 0.12
MAX_STREAM_CUT_M = NATURAL_BANK_GRADE * SHORE_REACH_M


@dataclass(frozen=True)
class StreamProfile(RiverProfile):
    sections: np.ndarray


def _width(tags):
    try:
        width = float(str(tags.get("width", "")).removesuffix("m").strip())
    except ValueError:
        return DEFAULT_STREAM_WIDTH_M
    return width if isfinite(width) and width > 0 else DEFAULT_STREAM_WIDTH_M


def _reservations(features, extent):
    dry, covered = [], []
    for layer, geometry, tags in features:
        if not extent.intersects(geometry):
            continue
        if layer == "building":
            dry.append(shapely.make_valid(geometry))
        elif layer == "transportation":
            width = at_grade_width(tags)
            if (
                width is None
                and tags.get("class") in {"rail", "transit"}
                and tags.get("layer", 0) == 0
                and not tags.get("brunnel")
            ):
                width = BALLAST_WIDTH
            if width is not None:
                dry.append(route_area(geometry, width))
        elif (
            layer == "waterway" and tags.get("brunnel") == "tunnel"
        ) or is_water_control(tags):
            covered.append(geometry)
    return shapely.union_all(dry, grid_size=1e-6), shapely.STRtree(covered)


def _profile(axis, width, source, height):
    fitted = route_sections(axis, width, spread_miters=True)
    if fitted is None:
        return
    stations, banks, cells, _ = fitted
    samples = np.concatenate((banks, banks.mean(axis=1, keepdims=True)), axis=1)
    ground = height(samples.reshape(-1, 2)).reshape(len(samples), 3)
    floor = ground.min(axis=1) - STREAM_SURFACE_RECESS_M
    finite = np.isfinite(floor)
    runs = np.flatnonzero(np.diff(np.r_[False, finite, False])).reshape(-1, 2)
    for start, stop in runs:
        stage = np.minimum.accumulate(floor[start:stop])
        cut = ground[start:stop].max(axis=1) - stage
        good = cut <= MAX_STREAM_CUT_M
        spans = np.flatnonzero(np.diff(np.r_[False, good, False])).reshape(-1, 2)
        for a, b in spans:
            if b - a < 2:
                continue
            level = float(stage[a])
            yield (
                level,
                StreamProfile(
                    np.array([source.lon, source.lat]),
                    np.asarray(source.metres),
                    axis,
                    stations[start + a : start + b],
                    stage[a:b] - level,
                    cells[start + a : start + b - 1],
                ),
            )


def fit_open_streams(source, waterways, bodies, domain, height):
    if source is None:
        return
    extent = domain.buffer(SHORE_REACH_M)
    streams = defaultdict(list)
    for axis, tags in waterways:
        if tags.get("class") == "stream" and axis.intersects(extent):
            streams[(str(tags.get("id", "")), _width(tags))].append((axis, tags))
    if not streams:
        return
    reservations, covered = _reservations(getattr(source, "features", ()), extent)
    occupied = shapely.union_all(
        [
            reservations,
            *(body.footprint for body in bodies if body.footprint.intersects(extent)),
        ],
        grid_size=1e-6,
    )
    for (source_id, width), observations in sorted(streams.items()):
        for axis in open_axes(observations).geometries:
            if (
                axis.is_ring
                or not axis.is_simple
                or len(covered.query(axis, predicate="dwithin", distance=width))
            ):
                continue
            for reach in shapely.get_parts(axis.intersection(extent)):
                if reach.geom_type != "LineString" or reach.length < width:
                    continue
                if axis.project(shapely.get_point(reach, 0)) > axis.project(
                    shapely.get_point(reach, -1)
                ):
                    reach = shapely.reverse(reach)
                for level, profile in _profile(reach, width, source, height):
                    strip = shapely.union_all(profile.sections, grid_size=1e-6)
                    available = strip.difference(occupied, grid_size=1e-6)
                    for footprint in polygons(available):
                        yield footprint, level, profile, source_id
                    occupied = occupied.union(available, grid_size=1e-6)
