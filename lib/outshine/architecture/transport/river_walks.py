"""Resolve a stair-served riverside deck beside a covered bank walk."""

from collections import defaultdict
from dataclasses import dataclass
from types import SimpleNamespace
from typing import TYPE_CHECKING

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import (
    PASSAGE_WIDTH_M,
    at_grade_width,
    path_material,
)

from .bridge_junctions import LandingZone
from .bridges import edge_guards, slab
from .pedestrian_overpasses import (
    CORRIDOR_MARGIN_M,
    DECK_DEPTH_M,
    WIDTH_M,
    PedestrianOverpass,
    walking_deck_footprint,
    walking_deck_supports,
)
from .rail_footbridges import LANDING_LENGTH_M, RISERS_PER_FLIGHT
from .road_grade_contacts import pavement_edge_profile, surface_index
from .route_class import NON_PUBLIC
from .stairs import GROUND_FLIGHT_LIMIT, Stairway, fit_stairway, fit_stairway_with_rest
from .stepped_bridge import LANDING_CLEARANCE_M

if TYPE_CHECKING:
    from ..buildings.covered_bridge_walks import CoveredBridgeWalk


@dataclass(frozen=True)
class RiverWalk:
    covered: "CoveredBridgeWalk"
    axis: shapely.LineString
    outline: shapely.Polygon
    layer: int
    material: str
    mapped: tuple
    flights: tuple
    links: tuple
    deck: shapely.Polygon

    def landings(self):
        for link, flight in zip(self.links, self.flights, strict=True):
            yield LandingZone(_apron(*flight.coords), None)
            for leg in shapely.get_segments(link):
                yield LandingZone(
                    leg.buffer(PASSAGE_WIDTH_M / 2, cap_style="flat"), leg
                )


def _apron(start, end):
    axis = np.subtract(end, start)
    approach = shapely.LineString(
        [start - LANDING_LENGTH_M * axis / np.linalg.norm(axis), start]
    )
    return approach.buffer(WIDTH_M / 2, cap_style="flat")


def draw_river_landings(meshes, decks, ground_stairs):
    """Span the part of a bank landing cut away by a lower stair."""
    for deck in decks:
        if deck.river_outline is None:
            continue
        for flight in deck.stairs:
            foot, head = flight.ports
            apron = _apron(foot.point, head.point)
            for lower in ground_stairs:
                if not lower.footprint.intersects(apron):
                    continue
                cut = lower.footprint.intersection(apron, grid_size=1e-6)
                for part in shapely.get_parts(cut):
                    if part.area < 1e-6:
                        continue
                    levels = lower.heights[shapely.intersects(lower.treads, part)]
                    if (
                        not len(levels)
                        or levels.max() + 2.1 + DECK_DEPTH_M > foot.elevation
                    ):
                        continue
                    height = lambda xy, z=foot.elevation: np.full(len(xy), z)
                    slab(
                        meshes,
                        "bridge deck",
                        part,
                        height,
                        DECK_DEPTH_M,
                        walk_surfaces=((deck.material, part),),
                    )
                    edge_guards(
                        meshes,
                        part,
                        SimpleNamespace(height=height),
                        [lower.footprint.boundary, shapely.LineString(foot.edge)],
                        all_edges=True,
                    )


def _paths(transport, extent):
    banks, flights, walks = defaultdict(list), defaultdict(list), []
    for geom, tags in transport:
        if (
            tags.get("class") != "path"
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or tags.get("indoor")
            or tags.get("level")
            or not geom.geom_type.endswith("LineString")
        ):
            continue
        bridge = tags.get("brunnel") == "bridge"
        steps = tags.get("subclass") == "steps"
        layer = tags.get("layer", 1)
        if not bridge and (steps or not at_grade_width(tags)):
            continue
        for axis in shapely.get_parts(geom):
            if not axis.length or not extent.covers(axis):
                continue
            if bridge and not steps:
                if tags.get("subclass") not in {"footway", "path", "pedestrian"}:
                    continue
                walks.append((axis, layer, path_material(tags)))
                continue
            for line in (axis, axis.reverse()):
                if bridge:
                    flights[line.coords[-1], layer].append(line)
                else:
                    banks[line.coords[0]].append(line)
    return banks, flights, walks


def _clear_flight(line, fixed):
    if len(line.coords) != 2:
        return None
    start, end = np.asarray(line.coords)
    side = (end - start)[::-1] * [-1, 1] / line.length
    for shift in (0, WIDTH_M / 4, -WIDTH_M / 4, WIDTH_M / 2, -WIDTH_M / 2):
        candidate = shapely.LineString([start + side * shift, end])
        if not candidate.buffer(
            WIDTH_M / 2 + CORRIDOR_MARGIN_M, cap_style="flat"
        ).intersects(fixed):
            return candidate
    return None


def _approach(walk, link, flight):
    """Meet the bottom tread squarely and turn outside the covered strip."""
    start, top = np.asarray(flight.coords)
    before = start - (top - start) * (PASSAGE_WIDTH_M / flight.length)
    guide = list(link.coords)[:0:-1]
    end = 0 if guide[0] == walk.coords[0] else -1
    outward = np.subtract(guide[0], walk.coords[1 if end == 0 else -2])
    outward /= np.linalg.norm(outward)
    first = guide[1] if len(guide) > 1 else before
    if (np.subtract(first, guide[0]) @ outward) < PASSAGE_WIDTH_M / 2:
        guide.insert(1, guide[0] + LANDING_LENGTH_M * outward)
    return shapely.remove_repeated_points(shapely.LineString([*guide, before, start]))


def river_walks(transport, covered, extent, water, fixed):
    if not covered or water.is_empty:
        return
    banks, flights, walks = _paths(transport, extent)
    assigned = set()
    for walk in covered:
        ports = {walk.floor.route.line.coords[i] for i in (0, -1)}
        outlines = [
            part
            for geom, tags in transport
            if id(geom) in walk.replaced and tags.get("class") == "bridge"
            for part in shapely.get_parts(geom)
        ]
        for axis, layer, material in walks:
            if layer != walk.layer or axis in assigned or not water.covers(axis):
                continue
            parents = [area for area in outlines if area.covers(axis)]
            if len(parents) != 1:
                continue
            outline = parents[0]
            if any(
                tags.get("class") not in {"path", "bridge", "pier"}
                and tags.get("brunnel") == "bridge"
                and geom.intersection(outline).length > WIDTH_M
                for geom, tags in transport
            ):
                continue
            pairs = [
                [
                    (flight, link)
                    for flight in flights[axis.coords[i], layer]
                    if outline.buffer(WIDTH_M / 2).covers(flight)
                    for link in banks[flight.coords[0]]
                    if link.coords[-1] in ports
                ]
                for i in (0, -1)
            ]
            if any(len(end) != 1 for end in pairs):
                continue
            mapped, links = zip(*(end[0] for end in pairs), strict=True)
            if {link.coords[-1] for link in links} != ports:
                continue
            fitted = tuple(_clear_flight(line, fixed) for line in mapped)
            if None in fitted or any(
                not extent.covers(line.buffer(WIDTH_M / 2, cap_style="flat"))
                for line in fitted
            ):
                continue
            deck = walking_deck_footprint(axis, fitted)
            if deck is None or deck.intersects(fixed) or not extent.covers(deck):
                continue
            links = tuple(
                _approach(walk.floor.route.line, link, flight)
                for link, flight in zip(links, fitted, strict=True)
            )
            if not all(link.is_simple for link in links):
                continue
            candidate = RiverWalk(
                walk, axis, outline, layer, material, mapped, fitted, links, deck
            )
            if any(
                not extent.covers(area.footprint) or area.footprint.intersects(water)
                for area in candidate.landings()
            ):
                continue
            assigned.add(axis)
            yield candidate
            break


def fit_river_walk(plan, junctions, water_level):
    bottom = []
    for flight in plan.flights:
        a, b = np.asarray(flight.coords)
        side = (b - a)[::-1] * [-1, 1] / flight.length
        edge = shapely.LineString(a + np.outer([-0.5, 0.5], side * WIDTH_M))
        patch = next((j.mesh for j in junctions if j.footprint.covers(edge)), None)
        if patch is None:
            return None
        seam = pavement_edge_profile(patch, surface_index(patch), edge)
        if seam is None:
            return None
        z = np.array(seam.coords)[:, 2]
        if np.ptp(z) > 0.005:
            return None
        bottom.append(z.max())
    if not np.isfinite(water_level):
        return None
    elevation = max(*bottom, water_level) + LANDING_CLEARANCE_M + DECK_DEPTH_M
    stairs = tuple(
        fit_stairway_with_rest(
            line,
            WIDTH_M,
            z,
            elevation,
            plan.material,
            rest_depth=LANDING_LENGTH_M,
            max_risers=RISERS_PER_FLIGHT,
        )
        for line, z in zip(plan.flights, bottom, strict=True)
    )
    if None in stairs or stairs[0].footprint.intersects(stairs[1].footprint):
        return None
    for stair in stairs:
        if stair.footprint.intersection(plan.deck).area > 1e-6:
            return None
    supports = walking_deck_supports(plan.axis, plan.deck, shapely.Polygon())
    if not supports:
        return None
    return PedestrianOverpass(
        plan.deck,
        elevation,
        plan.layer,
        plan.material,
        plan.axis,
        tuple(
            shapely.normalize(shapely.set_precision(line, 1e-6)) for line in plan.mapped
        ),
        stairs,
        shapely.Polygon(),
        supports,
        river_outline=plan.outline,
        river_approaches=plan.links,
    )


@dataclass(frozen=True)
class BankTurn:
    original: Stairway
    run: shapely.LineString
    link: shapely.LineString
    source: shapely.LineString
    exit: shapely.LineString
    width: float

    def landings(self):
        start, end = self.run.coords
        for a, b in ((start, end), (end, start)):
            direction = np.subtract(a, b) / self.run.length
            pad = shapely.LineString([a, a + direction * self.width / 2])
            yield LandingZone(pad.buffer(self.width / 2, cap_style="flat"), None)
        for approach in (self.link, self.exit):
            for leg in shapely.get_segments(approach):
                yield LandingZone(
                    leg.buffer(PASSAGE_WIDTH_M / 2, cap_style="flat"), leg
                )

    def fit(self, junctions):
        patch = next(
            (
                j.mesh
                for j in junctions
                if all(
                    j.footprint.covers(line)
                    for line in (self.run, self.link, self.exit)
                )
            ),
            None,
        )
        if patch is None:
            return None
        index = surface_index(patch)
        levels = []
        a, b = np.asarray(self.run.coords)
        side = (b - a)[::-1] * [-1, 1] / self.run.length
        for point in (a, b):
            edge = shapely.LineString(point + np.outer([-0.5, 0.5], side * self.width))
            profile = pavement_edge_profile(patch, index, edge)
            if profile is None:
                return None
            z = np.array(profile.coords)[:, 2]
            if np.ptp(z) > 0.005:
                return None
            levels.append(z.mean())
        # A crossing in plan alone does not justify moving an underpass.
        # Require a bank wall higher than a full riser at the retained end.
        far = next(p for p in self.original.ports if p.point == self.run.coords[-1])
        if levels[-1] - far.elevation <= 0.20:
            return None
        return fit_stairway(
            self.run,
            self.width,
            lambda _: np.array(levels),
            self.original.material,
            max_risers=GROUND_FLIGHT_LIMIT,
        )


def bank_turns(plans, stairs, transport, extent, blocked):
    """Keep a bank stair on the graded bank when its end crosses a deck stair."""
    banks, _, _ = _paths(transport, extent)
    footways = {
        shapely.normalize(part)
        for geom, tags in transport
        if tags.get("subclass") == "footway"
        for part in shapely.get_parts(geom)
    }
    for stair in stairs:
        a, b = stair.ports
        axis = shapely.LineString([a.point, b.point])
        width = shapely.LineString(a.edge).length
        if abs(stair.footprint.area - width * axis.length) > 1e-4:
            continue
        crossings = [
            flight for plan in plans for flight in plan.flights if flight.crosses(axis)
        ]
        if len(crossings) != 1:
            continue
        flight = crossings[0]
        near, far = sorted(
            stair.ports, key=lambda port: flight.distance(shapely.Point(port.point))
        )
        if len(banks[near.point]) != 1 or len(banks[far.point]) != 1:
            continue
        source = banks[near.point][0]
        if (
            shapely.normalize(source) not in footways
            or len(source.coords) != 2
            or not source.crosses(flight)
        ):
            continue
        # Turn along the outside of the guard. Leave a full level turn
        # before the first tread and retain the far contact on its axis.
        target = np.array(source.coords[-1])
        foot, head = np.asarray(flight.coords)
        normal = (head - foot)[::-1] * [-1, 1] / flight.length
        side = (target - foot) @ normal
        gap = (WIDTH_M + PASSAGE_WIDTH_M) / 2 + CORRIDOR_MARGIN_M
        if abs(side) < gap:
            continue
        direction = np.subtract(far.point, near.point) / axis.length
        rate = direction @ normal
        if abs(rate) < 1e-6:
            continue
        run = (np.copysign(gap, side) - (near.point - foot) @ normal) / rate
        if not 0 < run < axis.length - LANDING_LENGTH_M:
            continue
        turn = near.point + run * direction
        start = turn + LANDING_LENGTH_M * direction
        link = shapely.LineString([start, turn, target])
        if not link.is_simple or link.crosses(flight):
            continue
        # Keep the existing receiving walk through its first turn, limiting
        # the grade constraints to the same reach as the new connection.
        receiving = shapely.LineString(banks[far.point][0].coords[:3])
        if not receiving.length or not receiving.is_simple:
            continue
        exit_link = substring(receiving, 0, min(receiving.length, link.length))
        candidate = BankTurn(
            stair,
            shapely.LineString([start, far.point]),
            link,
            source,
            exit_link,
            width,
        )
        area = shapely.union_all(
            [zone.footprint for zone in candidate.landings()]
            + [candidate.run.buffer(width / 2, cap_style="flat")]
        )
        if (
            extent.covers(area)
            and not area.intersects(blocked)
            and area.distance(flight) > WIDTH_M / 2
        ):
            yield candidate
