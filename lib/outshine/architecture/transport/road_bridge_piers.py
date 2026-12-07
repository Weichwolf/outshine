"""Place road-bridge piers in free space and fit their complete contact surfaces."""

from dataclasses import dataclass
from math import ceil

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.terrain.ground_surface import indexed_surface_elevations

from .road_bridge_terrain import CONTACT_TOLERANCE_M
from .supports import SupportVolume, SupportVolumeBuilder
from .surface import close_surface


@dataclass(frozen=True, slots=True)
class RoadBridgePier:
    footprint: shapely.Polygon
    contact: SupportVolume
    foundation: Mesh


def draw_road_bridge_piers(meshes, piers):
    for pier in piers:
        for body in pier.contact.body, pier.foundation:
            meshes.add("bridge deck", body.vertices, body.triangles)


def fit_road_bridge_pier(builder, foot, footing_depth_m, minimum_exposed_m):
    volume, _ = builder.build(foot, minimum_height_m=minimum_exposed_m)
    if volume is None:
        return None
    return RoadBridgePier(
        foot, volume, close_surface(volume.lower_contact, footing_depth_m)
    )


def _span_piers(stations, feet, candidates, first, last, span_m, place):
    while stations[last] - stations[first] > span_m:
        next_station = stations[first] + min(
            span_m, (stations[last] - stations[first]) / 2
        )
        available = candidates[
            (candidates > first)
            & (candidates < last)
            & (stations[candidates] - stations[first] <= span_m)
        ]
        preference = np.argsort(abs(stations[available] - next_station), kind="stable")
        for next_index in available[preference]:
            if place(feet[next_index]):
                first = next_index
                break
        else:
            return False
    return True


def fit_road_bridge_piers(
    deck,
    axes,
    ground,
    reserved,
    *,
    slab_depth_m,
    radius_m,
    span_m,
    footing_depth_m,
    minimum_exposed_m,
    bearings=None,
):
    """Use centreline terrain contacts for layout and whole footprints for pier fits."""
    dimensions = [slab_depth_m, radius_m, span_m, footing_depth_m, minimum_exposed_m]
    if (
        not np.isfinite(dimensions).all()
        or min(dimensions) <= 0
        or span_m <= 2 * radius_m
    ):
        raise ValueError(
            "positive finite dimensions and a span wider than the pier required"
        )
    underside = Mesh(deck.vertices - [0, 0, slab_depth_m], deck.triangles)
    footprint = shapely.union_all(shapely.polygons(deck.vertices[deck.triangles, :2]))
    height = indexed_surface_elevations((ground.vertices, ground.triangles))
    bottom = indexed_surface_elevations((underside.vertices, underside.triangles))
    builder = SupportVolumeBuilder(ground, underside)
    result = []

    def place(foot):
        if any(pier.footprint.intersects(foot) for pier in result):
            return False
        pier = fit_road_bridge_pier(builder, foot, footing_depth_m, minimum_exposed_m)
        if pier is None:
            return False
        result.append(pier)
        return True

    for axis in axes:
        stations = np.linspace(0, axis.length, ceil(axis.length / radius_m) + 1)
        footprints = [pier.footprint for pier in result]
        projected = shapely.line_locate_point(axis, shapely.centroid(footprints))
        supports = projected[
            shapely.covers(footprints, shapely.line_interpolate_point(axis, projected))
        ]
        stations = np.unique(np.r_[stations, supports])
        sample = np.clip(
            stations, CONTACT_TOLERANCE_M, axis.length - CONTACT_TOLERANCE_M
        )
        xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, sample))
        deck_z, ground_z = bottom(xy), height(xy)
        if not np.isfinite(deck_z).all() or not np.isfinite(ground_z).all():
            return None
        relief = deck_z - ground_z
        centres = shapely.points(xy)
        airborne = relief > 0
        airborne[np.searchsorted(stations, supports)] = False
        if bearings is not None:
            ends = shapely.points(np.asarray(axis.coords)[[0, -1]])
            airborne[[0, -1]] &= ~shapely.dwithin(ends, bearings, CONTACT_TOLERANCE_M)
        ranges = np.flatnonzero(np.diff(np.r_[False, airborne, False])).reshape(-1, 2)
        if airborne[0] or airborne[-1]:
            return None
        feet = shapely.buffer(centres, radius_m, quad_segs=3)
        candidates = np.flatnonzero(
            (relief >= minimum_exposed_m)
            & shapely.covers(footprint, feet)
            & ~shapely.intersects(reserved, feet)
        )
        for start, stop in ranges:
            if not _span_piers(
                stations, feet, candidates, start - 1, stop, span_m, place
            ):
                return None
    return tuple(result)
