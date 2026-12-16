"""Route a shared cycle path around the end of a stair-served bank deck."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
import shapely

from outshine.terrain.ground_surface import (
    GroundRouteReplacement,
    at_grade_width,
    ground_route_source,
    path_material,
)

from .bridge_junctions import LandingZone
from .pedestrian_overpasses import CORRIDOR_MARGIN_M, WIDTH_M
from .route_class import NON_PUBLIC

if TYPE_CHECKING:
    from .bank_drains import BankDrain
    from .bridge_passages import Passage
    from .river_walks import BankTurn
    from .road_tunnels import TerrainTunnel
    from .tunnel_lighting import TunnelLuminaire

RIDER_WIDTH_M = 1.0


@dataclass(frozen=True)
class BankCycleway:
    turn: "BankTurn"
    replacement: GroundRouteReplacement
    approach: shapely.LineString
    bypass: shapely.LineString
    through: shapely.LineString
    material: str
    width: float
    bank: GroundRouteReplacement
    passage: "Passage | None" = None
    walk: shapely.LineString | None = None
    walk_claim: GroundRouteReplacement | None = None
    continuations: tuple[tuple[str, shapely.LineString], ...] = ()
    side_walks: tuple[shapely.LineString, ...] = ()
    constrained_walks: tuple[shapely.LineString, ...] = ()
    bore: "TerrainTunnel | None" = None
    bore_faces: slice | np.ndarray | None = None
    drains: tuple["BankDrain", ...] = ()
    bore_claim: GroundRouteReplacement | None = None
    luminaires: tuple["TunnelLuminaire", ...] = ()

    def extended_routes(self):
        """Follow the original paths beyond both replacement contacts."""
        tails = dict(self.continuations)

        def beyond(key):
            return list(tails[key].coords)[1:] if key in tails else []

        incoming, outgoing = beyond("approach"), beyond("bypass")
        yield (
            "through",
            shapely.LineString([*incoming[::-1], *self.through.coords, *outgoing]),
        )
        yield "approach", shapely.LineString([*self.approach.coords, *incoming])
        yield "bypass", shapely.LineString([*self.bypass.coords, *outgoing])
        if self.walk is not None:
            yield (
                "walk",
                shapely.LineString(
                    [*self.approach.coords, *self.walk.coords[1:], *beyond("walk")]
                ),
            )

    def rider_strip(self):
        """Reserve the through route including its continuation at each end."""
        return dict(self.extended_routes())["through"].buffer(RIDER_WIDTH_M / 2)

    def shoulder_width(self, section_width):
        """Signed space on each side of the reserved rider strip."""
        return (section_width - RIDER_WIDTH_M) / 2

    def claims(self):
        yield self.replacement
        if self.bore_claim is not None:
            yield self.bore_claim
        if self.passage is not None:
            yield self.bank
        if self.walk_claim is not None:
            yield self.walk_claim

    def landings(self):
        for line in (self.approach, self.bypass, self.through):
            for leg in shapely.get_segments(line):
                yield LandingZone(
                    leg.buffer(self.width / 2, cap_style="flat"), leg, carry=True
                )


def _normal(a, b, ra, rb, sign):
    """Outward normal of the common external tangent of two circles."""
    delta = b - a
    length = np.linalg.norm(delta)
    if length <= abs(ra - rb):
        return None
    unit = delta / length
    cosine = (ra - rb) / length
    return unit * cosine + unit[::-1] * [1, -1] * sign * np.sqrt(1 - cosine**2)


def _arc(center, radius, start, stop, sign):
    a, b = [np.arctan2(*v[::-1]) for v in (start, stop)]
    sweep = sign * (b - a) % (2 * np.pi)
    if not 1e-6 < sweep < np.pi:
        return None
    angles = a + sign * np.linspace(0, sweep, int(np.ceil(sweep * radius / 0.5)) + 1)
    return center + radius * np.column_stack((np.cos(angles), np.sin(angles)))


def _courses(incoming, outgoing, foot, portal, width):
    # Round both ends. A tangent between the two arcs also receives the
    # through movement so riders need not reverse at the stair connection.
    node, end = np.asarray(outgoing.coords)
    back = np.asarray(incoming.coords[-1])
    direction = (node - back) / incoming.length
    sign = np.sign((node - foot) @ ((portal - foot)[::-1] * [-1, 1]))
    r = width + CORRIDOR_MARGIN_M
    s = r + 2 * CORRIDOR_MARGIN_M
    first = _normal(node, foot, 0, r, sign)
    middle = _normal(foot, portal, r, s, sign)
    last = _normal(portal, end, s, 0, sign)
    if not sign or first is None or middle is None or last is None:
        return
    entry = _arc(foot, r, first, middle, sign)
    exit_arc = _arc(portal, s, middle, last, sign)
    if entry is None or exit_arc is None:
        return
    merge = (entry[-1] + exit_arc[0]) / 2
    tangent = exit_arc[0] - entry[-1]
    tangent /= np.linalg.norm(tangent)
    basis = np.column_stack((direction, tangent))
    if abs(np.linalg.det(basis)) < 1e-6:
        return
    distance, trim = np.linalg.solve(basis, merge - back)
    if not 0 < trim < distance < incoming.length:
        return
    start = back + (distance - trim) * direction
    bisector = tangent - direction
    center = start + trim * (direction + bisector / (1 - direction @ tangent))
    radius = np.linalg.norm(start - center)
    if radius < width:
        return
    bend = _arc(
        center, radius, start - center, merge - center, np.sign(np.linalg.det(basis))
    )
    if bend is None:
        return
    tail = [merge, *exit_arc, end]
    return shapely.LineString([node, *entry, *tail]), shapely.LineString(
        [back, *bend[:-1], *tail]
    )


def bank_cycleways(plans, turns, transport, extent, blocked):
    for turn in turns:
        node = turn.link.coords[-1]
        paths = []
        for geom, tags in transport:
            if (
                tags.get("class") != "path"
                or tags.get("bicycle") != "designated"
                or tags.get("access") in NON_PUBLIC
                or tags.get("brunnel")
                or tags.get("indoor")
                or tags.get("level")
                or not at_grade_width(tags)
            ):
                continue
            for part in shapely.get_parts(geom):
                if part.geom_type != "LineString" or not part.length:
                    continue
                part = shapely.remove_repeated_points(part)
                if part.coords[-1] == node:
                    part = part.reverse()
                if part.coords[0] == node:
                    paths.append(
                        (
                            shapely.LineString(part.coords[:2]),
                            ground_route_source(part, tags),
                            tags,
                            part,
                        )
                    )
        if len(paths) != 2:
            continue
        for plan in plans:
            for flight, link in zip(plan.flights, plan.links, strict=True):
                for (source, key, tags, _), (incoming, bank_key, _, axis) in (
                    paths,
                    paths[::-1],
                ):
                    if (
                        not turn.source.crosses(flight)
                        or not source.crosses(flight)
                        or incoming.intersects(flight)
                    ):
                        continue
                    width = at_grade_width(tags)
                    if width < RIDER_WIDTH_M:
                        continue
                    courses = _courses(
                        incoming,
                        source,
                        np.asarray(flight.coords[0]),
                        np.asarray(link.coords[0]),
                        width,
                    )
                    if not courses:
                        continue
                    bypass, through = courses
                    fixed = shapely.union_all(
                        [
                            blocked,
                            turn.run.buffer(turn.width / 2, cap_style="flat"),
                            flight.buffer(WIDTH_M / 2, cap_style="flat"),
                            plan.covered.floor.footprint,
                        ]
                    )
                    if all(
                        line.is_simple
                        and extent.covers(line)
                        and line.distance(fixed) > RIDER_WIDTH_M / 2 + CORRIDOR_MARGIN_M
                        for line in (incoming, bypass, through)
                    ):
                        yield BankCycleway(
                            turn,
                            GroundRouteReplacement(key, source),
                            incoming,
                            bypass,
                            through,
                            path_material(tags),
                            width,
                            GroundRouteReplacement(bank_key, axis),
                        )
