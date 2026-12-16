"""Infer wet cross sections where mapped open channels have no water area."""

from collections import defaultdict
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import pairwise
from math import isfinite

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.bridge_passages import (
    PROFILE_SPACING_M,
    route_sections,
)
from outshine.geometry.geodesy import local_geography
from outshine.geometry.polygons import polygonal_area, polygons

from .axis_junctions import match_open_junctions
from .connected_water import (
    CONTACT_GRID_M,
    is_intermittent,
    is_open_waterway,
    open_axes,
)
from .river_control import RiverProfile

CHANNEL_WIDTH_M = {
    "river": 12.0,
    "canal": 6.0,
    "tidal_channel": 6.0,
    "stream": 1.4,
    "drain": 1.2,
    "ditch": 0.8,
}
WATER_RECESS_M = 0.12


@dataclass(frozen=True)
class ChannelProfile(RiverProfile):
    panels: np.ndarray | None
    junction_group: int | None = None

    @cached_property
    def panel_index(self):
        return shapely.STRtree(self.panels) if self.panels is not None else None

    def sections(self, footprint):
        if self.panel_index is None:
            return None
        return self.panels[self.panel_index.query(footprint, predicate="intersects")]


@dataclass(frozen=True, slots=True)
class AxisChannel:
    footprint: shapely.Geometry
    level: float
    profile: ChannelProfile
    kind: str
    source_id: str
    intermittent: bool
    pending_culvert: bool
    pinned_ends: tuple[bool, bool]


def _width(tags, kind):
    try:
        width = float(str(tags.get("width", "")).strip().removesuffix("m"))
    except ValueError:
        width = 0
    return width if isfinite(width) and width > 0 else CHANNEL_WIDTH_M[kind]


def _reaches(axis, barriers):
    hits = barriers.geometries[barriers.query(axis, predicate="intersects")]
    if not len(hits):
        yield axis
        return
    cut = shapely.intersection(axis, hits)
    stations = shapely.line_locate_point(
        axis, shapely.points(shapely.get_coordinates(cut))
    )
    limits = np.unique(np.r_[0.0, stations, axis.length])
    occupied = shapely.union_all([polygonal_area(hit) for hit in hits])
    for start, end in pairwise(limits):
        if end - start > CONTACT_GRID_M and not occupied.covers(
            axis.interpolate((start + end) / 2)
        ):
            yield substring(axis, start, end)


def _profile(source, reach, width, height, upstream, downstream):
    layout = route_sections(reach, width, spread_miters=True)
    if layout is None:
        footprint = reach.buffer(width / 2, cap_style="flat")
        stations = np.linspace(
            0, reach.length, int(np.ceil(reach.length / PROFILE_SPACING_M)) + 1
        )
        samples = shapely.get_coordinates(
            shapely.line_interpolate_point(reach, stations)
        )
        samples = samples[:, None, :]
        panels = None
    else:
        stations, banks, panels, footprint = layout
        samples = np.concatenate((banks, banks.mean(axis=1, keepdims=True)), axis=1)
    ground = np.asarray(height(samples.reshape(-1, 2))).reshape(samples.shape[:2])
    known = np.isfinite(ground).any(axis=1)
    if not known.any():
        return None
    floor = np.min(np.where(np.isfinite(ground), ground, np.inf), axis=1)
    floor = np.interp(stations, stations[known], floor[known]) - WATER_RECESS_M
    if upstream is not None:
        floor[0] = upstream
    stage = np.minimum.accumulate(floor)
    if downstream is not None:
        stage = np.maximum(stage, downstream)
        stage[-1] = downstream
    level = float(stage[0])
    profile = ChannelProfile(
        np.array([source.lon, source.lat]),
        np.asarray(source.metres),
        reach,
        stations,
        stage - level,
        panels,
    )
    return footprint, level, profile


def _mapped_channels(waterways, domain):
    grouped = defaultdict(list)
    for axis, tags in waterways:
        kind = tags.get("class", tags.get("waterway"))
        if not is_open_waterway(
            tags, classes=CHANNEL_WIDTH_M, include_intermittent=True
        ):
            continue
        key = is_intermittent(tags), kind, str(tags.get("id", "")), _width(tags, kind)
        grouped[key].append((axis, tags))
    for (intermittent, kind, source_id, width), records in sorted(grouped.items()):
        for axis in sorted(open_axes(records).geometries, key=lambda line: line.wkb):
            if axis.intersects(domain):
                yield kind, source_id, width, axis, intermittent


def _directed_parts(axis, centers):
    for exposed in shapely.get_parts(centers):
        if exposed.geom_type != "LineString":
            continue
        if axis.project(shapely.get_point(exposed, 0)) > axis.project(
            shapely.get_point(exposed, -1)
        ):
            exposed = shapely.reverse(exposed)
        yield exposed


def fit_axis_channels(
    source, waterways, bodies, barriers, culvert_approaches, domain, height
):
    controls = shapely.STRtree(barriers)
    existing = [body.footprint for body in bodies]
    wet = shapely.STRtree(existing)
    channels = []
    covered = shapely.union_all(culvert_approaches, grid_size=CONTACT_GRID_M)

    def contact(point):
        neighbors = wet.query(point, predicate="dwithin", distance=2 * CONTACT_GRID_M)
        if len(neighbors) != 1 or len(controls.query(point, predicate="intersects")):
            return None
        lonlat = local_geography(np.asarray(point.coords), (source.lon, source.lat), source.metres)
        return float(bodies[neighbors[0]].level_at(lonlat)[0])

    for kind, source_id, width, axis, intermittent in _mapped_channels(
        waterways, domain
    ):
        mapped = wet.geometries[wet.query(axis, predicate="intersects")]
        mapped_area = shapely.union_all(mapped, grid_size=CONTACT_GRID_M)
        groups = [(False, axis)]
        if not covered.is_empty:
            groups = [
                (False, axis.difference(covered, grid_size=CONTACT_GRID_M)),
                (True, axis.intersection(covered, grid_size=CONTACT_GRID_M)),
            ]
        for pending, geometry in groups:
            lines = [
                line
                for line in shapely.get_parts(geometry)
                if line.geom_type == "LineString"
            ]
            centers = shapely.difference(lines, mapped_area, grid_size=CONTACT_GRID_M)
            exposed = tuple(_directed_parts(axis, centers))
            if pending and len(exposed) > 1:
                joined = shapely.line_merge(
                    shapely.multilinestrings(exposed), directed=True
                )
                exposed = tuple(shapely.get_parts(joined))
            for reach in (
                reach
                for line in exposed
                for reach in _reaches(line, controls)
                if reach.intersects(domain)
            ):
                upstream, downstream = (
                    contact(shapely.get_point(reach, end)) for end in (0, -1)
                )
                if (
                    upstream is not None
                    and downstream is not None
                    and upstream < downstream
                ):
                    downstream = None
                fit = _profile(source, reach, width, height, upstream, downstream)
                if fit is not None:
                    pinned = upstream is not None, downstream is not None
                    channels.append(
                        AxisChannel(
                            *fit, kind, source_id, intermittent, pending, pinned
                        )
                    )
    channels.sort(key=lambda channel: channel.pending_culvert)
    match_open_junctions(channels, controls)
    index = shapely.STRtree([*existing, *(channel.footprint for channel in channels)])
    for i, channel in enumerate(channels, start=len(existing)):
        footprint = channel.footprint
        earlier = index.query(footprint, predicate="intersects")
        if np.any(earlier < i):
            occupied = shapely.union_all(
                index.geometries[earlier[earlier < i]], grid_size=CONTACT_GRID_M
            )
            footprint = footprint.difference(occupied, grid_size=CONTACT_GRID_M)
        for part in polygons(footprint):
            yield replace(channel, footprint=part)
