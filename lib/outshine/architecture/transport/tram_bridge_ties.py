"""Select road-bridge tie positions that can reach railway clearance at tram grade."""

from itertools import product

import numpy as np
import shapely

from outshine.architecture.transport.rail_parameters import TRAM_GRADE_LIMIT

from .bridge_approaches import DESIGN_TIE_IN_M, road_tie_edge, road_tie_in

TIE_STATIONS = 9
TIE_SPACING_M = DESIGN_TIE_IN_M / 4
MAXIMUM_TIE_LAYOUTS = 3
HEIGHT_TOLERANCE_M = 2e-6


def _clearance_envelopes(tracks, lower_rail, ground):
    envelopes = []
    for track in tracks:
        for area, clearance in lower_rail:
            inside = track.deck_axis.intersection(area)
            if inside.is_empty:
                continue
            triangles = ground.index.query(inside, "intersects")
            sections = shapely.intersection(ground.index.geometries[triangles], inside)
            xy = shapely.get_coordinates([inside, *sections])
            along = shapely.line_locate_point(track.course, shapely.points(xy))
            floor = ground.height(xy) + clearance
            envelopes.append((track.course, along, floor))
    return tuple(envelopes)


def _edge_reaches_clearance(edge, envelopes, ground):
    for course, along, floor in envelopes:
        contact = course.intersection(edge)
        if contact.geom_type != "Point" or contact.is_empty:
            return None
        z = ground.height(shapely.get_coordinates(contact))[0]
        if not np.isfinite(z):
            return None
        distance = abs(along - course.project(contact))
        if np.any(z + distance * TRAM_GRADE_LIMIT + HEIGHT_TOLERANCE_M < floor):
            return False
    return True


def _tie_options(extension, end, approach, road_width, envelopes, ground):
    reaches = []
    previous = extension.length
    width = end.length
    tests = extension.length + TIE_SPACING_M * np.arange(1, TIE_STATIONS)
    for target in tests:
        trial = road_tie_in(approach, road_width, target)
        if trial is None or trial.length <= previous + HEIGHT_TOLERANCE_M:
            continue
        previous = trial.length
        if _edge_reaches_clearance(road_tie_edge(trial, width), envelopes, ground):
            reaches.append(float(target))
            if len(reaches) >= MAXIMUM_TIE_LAYOUTS:
                break
    return tuple(reaches)


def tram_bridge_ties(layout, tracks, lower_rail, approaches, ground, road_width):
    """Return alternative reaches when a fixed tie contradicts the grade bound."""
    envelopes = _clearance_envelopes(tracks, lower_rail, ground)
    fits = tuple(
        _edge_reaches_clearance(edge, envelopes, ground) for edge in layout.anchors
    )
    if None in fits or all(fits):
        return None
    keys = tuple(tuple(np.round(mouth.coords[0], 6)) for mouth in layout.mouths)
    original = tuple(extension.length for extension in layout.extensions)
    choices = (
        (extension.length,)
        if fit
        else _tie_options(
            extension,
            edge,
            shapely.LineString(approaches[key].points),
            road_width,
            envelopes,
            ground,
        )
        for key, extension, edge, fit in zip(
            keys, layout.extensions, layout.anchors, fits, strict=True
        )
    )
    alternatives = sorted(
        (pair for pair in product(*choices) if pair != original),
        key=lambda pair: (sum(pair), pair),
    )
    return tuple(
        dict(zip(keys, pair, strict=True))
        for pair in alternatives[:MAXIMUM_TIE_LAYOUTS]
    )
