"""Reserve covered drives independently of pedestrian passage floors."""

from dataclasses import replace
from math import isfinite

import shapely

from outshine.architecture.transport.parking_decks import AISLE_WIDTH_M
from outshine.architecture.transport.service_maneuver import (
    SWEEP_MARGIN_M,
    vehicle_sweep,
)
from outshine.architecture.transport.winding_drives import winding_drives
from outshine.geometry.polygons import polygons
from outshine.terrain.ground_surface import mapped_carriageway_width

from .building_passages import VAULT_HEIGHT_M, VAULT_SLAB_M, BuildingPassage

WALL_MARGIN_M = 0.25


def _drive_opening(building, axis, pavement):
    sweep = vehicle_sweep(axis, [1], 0)
    outside = sweep[~shapely.covers(pavement, sweep)]
    corridor = shapely.union_all([pavement, *outside]).buffer(
        WALL_MARGIN_M, quad_segs=4
    )
    corridor = corridor.simplify(WALL_MARGIN_M / 4)
    piers = tuple(
        part
        for part in polygons(building.difference(corridor))
        if not part.buffer(-WALL_MARGIN_M).is_empty
    )
    return building.difference(shapely.union_all(piers)), piers


def _drive_pavement(legs):
    """Join portal fragments up to the footprint of the returning lanes."""
    bores = []
    returns = []
    for leg, tags in legs:
        width = mapped_carriageway_width(tags) or AISLE_WIDTH_M
        target = bores if tags.get("brunnel") == "tunnel" else returns
        if target is bores and not bores:
            bores.append(
                shapely.Point(leg.coords[0]).buffer(width / 2 + SWEEP_MARGIN_M)
            )
        target.append(leg.buffer(width / 2, cap_style="flat"))
    entrance = shapely.union_all(bores)
    departure = shapely.union_all(returns)
    return entrance.union(departure), entrance.difference(departure)


def open_vehicle_passages(forms, transport, extent, water, ground_bounds):
    drives = list(winding_drives(transport))
    if not drives:
        return ()
    arrivals = []
    index = shapely.STRtree([form.polygon for form in forms])
    for drive in drives:
        turn, legs = drive.turn, drive.legs
        if not extent.covers(turn):
            continue
        loop = shapely.Polygon(turn)
        for i in index.query(turn, predicate="covered_by"):
            form = forms[i]
            building = form.polygon
            if form.passages or form.station or not form.foundation:
                continue
            if sum(loop.contains(ring) for ring in building.interiors) != 1:
                continue
            if building.covers(shapely.Point(legs[0][0].coords[0])):
                continue
            axis = shapely.LineString(
                [
                    legs[0][0].coords[0],
                    *(xy for leg, _ in legs for xy in leg.coords[1:]),
                ]
            )
            pavement, aprons = _drive_pavement(legs)
            cut, piers = _drive_opening(building, axis, pavement)
            if not piers:
                continue
            if water is not None and cut.intersects(water):
                continue
            low, high = ground_bounds(cut.intersection(extent))
            if not isfinite(low) or not isfinite(high):
                continue
            crown = max(form.bottom, high) + VAULT_HEIGHT_M
            if crown + VAULT_SLAB_M > form.top:
                continue
            passage = BuildingPassage(
                axis, cut, {"class": "service"}, low, crown, vault=False
            )
            forms[i] = replace(
                form,
                passages=(passage,),
                corridor=cut,
                piers=piers,
                soffit=crown,
                drive=drive,
            )
            for apron in polygons(aprons):
                if extent.covers(apron) and (water is None or apron.disjoint(water)):
                    arrivals.append((apron, passage.properties))
    return tuple(arrivals)
