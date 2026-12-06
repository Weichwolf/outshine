"""Local occupancy conflicts between ordinary buildings, traffic and open water."""

from dataclasses import replace
from hashlib import blake2b

import numpy as np
import shapely

from outshine.contracts import (
    BuildingFootprint,
    FootprintAdjustment,
    HeightInterval,
    Reservation,
)
from outshine.geometry.polygons import polygonal_area, polygons
from outshine.terrain.ground_surface import ROAD_WIDTH, at_grade_width, route_area
from outshine.water.connected_water import OPEN_CHANNEL, STILL_WATER

from .buildings.building_foundations import SINK_M
from .buildings.building_passages import PORTAL_WIDTH_M
from .buildings.structures import classify_structure_marker
from .transport.route_class import route_class
from .transport.viaducts import DEFAULT_ROAD_CLEARANCE_M, LOWER_CLEARANCE

OVERLAY_GRID_M = 1e-6
OPEN_WATER_COVER = (
    OPEN_CHANNEL | STILL_WATER | {"ocean", "sea", "tidal_channel", "ditch", "drain"}
)


def _outline_key(outline, source):
    if hasattr(source, "metres"):
        origin = [source.lon, source.lat]
        outline = shapely.transform(
            outline,
            lambda xy: np.round(xy / source.metres + origin, 8),
        )
    payload = shapely.to_wkb(shapely.normalize(outline), byte_order=1)
    return int.from_bytes(blake2b(payload, digest_size=8).digest(), "big")


def _source_key(kind, observed, shape, source):
    return (
        f"{kind}:{observed}"
        if observed
        else f"{kind}-outline:{_outline_key(shape, source):016x}"
    )


def _through_axis(axis, outline):
    return (
        axis.crosses(outline)
        and not outline.covers(shapely.get_point(axis, 0))
        and not outline.covers(shapely.get_point(axis, -1))
    )


class BuildingClearances:
    def __init__(self, source, transport, water, ground_bounds):
        self.source = source
        self.ground_bounds = ground_bounds
        self.roads = []
        for geometry, tags in transport:
            kind = route_class(tags)
            if (
                kind not in ROAD_WIDTH
                or kind == "path"
                or tags.get("indoor") in (1, "1", "yes", "true")
            ):
                continue
            width = at_grade_width(tags)
            if width is None:
                continue
            for axis in shapely.get_parts(geometry):
                if axis.geom_type == "LineString" and not axis.is_empty:
                    self.roads.append(
                        (axis, tags.get("id"), kind, route_area(axis, width))
                    )
        self.road_index = shapely.STRtree([row[3] for row in self.roads])
        self.water = tuple(
            body for body in water if body.water_class in OPEN_WATER_COVER
        )
        self.water_index = shapely.STRtree([body.footprint for body in self.water])

    def _reservations(self, outline):
        for index in self.road_index.query(outline, predicate="intersects"):
            axis, identifier, kind, pavement = self.roads[index]
            if not _through_axis(axis, outline):
                continue
            occupied = polygonal_area(
                outline.intersection(pavement, grid_size=OVERLAY_GRID_M)
            )
            if occupied.is_empty:
                continue
            low, high = self.ground_bounds(occupied)
            if np.isfinite([low, high]).all():
                yield Reservation(
                    _source_key("route", identifier, axis, self.source),
                    occupied,
                    HeightInterval(
                        low - SINK_M,
                        high + LOWER_CLEARANCE.get(kind, DEFAULT_ROAD_CLEARANCE_M),
                    ),
                    "through carriageway",
                )
        for index in self.water_index.query(outline, predicate="intersects"):
            body = self.water[index]
            occupied = polygonal_area(
                outline.intersection(body.footprint, grid_size=OVERLAY_GRID_M)
            )
            if occupied.is_empty:
                continue
            low, _ = self.ground_bounds(occupied)
            points = shapely.get_coordinates(occupied)
            high = float(np.max(body.heights(self.source, points)))
            if np.isfinite([low, high]).all():
                yield Reservation(
                    _source_key("water", body.source_id, body.footprint, self.source),
                    occupied,
                    HeightInterval(min(low, high) - SINK_M, high + OVERLAY_GRID_M),
                    "open water",
                )

    def adjustment(self, form, tags):
        if form.passages or form.station is not None or classify_structure_marker(tags):
            return None
        if tags.get("building") in {
            "boathouse",
            "floating",
            "stilt_house",
            "transportation",
            "train_station",
        }:
            return None
        outline = form.polygon
        heights = HeightInterval(
            form.foundation.sole_m if form.foundation else form.bottom, form.top
        )
        conflicts = sorted(
            (r for r in self._reservations(outline) if r.heights.overlaps(heights)),
            key=lambda r: (r.purpose, r.owner_id, shapely.normalize(r.geometry).wkb),
        )
        if not conflicts:
            return None
        exclusions = shapely.union_all(
            [r.geometry for r in conflicts], grid_size=OVERLAY_GRID_M
        )
        free = shapely.difference(outline, exclusions, grid_size=OVERLAY_GRID_M)
        remaining = sorted(
            (
                part
                for part in polygons(free)
                if not part.buffer(-PORTAL_WIDTH_M / 2).is_empty
            ),
            key=lambda part: (*part.bounds, shapely.normalize(part).wkb),
        )
        original = BuildingFootprint(
            _source_key("building", tags.get("id"), outline, self.source),
            outline,
            heights,
            (_outline_key(outline, self.source),),
            tags,
        )
        reason = "; ".join(
            dict.fromkeys(f"{r.purpose} {r.owner_id}" for r in conflicts)
        )
        return FootprintAdjustment(
            original,
            tuple(
                replace(original, geometry=part, part=(*original.part, i))
                for i, part in enumerate(remaining)
            ),
            reason,
        )
