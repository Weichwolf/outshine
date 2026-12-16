"""Rail cuttings across the dry bank below a water bridge."""

from dataclasses import dataclass

import numpy as np
import shapely

from .bridges import WaterCrossing, pier_footprints
from .deck_clearance import LOWER_CLEARANCE
from .rail_deck_alignment import approach_rise
from .rail_hardware import RAIL_TOP_ABOVE_BED
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH
from .rail_turnouts import ALIGNMENT_ALLOWANCE_M


@dataclass(frozen=True)
class BankRailCover:
    crossing: WaterCrossing
    lower_routes: shapely.Geometry
    supports: tuple

    @property
    def footprint(self):
        return self.crossing.footprint

    def soffit(self, xy):
        return self.crossing.span.height(xy) - self.crossing.thickness


def bank_rail_covers(crossings, courses, water, extent):
    if not crossings or not courses:
        return {}
    tracks = shapely.STRtree([axis for _, axis in courses])
    covers = {}
    for crossing in crossings:
        if (
            crossing.steps is not None
            or crossing.cantilever is not None
            or crossing.span.crown is not None
            or crossing.axis is not None
        ):
            continue
        deck = crossing.footprint
        nearby = tracks.geometries[tracks.query(deck, "intersects")]
        if not len(nearby):
            continue
        span = crossing.span
        width = BALLAST_WIDTH / 2 + ALIGNMENT_ALLOWANCE_M
        routes = []
        for part in shapely.get_parts(shapely.intersection(nearby, deck)):
            if (
                not extent.intersects(part)
                or part.geom_type != "LineString"
                or part.dwithin(water, width)
            ):
                continue
            ends = np.asarray(part.coords)[[0, -1]]
            station = (ends - span.origin) @ span.direction
            if (
                station.min() <= width
                or station.max() >= span.length - width
                or not deck.boundary.buffer(1e-6).covers(part.boundary)
            ):
                continue
            routes.append(part)
        if routes:
            opening = shapely.union_all(routes).buffer(width)
            supports = tuple(
                (xy, pier)
                for xy, pier in pier_footprints(crossing)
                if water.contains(shapely.Point(xy))
            )
            covers[id(crossing)] = BankRailCover(crossing, opening, supports)
    return covers


def split_bank_area(junctions, covers, routes):
    """Keep bridge approaches on one profile across terrain patch boundaries."""
    openings = shapely.union_all([deck.lower_routes for deck in covers])
    corridors = [line for line in routes if line.intersects(openings)]
    if not corridors:
        return junctions
    return junctions.difference(
        shapely.union_all(corridors).buffer(BALLAST_WIDTH / 2 + ALIGNMENT_ALLOWANCE_M)
    )


def bank_rail_height(terrain, axes, overpasses):
    cuts = []
    for deck in overpasses:
        if not isinstance(deck, BankRailCover):
            continue
        overlap = shapely.intersection(axes, deck.footprint)
        points = shapely.get_coordinates(overlap)
        if len(points):
            floor = (
                deck.soffit(points).min()
                - LOWER_CLEARANCE["rail"]
                - RAIL_TOP_ABOVE_BED
                - BALLAST_DEPTH
            )
            cuts.append((shapely.union_all(overlap), floor))
    if not cuts:
        return terrain

    def height(xy):
        z = terrain(xy)
        points = shapely.points(xy)
        for crossing, floor in cuts:
            z = np.minimum(z, floor + approach_rise(shapely.distance(points, crossing)))
        return z

    return height
