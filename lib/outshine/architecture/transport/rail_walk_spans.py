"""Complete short rail deck ends above existing pedestrian pavements."""

from functools import cache

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler

from .bridge_passages import route_sections
from .bridges import slab
from .deck_grades import section_deck_edge
from .elevated_rail import DECK_CLEARANCE_MARGIN, track_centreline
from .passage_pavement import profile_triangles
from .rail_approaches import RailFormation
from .rail_deck_alignment import align_deck_terminals, terminal_modes_for
from .rail_deck_supports import END_SUPPORT_REACH_M
from .rail_hardware import build_rail_hardware
from .rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    MAXIMUM_GRADE_CHANGE,
    MAXIMUM_RAIL_GRADE,
    RAIL_CONTACT_TOLERANCE_M,
)
from .rail_turnouts import ALIGNMENT_ALLOWANCE_M, TrackLayout
from .viaducts import LOWER_CLEARANCE, SLAB_DEPTH


def _walk_clearance(walks):
    @cache
    def pavement():
        triangles = np.concatenate([v[f] for v, f in walks if len(f)])
        return shapely.STRtree(shapely.polygons(triangles[:, :, :2])), triangles[
            :, :, 2
        ].max(axis=1)

    def clears(area, soffit):
        index, tops = pavement()
        hits = index.query(area, "intersects")
        return (
            len(hits)
            and tops[hits].max() + LOWER_CLEARANCE["path"] + DECK_CLEARANCE_MARGIN
            <= soffit
        )

    return clears


def _span(deck, axis, bed, end, clears, occupied):
    xy = bed.centreline[:2] if end == 0 else bed.centreline[-1:-3:-1]
    tip = shapely.Point(xy[0])
    if not axis.dwithin(tip, RAIL_CONTACT_TOLERANCE_M):
        return None
    length = axis.project(tip)
    if length <= RAIL_CONTACT_TOLERANCE_M or length > END_SUPPORT_REACH_M:
        return None
    gap = substring(axis, 0, length)
    incoming = xy[1] - xy[0]
    layout = route_sections(gap, BALLAST_WIDTH)
    if layout is None:
        return None
    stations, sections, _, area = layout
    # Compare the actual end faces, avoiding a heading inferred from two rounded positions.
    if not bed.footprint.boundary.buffer(RAIL_CONTACT_TOLERANCE_M).covers(
        shapely.LineString(sections[-1])
    ):
        return None
    z0 = float(deck.height(axis.coords[0])) + BALLAST_DEPTH
    z1, z2 = bed.heights(xy)
    slope = (z1 - z0) / length
    if (
        abs(slope) > MAXIMUM_RAIL_GRADE
        or max(abs(slope), abs((z2 - z1) / np.linalg.norm(incoming) - slope))
        > MAXIMUM_GRADE_CHANGE * length
    ):
        return None
    nearby = occupied.geometries[occupied.query(area)]
    if shapely.area(shapely.intersection(nearby, area)).sum() > 1e-6:
        return None
    if not clears(area, min(z0, z1) - BALLAST_DEPTH - SLAB_DEPTH):
        return None
    z = z0 + stations * slope
    mesh = Mesh(
        np.c_[sections.reshape(-1, 2), np.repeat(z, 2)],
        profile_triangles(len(stations), width=2)[:, ::-1],
    )
    return RailFormation(
        area,
        np.asarray(gap.coords),
        SurfaceSampler(mesh, xy_tolerance_m=RAIL_CONTACT_TOLERANCE_M),
        gauge_m=bed.gauge_m,
    )


def bridge_walk_gaps(meshes, decks, approaches, routes, courses, beds, walks, blocked):
    if (
        not decks
        or not courses
        or routes is None
        or not beds
        or not any(len(f) for _, f in walks)
    ):
        return
    layout, terminals = align_deck_terminals(
        TrackLayout(tuple(a for a in routes if not a.is_empty), ()),
        decks,
        terminal_modes_for(courses),
        ALIGNMENT_ALLOWANCE_M,
    )
    axes = {}
    for line in layout.ordinary:
        for end in (0, -1):
            port = line.coords[end]
            if port in terminals:
                axes.setdefault(port, []).append(line if end == 0 else line.reverse())
    ends = [(bed, end) for bed, _ in beds if bed.layout is None for end in (0, -1)]
    index = shapely.STRtree([shapely.Point(bed.centreline[end]) for bed, end in ends])
    occupied = shapely.STRtree([*blocked, *(bed.footprint for bed, _ in beds)])
    clears = _walk_clearance(walks)
    added = []
    shared = {t for bed, _ in beds for _, t in bed.deck_hardware}
    for deck in decks:
        for track in deck.tracks:
            if track in shared or any(turn.track == track for turn in deck.turnouts):
                continue
            for end in (0, -1):
                port = track.coords[end]
                if (track, end) in approaches or len(axes.get(port, ())) != 1:
                    continue
                axis = axes[port][0]
                near = index.query(shapely.Point(port), "dwithin", END_SUPPORT_REACH_M)
                for i in near:
                    bed, side = ends[i]
                    if bed.gauge_m != deck.track_recipe(track).gauge_m:
                        continue
                    span = _span(deck, axis, bed, side, clears, occupied)
                    if span is None or any(
                        span.footprint.intersection(other).area > 1e-6
                        for other in added
                    ):
                        continue
                    pair = [approaches.get((track, j)) for j in (0, -1)]
                    pair[end] = span
                    hardware, _ = build_rail_hardware(
                        section_deck_edge(track_centreline(track, *pair), deck.profile),
                        0.0,
                        deck.track_recipe(track),
                    )
                    if hardware is None:
                        continue
                    _draw_span(meshes, span, deck)
                    approaches[track, end] = span
                    added.append(span.footprint)
                    break


def _draw_span(meshes, span, deck):
    slab(
        meshes,
        "rail ballast",
        span.footprint,
        span.heights,
        BALLAST_DEPTH,
    )
    for patch in shapely.get_parts(span.footprint.difference(deck.footprint)):
        if patch.geom_type == "Polygon" and patch.area > 1e-6:
            slab(
                meshes,
                "bridge deck",
                patch,
                lambda xy: span.heights(xy) - BALLAST_DEPTH,
                SLAB_DEPTH,
            )
