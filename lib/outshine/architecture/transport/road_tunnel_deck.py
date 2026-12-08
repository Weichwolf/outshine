"""Separate an exposed bridge deck from the retained approach to a road bore."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)


def elevated_tunnel_panels(bore, ground, depth, *, at_end=False):
    """Count consecutive panels with verified room for a slab above the terrain."""
    if not np.isfinite(depth) or depth <= 0:
        raise ValueError("positive finite slab depth required")
    spans = (*bore.cover, *bore.roof)
    panels = len(bore.points) - 1
    if at_end:
        first, last = max((b for _, b in spans), default=0), panels
    else:
        first, last = 0, min((a for a, _ in spans), default=panels)
    if first == last:
        return 0
    road = _pavement_parts(bore, first, last)
    xy, pavement, terrain = surface_overlay(road, ground, bore.footprint)
    gap = face_height(road, pavement, xy) - face_height(ground, terrain, xy)
    width = bore.points.shape[1]
    faces = np.full(len(road.triangles), np.inf)
    np.minimum.at(faces, pavement, gap)
    rows = road.triangles.min(axis=1) // width
    need_ground = np.zeros(last - first, dtype=bool)
    failed = ~np.isfinite(faces) | (faces < depth + CONTACT_TOLERANCE_M)
    need_ground[rows[failed]] = True
    if at_end:
        need_ground = need_ground[::-1]
    blocked = np.flatnonzero(need_ground)
    return int(blocked[0]) if len(blocked) else len(need_ground)


def _pavement_parts(bore, begin, end):
    width = bore.points.shape[1]
    faces = bore.faces
    within = (faces.min(axis=1) >= begin * width) & (
        faces.max(axis=1) < (end + 1) * width
    )
    return Mesh(
        bore.points[begin : end + 1].reshape(-1, 3), faces[within] - begin * width
    )


def split_tunnel_deck(bore, count, *, at_end=False):
    """Cut only the retained reach and share its last pavement section with the deck."""
    panels = len(bore.points) - 1
    if not 0 < count < panels:
        raise ValueError("both deck and bore must have pavement panels")
    junction = panels - count if at_end else count
    deck_first, deck_last = (junction, panels) if at_end else (0, junction)
    bore_first, bore_last = (0, junction) if at_end else (junction, panels)
    if any(
        first < bore_first or last > bore_last
        for first, last in (*bore.cover, *bore.roof)
    ):
        raise ValueError("the deck must not overlap tunnel lining")
    pavement = _pavement_parts(bore, bore_first, bore_last)
    deck = _pavement_parts(bore, deck_first, deck_last)
    deck_area = shapely.union_all(shapely.polygons(deck.vertices[deck.triangles, :2]))
    spans = tuple((a - bore_first, b - bore_first) for a, b in bore.cover)
    lining = (
        None if bore.lining is None else tuple(row - bore_first for row in bore.lining)
    )
    return (
        replace(
            bore,
            footprint=bore.footprint.difference(deck_area),
            openings=bore.openings.difference(deck_area),
            points=bore.points[bore_first : bore_last + 1],
            faces=pavement.triangles,
            covered=spans[0] if len(spans) == 1 else None,
            covered_spans=spans if len(spans) > 1 else (),
            lining=lining,
            buried_start=bore.buried_start and at_end,
            buried_end=bore.buried_end and not at_end,
        ),
        deck,
    )
