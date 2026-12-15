"""Join free stair landings to the uphill face of retained buildings."""

from itertools import pairwise

import numpy as np
import shapely

from outshine.architecture.transport.bridges import retaining_edge_guards
from outshine.architecture.transport.tunnel_guards import RETAINING_GUARD_DROP_M

from .building_envelope import exposed_wall
from .entrances import (
    DOOR_HEIGHT_M,
    ENTRY_LANDING_M,
    LANDING_DEPTH_M,
    STREET_STOREY_M,
    WALK_WIDTH_M,
    EntranceFloor,
    Frontage,
    door_opening,
    edge_frame,
    has_street_storey,
)
from .roof_edges import FLAT_ROOF_DEPTH_M
from .setback import setback_storey


def _entry(panel, form, eave, neighbours, ground):
    z = panel.elevation
    if (
        form.minimum_height
        or form.passages
        or form.station is not None
        or form.windows.clerestory
        or not has_street_storey(form)
        or z < form.bottom + STREET_STOREY_M
        or z + DOOR_HEIGHT_M > eave
        or panel.edge.length < WALK_WIDTH_M
    ):
        return
    edge = shapely.get_coordinates(panel.edge)
    outward = 2 * (np.array(panel.footprint.centroid.coords[0]) - edge.mean(axis=0))
    rim = edge + outward
    polygon = shapely.orient_polygons(form.polygon)
    for side, (a, b) in enumerate(pairwise(np.asarray(polygon.exterior.coords))):
        if np.linalg.norm(b - a) < panel.edge.length:
            continue
        length, axis, normal = edge_frame(a, b)
        if normal @ outward > -0.95 * np.linalg.norm(outward):
            continue
        gaps = (rim - a) @ normal
        stations = (rim - a) @ axis
        if (
            gaps.min() <= 0
            or gaps.max() > LANDING_DEPTH_M
            or stations.min() < 0
            or stations.max() > length
            or np.ptp(stations) < WALK_WIDTH_M
        ):
            continue
        sill = rim - gaps[:, None] * outward / (outward @ normal)
        stations = (sill - a) @ axis
        if stations.min() < 0 or stations.max() > length:
            continue
        station = stations.mean()
        face = exposed_wall(a, b, z, z + DOOR_HEIGHT_M, neighbours)
        if face is not None and not face.covers(shapely.box(*door_opening(station, z))):
            continue
        inside = sill - ENTRY_LANDING_M * normal
        deck = shapely.Polygon([rim[0], rim[1], sill[1], *inside[::-1], sill[0]])
        approach = shapely.Polygon([*edge, *sill[::-1]])
        if (
            not polygon.buffer(1e-6).covers(shapely.Polygon([*sill, *inside[::-1]]))
            or polygon.intersection(approach).area > 1e-6
            or ground.open_floor(deck, a, z, np.zeros(2)) is None
        ):
            continue
        floor = EntranceFloor(deck, a, z, np.zeros(2))
        return Frontage(
            side, station, z, approach, low=False, sill=z, floor=(floor,), upper=True
        )


def _side_guards(panel, area, runs, ground):
    corners = shapely.get_coordinates(shapely.orient_polygons(area))
    for a, b in pairwise(corners):
        line = shapely.LineString([a, b])
        if line.equals(panel.edge) or line.disjoint(panel.edge):
            continue
        heights = ground.height_range(line)
        if (
            heights is None
            or panel.elevation - heights[0] >= RETAINING_GUARD_DROP_M
            or any(line.dwithin(run, 1e-6) for run in runs)
        ):
            yield shapely.LineString([(*a, panel.elevation), (*b, panel.elevation)])


def connect_stair_entries(
    meshes, landings, forms, eaves, neighbours, tags, fronts, excluded, ground
):
    for panel, runs in landings:
        area = panel.footprint
        for i, form in enumerate(forms):
            if (
                ground is None
                or i in fronts
                or form.polygon in excluded
                or not area.dwithin(form.polygon, LANDING_DEPTH_M)
            ):
                continue
            eave = eaves[i]
            if eave == form.top:
                if (
                    not neighbours[i]
                    and (step := setback_storey(form, tags[i])) is not None
                ):
                    eave = step.base
                # Allow for a recessed flat roof deck.
                eave -= FLAT_ROOF_DEPTH_M
            front = _entry(panel, form, eave, neighbours[i], ground)
            if front is None:
                continue
            deck = front.floor[0].footprint
            if any(
                other.polygon.intersects(deck) for other in forms if other is not form
            ) or any(
                other.approach.intersects(front.approach) for other in fronts.values()
            ):
                continue
            fronts[i] = front
            # Move the protected edge to both sides of the short span.
            area = front.approach
            runs = _side_guards(panel, area, runs, ground)
            break
        retaining_edge_guards(meshes, area, runs, infill=True)
