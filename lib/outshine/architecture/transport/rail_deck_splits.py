"""Carry a single fitted lead onto two diverging tracks on the same deck."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler

from .bridges import cap_mesh
from .rail_approaches import RailFormation
from .rail_itineraries import connects_both_ways
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH, RAIL_CONTACT_TOLERANCE_M
from .rail_switch_hardware import GRID_M, plan_switch_hardware, switch_meshes
from .rail_turnouts import (
    MINIMUM_TURN_RADIUS_M,
    TURN_CHORD_ERROR_M,
    TrackLayout,
    Turnout,
    minimum_switch_stem,
)
from .road_connection import cubic_road_connection


@dataclass(frozen=True)
class DeckSwitchFormation(RailFormation):
    replaced_tracks: tuple = ()


def _branch(main, other, recipe):
    stem = minimum_switch_stem(recipe)
    start, along = np.asarray(main.coords[:2])
    if np.linalg.norm(along - start) <= stem:
        return None
    before, end = np.asarray(other.coords[-2:])
    tangent = (end - before) / np.linalg.norm(end - before)
    nose = end - recipe.sleeper_width_m * tangent
    curve = cubic_road_connection(
        (main.interpolate(stem).coords[0], along - start),
        (nose, tangent),
        handles=(1 / 3, 1 / 3),
        minimum_radius_m=MINIMUM_TURN_RADIUS_M,
        error_m=TURN_CHORD_ERROR_M,
    )
    if curve is None:
        return None
    return shapely.LineString([start, *curve.coords, end])


def _switch(deck, main, other, recipe, tracks):
    branch = _branch(main, other, recipe)
    if branch is None or not branch.is_simple or main.crosses(branch):
        return None
    if any(
        min(main.distance(line), branch.distance(line)) < BALLAST_WIDTH
        for line in deck.tracks
        if line not in tracks
    ):
        return None
    layout = TrackLayout((), (Turnout((), main, branch),))
    outline = shapely.union_all(
        shapely.buffer(
            layout.axes, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"
        ),
        grid_size=GRID_M,
    )
    if outline.geom_type != "Polygon" or not deck.footprint.buffer(
        RAIL_CONTACT_TOLERANCE_M
    ).covers(outline):
        return None
    hardware = plan_switch_hardware(layout, layout.axes, outline, recipe)
    if (
        hardware is None
        or plan_switch_hardware(
            layout,
            layout.axes,
            outline,
            recipe,
            required_positions=((0, not hardware.positions[0]),),
        )
        is None
    ):
        return None
    sections = None if deck.profile is None else deck.profile.strips(outline)
    vertices, faces = cap_mesh(
        outline, lambda xy: deck.height(xy) + BALLAST_DEPTH, sections
    )
    vertices, index = np.unique(vertices, axis=0, return_inverse=True)
    mesh = Mesh(vertices, index.ravel()[faces])
    bed = DeckSwitchFormation(
        outline,
        np.asarray(main.coords),
        SurfaceSampler(mesh, xy_tolerance_m=RAIL_CONTACT_TOLERANCE_M),
        layout.running_axes(hardware.positions),
        replaced_tracks=tracks,
        layout=layout,
        gauge_m=recipe.gauge_m,
    )
    return bed, switch_meshes(hardware, layout, outline, mesh, recipe)


def shared_tip_switch(deck):
    """Find an unambiguous shared lead before fitting the adjoining ground track."""
    if deck.mode != "rail" or deck.turnouts or len(deck.tracks) < 2:
        return None
    tips = defaultdict(list)
    for line in deck.tracks:
        tips[line.coords[0]].append((line, 0))
        tips[line.coords[-1]].append((line, -1))
    pairs = [members for members in tips.values() if len(members) > 1]
    if len(pairs) != 1 or len(pairs[0]) != 2:
        return None
    tracks = tuple(line for line, _ in pairs[0])
    recipe, other = map(deck.track_recipe, tracks)
    if recipe != other:
        return None
    a, b = (line if end == 0 else line.reverse() for line, end in pairs[0])
    if np.linalg.norm(np.subtract(a.coords[-1], b.coords[-1])) < BALLAST_WIDTH:
        return None
    for main, branch in ((a, b), (b, a)):
        product = _switch(deck, main, branch, recipe, tracks)
        if product is not None:
            return product
    return None


def deck_splits(decks, courses, beds, reserved):
    paired = {}
    found = {}
    for deck in decks:
        product = deck.shared_tip_switch
        if product is not None:
            if not any(
                line in reserved for line in product[0].replaced_tracks
            ) and connects_both_ways(beds, product):
                found[id(deck)] = product
            continue
        if (
            deck.mode != "rail"
            or deck.turnouts
            or len(deck.tracks) != 2
            or any(t in reserved for t in deck.tracks)
        ):
            continue
        first, second = deck.tracks
        if first.distance(second) >= BALLAST_WIDTH:
            continue
        for main in (first, first.reverse()):
            for other in (second, second.reverse()):
                if (
                    np.linalg.norm(np.subtract(main.coords[0], other.coords[0]))
                    < BALLAST_WIDTH
                    and np.linalg.norm(np.subtract(main.coords[-1], other.coords[-1]))
                    >= BALLAST_WIDTH
                ):
                    paired[id(deck)] = deck, main, other
    if not paired:
        return found
    joins = defaultdict(set)
    for nodes, line in courses:
        for end in (0, -1):
            joins[line.coords[end]].add(nodes[-1 if end == 0 else 0])
    points = []
    for bed, _ in beds:
        axes = (
            bed.layout.axes
            if bed.layout is not None
            else bed.running_axes or (shapely.LineString(bed.centreline),)
        )
        points.extend(
            shapely.Point(line.coords[end]) for line in axes for end in (0, -1)
        )
    tree = shapely.STRtree(points)

    def connected(point):
        return (
            len(tree.query(shapely.Point(point), "dwithin", RAIL_CONTACT_TOLERANCE_M))
            > 0
        )

    for owner, (deck, a, b) in paired.items():
        if not joins[a.coords[0]].intersection(joins[b.coords[0]]):
            continue
        if (
            not connected(a.coords[-1])
            or not connected(b.coords[-1])
            or connected(a.coords[0]) == connected(b.coords[0])
        ):
            continue
        recipe, other = map(deck.track_recipe, deck.tracks)
        if recipe != other:
            continue
        main, branch = (a, b) if connected(a.coords[0]) else (b, a)
        product = _switch(deck, main, branch, recipe, deck.tracks)
        if product is not None and connects_both_ways(beds, product):
            found[owner] = product
    return found
