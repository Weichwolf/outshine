"""Fit transverse bridge towers around the carried traffic envelope."""

from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely

from outshine.architecture.buildings.building_envelope import BuildingVolume
from outshine.architecture.buildings.building_foundations import building_foundations
from outshine.architecture.buildings.structures import suppressed
from outshine.architecture.transport.bridge_truss import steel_member
from outshine.architecture.transport.bridges import ROAD_GUARD_SHOULDER_M, slab
from outshine.architecture.transport.rail_parameters import BALLAST_WIDTH
from outshine.architecture.transport.viaducts import carried_clearance
from outshine.geometry.polygons import polygons
from outshine.terrain.ground_surface import route_area

MINIMUM_LEG_WIDTH_M = 1.5


@dataclass(frozen=True)
class BridgeTower:
    outline: shapely.Polygon
    legs: tuple[shapely.Polygon, shapely.Polygon]
    base: float
    crown: float
    top: float
    direction: np.ndarray
    depth: float

    @property
    def lintel_top(self):
        return min(self.top, self.crown + self.depth / 2)

    def volumes(self):
        return [
            *(BuildingVolume(leg, self.base, self.top) for leg in self.legs),
            BuildingVolume(self.outline, self.crown, self.lintel_top),
        ]


def _through_route(footprint, roads, axis, start, stop):
    for road in roads:
        if not road.crosses(footprint):
            continue
        stations = shapely.get_coordinates(road) @ axis
        if (
            stations[0] < start
            and stations[-1] > stop
            or stations[-1] < start
            and stations[0] > stop
        ):
            return True
    return False


def _fit_tower(footprint, foundation, top, decks, roads):
    lower, upper = decks
    axis = lower.direction
    normal = axis[::-1] * [-1, 1]
    frame = np.stack((axis, normal))
    corners = shapely.get_coordinates(footprint) @ frame.T
    (start, left), (stop, right) = corners.min(axis=0), corners.max(axis=0)
    depth = stop - start
    if not 0 < depth <= (right - left) / 2:
        return None
    if not all(_through_route(footprint, lanes, axis, start, stop) for lanes in roads):
        return None
    clearance = shapely.union_all(
        [
            area
            for deck in decks
            for area in (
                deck.pavement,
                *(path for _, path in deck.walks),
                *(route_area(track.axis, BALLAST_WIDTH) for track in deck.tracks),
            )
        ]
    ).intersection(footprint)
    if clearance.area <= 1e-6:
        return None
    points = shapely.get_coordinates(clearance)
    span = points @ normal
    first = span.min() - ROAD_GUARD_SHOULDER_M
    last = span.max() + ROAD_GUARD_SHOULDER_M
    if min(first - left, right - last) < MINIMUM_LEG_WIDTH_M:
        return None
    portal = shapely.Polygon(
        np.array(
            [(start - 1, first), (stop + 1, first), (stop + 1, last), (start - 1, last)]
        )
        @ frame
    )
    legs = tuple(polygons(footprint.difference(portal)))
    crown = float(upper.height(points).max() + carried_clearance(upper.tracks))
    base = foundation.sole_m
    if (
        len(legs) != 2
        or not np.isfinite(crown)
        or top < crown + 0.6
        or base >= lower.soffit(points).min()
    ):
        return None
    return BridgeTower(footprint, legs, base, crown, top, axis, depth)


def bridge_towers(features, viaducts, height):
    lower = {d.footprint: d for d in viaducts if d.stack_spacing == 0}
    if not lower:
        return {}
    corridors = shapely.union_all(list(lower))
    shapely.prepare(corridors)
    buildings = {
        polygon: tags["render_height"]
        for name, geometry, tags in features
        if name == "building"
        and tags.get("render_min_height", 0) == 0
        and tags.get("render_height", 0) > 3.4
        and not suppressed(tags)
        and corridors.intersects(geometry)
        for polygon in polygons(shapely.make_valid(geometry))
    }
    axes = {
        id(geometry): geometry
        for name, geometry, _ in features
        if name == "transportation"
    }
    shapes = np.asarray(list(buildings), dtype=object)
    index = shapely.STRtree(shapes)
    result = {}
    for upper in viaducts:
        bottom = lower.get(upper.footprint)
        if bottom is None or upper.outline_layer != bottom.outline_layer + 1:
            continue
        roads = [
            [axes[key] for key in deck.carriageways if key in axes]
            for deck in (bottom, upper)
        ]
        candidates = shapes[index.query(upper.footprint, "covers")]
        for foundation in building_foundations(candidates, height):
            footprint = foundation.footprint
            fit = _fit_tower(
                footprint,
                foundation,
                foundation.seat_m + buildings[footprint],
                (bottom, upper),
                roads,
            )
            if fit is not None:
                result[footprint] = fit
    return result


def draw_bridge_tower(meshes, tower):
    for volume in tower.volumes():
        slab(
            meshes,
            "bridge deck",
            volume.footprint,
            lambda xy, z=volume.top: np.full(len(xy), z),
            volume.top - volume.bottom,
        )
    if tower.top - tower.lintel_top < tower.depth:
        return
    centers = np.array([leg.centroid.coords[0] for leg in tower.legs])
    width = np.linalg.norm(centers[1] - centers[0])
    bays = max(1, int(np.ceil((tower.top - tower.lintel_top) / width)))
    z = np.linspace(tower.lintel_top, tower.top - 0.35, bays + 1)
    across = np.r_[tower.direction, 0.0]
    for lo, hi in pairwise(z):
        bottom, top = np.c_[centers, [lo, lo]], np.c_[centers, [hi, hi]]
        for i in range(2):
            steel_member(meshes, bottom[i], top[1 - i], across, 0.55)
        steel_member(meshes, top[0], top[1], across, 0.7)
