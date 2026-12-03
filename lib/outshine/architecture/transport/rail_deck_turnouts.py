"""Fit mapped crossover branches on their existing carrying deck."""

from collections import Counter
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh

from .rail_diamond_geometry import ballast_area
from .rail_hardware import rail_foot_reach, rail_recipe_from_tags
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH
from .rail_switch_hardware import (
    GRID_M,
    SwitchHardware,
    plan_switch_hardware,
    switch_meshes,
)
from .rail_turnouts import (
    ALIGNMENT_ALLOWANCE_M,
    TrackLayout,
    Turnout,
    common_switch_stem,
    join_track_axes,
    minimum_switch_stem,
)
from .tram_rails import RAIL_HEAD_WIDTH_M, track_strips


@dataclass(frozen=True, slots=True)
class DeckRailTurnout:
    track: shapely.LineString
    end: int
    footprint: shapely.Polygon
    turnout: Turnout
    hardware: SwitchHardware

    def products(self, deck):
        triangles = shapely.constrained_delaunay_triangles(
            shapely.orient_polygons(self.footprint)
        )
        triangles = shapely.orient_polygons(triangles)
        xy = shapely.get_coordinates(
            shapely.get_exterior_ring(shapely.get_parts(triangles))
        )
        xy = xy.reshape(-1, 4, 2)[:, :3].reshape(-1, 2)
        surface = Mesh(
            np.c_[xy, deck.height(xy) + BALLAST_DEPTH],
            np.arange(len(xy)).reshape(-1, 3),
        )
        layout = TrackLayout((), (self.turnout,))
        return switch_meshes(
            self.hardware,
            layout,
            self.footprint,
            surface,
            deck.track_recipe(self.track),
        )


def _supported_turnout(deck, layer, track, end, mapped, recipe):
    stock = track if end == -1 else track.reverse()
    mouth = shapely.Point(mapped.coords[-1])
    if not layer.boundary.dwithin(mouth, ALIGNMENT_ALLOWANCE_M):
        return None
    if not shapely.Point(stock.coords[-1]).dwithin(mouth, BALLAST_WIDTH / 2):
        return None
    if stock.distance(mouth) <= 2 * RAIL_HEAD_WIDTH_M:
        return None
    station = stock.project(shapely.Point(mapped.coords[0]))
    stem_minimum = minimum_switch_stem(recipe)
    start = station - stem_minimum - BALLAST_WIDTH
    if start <= GRID_M or stock.length - station < BALLAST_WIDTH:
        return None
    stem = substring(stock, start, station)
    exit = np.asarray([stem.coords[-1], *mapped.coords[1:]])
    fitted = join_track_axes(np.asarray(stem.coords)[::-1], exit, ALIGNMENT_ALLOWANCE_M)
    if fitted is None:
        return None
    branch, _ = fitted
    main = substring(stock, start, stock.length)
    turnout = Turnout((), main, branch)
    if common_switch_stem(main, branch) < stem_minimum:
        return None
    layout = TrackLayout((), (turnout,))
    foot = rail_foot_reach(recipe.gauge_m)
    bearing = shapely.union_all(
        shapely.buffer(
            layout.axes,
            foot,
            cap_style="flat",
            join_style="mitre",
        )
    )
    mouths = shapely.union_all(
        shapely.buffer(
            shapely.points([main.coords[-1], branch.coords[-1]]),
            foot + ALIGNMENT_ALLOWANCE_M,
        )
    )
    clipped_ends = mouths.intersection(layer.buffer(ALIGNMENT_ALLOWANCE_M))
    if bearing.difference(layer.union(clipped_ends), grid_size=GRID_M).area > GRID_M:
        return None
    ballast = ballast_area(layout.axes)
    outline = ballast.intersection(layer, grid_size=GRID_M)
    if outline.geom_type != "Polygon":
        return None
    hardware = plan_switch_hardware(layout, layout.axes, ballast, recipe)
    if (
        hardware is None
        or hardware.positions != (False,)
        or hardware.sleepers.difference(layer, grid_size=GRID_M).area > GRID_M
    ):
        return None
    alternate = plan_switch_hardware(
        layout, layout.axes, ballast, recipe, required_positions=((0, True),)
    )
    if alternate is None:
        return None
    rail_space = shapely.union_all(
        [
            hardware.heads,
            hardware.flangeways,
            alternate.heads,
            alternate.flangeways,
        ]
    )
    for neighbour in deck.tracks:
        if neighbour == track:
            continue
        centre = (deck.track_recipe(neighbour).gauge_m + RAIL_HEAD_WIDTH_M) / 2
        if not neighbour.dwithin(outline, centre + RAIL_HEAD_WIDTH_M / 2):
            continue
        for rail in track_strips((neighbour,), centre, RAIL_HEAD_WIDTH_M):
            if rail.intersection(rail_space).area > GRID_M:
                return None
    return DeckRailTurnout(track, end, outline, turnout, hardware)


def _turnouts(deck, crossovers):
    levels = dict(deck.layer_footprints)
    candidates = []
    for level, mapped, recipe in crossovers:
        layer = levels.get(level)
        if layer is None or not layer.covers(mapped):
            continue
        for branch in (mapped, mapped.reverse()):
            join = shapely.Point(branch.coords[0])
            owners = [
                line
                for line in deck.tracks
                if line.dwithin(join, ALIGNMENT_ALLOWANCE_M)
            ]
            if len(owners) != 1 or deck.track_recipe(owners[0]) != recipe:
                continue
            (track,) = owners
            for end in (0, -1):
                turnout = _supported_turnout(deck, layer, track, end, branch, recipe)
                if turnout is not None:
                    candidates.append(turnout)
    count = Counter((turnout.track, turnout.end) for turnout in candidates)
    return tuple(
        a
        for a in candidates
        if count[a.track, a.end] == 1
        and all(
            a is b or a.footprint.intersection(b.footprint).area <= GRID_M
            for b in candidates
        )
    )


def fit_deck_turnouts(decks, features):
    crossovers = {
        (tags.get("layer", 1), shapely.normalize(line), recipe)
        for name, geometry, tags in features
        if name == "transportation"
        and tags.get("class") == "rail"
        and tags.get("brunnel") == "bridge"
        and tags.get("service") == "crossover"
        and (recipe := rail_recipe_from_tags(tags)) is not None
        for line in shapely.get_parts(geometry)
        if line.geom_type == "LineString"
        and line.length > GRID_M
        and line.is_simple
        and not line.is_ring
    }
    if not crossovers:
        return decks
    candidates = sorted(crossovers, key=lambda item: (item[0], item[1].wkb))
    return [
        replace(deck, turnouts=turnouts)
        if deck.mode == "rail" and (turnouts := _turnouts(deck, candidates))
        else deck
        for deck in decks
    ]
