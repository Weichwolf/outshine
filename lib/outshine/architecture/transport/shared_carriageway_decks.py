"""Join adjacent carriageway bridgeheads on one surface while retaining their axes."""

from typing import NamedTuple

import numpy as np
import shapely
from shapely.ops import split, substring

from .bridge_approaches import DESIGN_TIE_IN_M
from .viaducts import DEFAULT_ROAD_CLEARANCE_M

CONTACT_TOLERANCE_M = 2e-6


class BridgeLayout(NamedTuple):
    footprint: shapely.Geometry
    axes: tuple
    grades: np.ndarray
    anchors: tuple
    mouths: tuple
    extensions: tuple


def _approach_frame(approach):
    previous, tip = np.asarray(approach.coords)[-2:]
    forward = tip - previous
    return tip, forward / np.linalg.norm(forward)


def shared_bridgeheads(first, second):
    if not first.footprint.intersects(second.footprint):
        return ()
    pairs = []
    for i, (anchor, extension) in enumerate(
        zip(first.anchors, first.extensions, strict=True)
    ):
        _, along = _approach_frame(extension)
        for j, (other, route) in enumerate(
            zip(second.anchors, second.extensions, strict=True)
        ):
            _, heading = _approach_frame(route)
            if along @ heading < np.cos(np.deg2rad(15)):
                continue
            buried = anchor.intersection(second.footprint).length
            buried += other.intersection(first.footprint).length
            if buried > CONTACT_TOLERANCE_M:
                pairs.append((i, j))
    if len({i for i, _ in pairs}) != len(pairs) or len({j for _, j in pairs}) != len(
        pairs
    ):
        return ()
    return tuple(pairs)


def extended_bridgehead_reaches(first, second, pairs):
    # The outer ties follow the through carriageways rather than the parking aisles.
    reach = DESIGN_TIE_IN_M + DEFAULT_ROAD_CLEARANCE_M / min(
        first.grades[0], second.grades[0]
    )
    return {
        tuple(np.round(layout.mouths[index].coords[0], 6)): reach
        for i, j in pairs
        for layout, index in ((first, i), (second, j))
    }


def _shorten_approach(layout, index, datum):
    extension = layout.extensions[index]
    tip, _ = _approach_frame(extension)
    origin, forward = _approach_frame(datum)
    if (tip - origin) @ forward <= CONTACT_TOLERANCE_M:
        return layout
    lateral = forward[::-1] * [1, -1]
    reach = layout.anchors[index].length + np.linalg.norm(tip - origin)
    divider = shapely.LineString(origin + np.outer([-reach, reach], lateral))
    stop = extension.intersection(divider)
    if not isinstance(stop, shapely.Point) or stop.is_empty:
        return None
    pieces = tuple(shapely.get_parts(split(layout.footprint, divider)))
    loose = [p for p in pieces if p.dwithin(shapely.Point(tip), CONTACT_TOLERANCE_M)]
    if len(pieces) != 2 or len(loose) != 1:
        return None
    removed = loose[0]
    retained = next(piece for piece in pieces if piece is not removed)
    new_gate = retained.intersection(removed)
    if not isinstance(new_gate, shapely.LineString) or new_gate.is_empty:
        return None
    matching = [
        j
        for j, axis in enumerate(layout.axes)
        if axis.dwithin(shapely.Point(tip), CONTACT_TOLERANCE_M)
    ]
    if len(matching) != 1:
        return None
    (axis_index,) = matching
    axis = layout.axes[axis_index]
    station = axis.project(stop)
    if shapely.Point(axis.coords[0]).dwithin(shapely.Point(tip), CONTACT_TOLERANCE_M):
        axis = substring(axis, station, axis.length)
    else:
        axis = substring(axis, 0, station)
    axes = (*layout.axes[:axis_index], axis, *layout.axes[axis_index + 1 :])
    if not retained.buffer(CONTACT_TOLERANCE_M).covers(shapely.union_all(axes)):
        return None
    anchors = (*layout.anchors[:index], new_gate, *layout.anchors[index + 1 :])
    if not retained.boundary.buffer(CONTACT_TOLERANCE_M).covers(
        shapely.union_all(anchors)
    ):
        return None
    extensions = (
        *layout.extensions[:index],
        substring(extension, 0, extension.project(stop)),
        *layout.extensions[index + 1 :],
    )
    return BridgeLayout(
        retained, axes, layout.grades, anchors, layout.mouths, extensions
    )


def shared_carriageway_deck(first, second, pairs):
    for i, j in pairs:
        first = _shorten_approach(first, i, second.extensions[j])
        if first is None:
            return None
        second = _shorten_approach(second, j, first.extensions[i])
        if second is None:
            return None
    footprint = shapely.union_all((first.footprint, second.footprint), grid_size=1e-6)
    if not isinstance(footprint, shapely.Polygon):
        return None
    anchors = (*first.anchors, *second.anchors)
    if not footprint.boundary.buffer(5e-6).covers(shapely.union_all(anchors)):
        return None
    layout = BridgeLayout(
        footprint,
        (*first.axes, *second.axes),
        np.r_[first.grades, second.grades],
        anchors,
        (*first.mouths, *second.mouths),
        (*first.extensions, *second.extensions),
    )
    return layout, second.footprint
