"""Fit a mapped rail bore from an emitted bridge deck to a buried continuation."""

from collections import Counter
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import terrain_triangles

from .elevated_rail import ElevatedRailDeck
from .passage_pavement import GroundSections
from .rail_approaches import MAXIMUM_GRADE_CHANGE
from .rail_approaches import RAIL_CONTACT_TOLERANCE_M as CONTACT_TOLERANCE_M
from .rail_gallery import fit_rail_gallery
from .rail_hardware import RailRecipe, build_rail_hardware
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH, MAXIMUM_RAIL_GRADE
from .rail_routes import rail_course_topology
from .rail_tunnels import (
    AREA_TOLERANCE_M2,
    RAIL_APPROACH_REACH_M,
    RAIL_BORE_CLEARANCE_M,
    RAIL_BORE_WIDTH_M,
    RailTunnel,
    _context_terrain,
    _deck_aligned_approach,
    _track_hardware,
)
from .road_tunnels import LINING_DEPTH, fit_floor, prepare_tunnel, tunnel_surface
from .route_tiles import geography, opposing_spokes
from .viaduct_excavation import viaduct_excavation
from .viaduct_tracks import _track_parts

DECK_TUNNEL_REACH_M = RAIL_APPROACH_REACH_M + 8 * RAIL_BORE_WIDTH_M


@dataclass(frozen=True, slots=True)
class RailDeckPort:
    track: RailRecipe
    point: np.ndarray
    tangent: np.ndarray
    elevation: float
    grade: float
    owner: int | None = None
    crossfall: float = 0.0
    seat_offset_m: float = 0.0


@dataclass(frozen=True, slots=True)
class DeckPortalSite:
    faces: np.ndarray
    water: shapely.Geometry
    protected: shapely.Geometry
    locked: frozenset[int] = frozenset()
    gallery_bases: dict[shapely.Polygon, float] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DeckTunnelPlan:
    tunnels: tuple[RailTunnel, ...]
    revisions: dict[int, tuple[ElevatedRailDeck, shapely.Geometry]]


def _traced_axis(join, links, continues, terminals):
    first = join.tunnel
    incoming = {peer for peer in links[first] if peer.point == join.tunnel_next}
    if len(incoming) != 1:
        return ()
    nodes = [first, incoming.pop()]
    visited = set(nodes)
    while nodes[-1] not in terminals and nodes[-1].cut is None:
        before, node = nodes[-2:]
        ahead = {
            other
            for other in links[node] - {before}
            if opposing_spokes(node.point, before.point, other.point)
        }
        choice = ahead.intersection(continues.get((before, node), ())) or ahead
        if len(choice) != 1 or (following := choice.pop()) in visited:
            break
        nodes.append(following)
        visited.add(following)
    return nodes


def _direct_tunnel_axes(graph, project):
    joins = {joint.tunnel: joint for joint in graph.rail_tunnel_joints}
    surfaced = {portal.structure for portal in graph.portals}
    paths = [path for path in graph.paths if path.attributes.domain[2] == "tunnel"]
    links, continues = rail_course_topology(paths)
    terminals = set(joins) | surfaced
    paired = set()
    for first, join in joins.items():
        if first in paired:
            continue
        nodes = _traced_axis(join, links, continues, terminals)
        if not nodes or nodes[-1] in surfaced:
            continue
        other = joins.get(nodes[-1])
        if other is not None:
            back = _traced_axis(other, links, continues, terminals)
            if nodes != back[::-1]:
                continue
            paired.add(nodes[-1])
        points = project(*np.asarray([geography(node.point) for node in nodes]).T)
        line = shapely.LineString(points)
        if line.is_simple and line.length >= 4 * RAIL_BORE_WIDTH_M:
            yield join, other, line


def _track_terminal(axis, mapped, expected):
    points = np.asarray(axis.coords)
    end = np.argmin(np.linalg.norm(points[[0, -1]] - mapped, axis=1))
    tip, next_point = points[:2] if end == 0 else points[:-3:-1]
    inward = next_point - tip
    inward /= np.linalg.norm(inward)
    if (
        np.linalg.norm(tip - mapped) <= BALLAST_WIDTH / 8
        and np.linalg.norm(inward - expected) * BALLAST_WIDTH <= CONTACT_TOLERANCE_M
    ):
        return tip, -inward
    return None


def _outlined_ports(join, mapped, observed, decks, extent):
    for deck in decks:
        occupied = shapely.union_all(
            [deck.lane_space, *(area for _, area in deck.walks)]
        )
        for track in deck.tracks:
            terminal = _track_terminal(track.axis, mapped, observed)
            if terminal is None:
                continue
            point, tangent = terminal
            if track.terminal_layer(point, deck.outline_layer) != join.bridge.domain[1]:
                continue
            for bed, hardware, stations in _track_parts(track, deck, extent, occupied):
                if not bed.dwithin(shapely.Point(point), CONTACT_TOLERANCE_M):
                    continue
                if deck.deck_grade is None:
                    normal = hardware.plane_frame[:, 2]
                    origin = hardware.plane_origin
                    gradient = -normal[:2] / normal[2]
                    elevation = float(origin[2] + (point - origin[:2]) @ gradient)
                else:
                    gradient = deck.surface_gradient(point)
                    elevation = float(deck.height(point) + BALLAST_DEPTH)
                if (
                    abs(elevation - deck.height(point) - BALLAST_DEPTH)
                    <= CONTACT_TOLERANCE_M
                ):
                    ends = stations[[0, -1]] - point
                    delta = ends[np.linalg.norm(ends, axis=1).argmin()]
                    yield RailDeckPort(
                        track.recipe,
                        point,
                        tangent,
                        elevation,
                        float(tangent @ gradient),
                        owner=id(deck),
                        crossfall=float(tangent[::-1] @ (gradient * [-1, 1])),
                        seat_offset_m=float(delta @ tangent),
                    )


def _elevated_ports(join, mapped, observed, decks):
    level = join.bridge.domain[1]
    physical = shapely.Point(mapped)
    for deck in decks:
        if deck.mode != join.bridge.domain[0] or not any(
            layer == level and area.dwithin(physical, CONTACT_TOLERANCE_M)
            for layer, area in deck.layer_footprints
        ):
            continue
        for track in deck.tracks:
            terminal = _track_terminal(track, mapped, observed)
            if terminal is None:
                continue
            point, tangent = terminal
            recipe = deck.track_recipe(track)
            elevation = deck.elevation + BALLAST_DEPTH
            hardware, _ = build_rail_hardware(
                np.asarray(track.coords), elevation, recipe
            )
            if hardware is not None:
                yield RailDeckPort(recipe, point, tangent, elevation, 0.0, id(deck))


def _direct_deck_port(join, line, decks, elevated, extent, project):
    if join is None or not extent.covers(shapely.Point(line.coords[0])):
        return None
    expected = project(*np.asarray([geography(join.bridge_next)]).T)[0]
    mapped = np.asarray(line.coords[0])
    observed = expected - mapped
    observed /= np.linalg.norm(observed)
    contacts = [
        *_outlined_ports(join, mapped, observed, decks, extent),
        *_elevated_ports(join, mapped, observed, elevated),
    ]
    return contacts[0] if len(contacts) == 1 else None


def _deck_bore_layout(axis, first, last):
    mapped = np.asarray(axis.coords)
    mapped[0] = first.point
    if last is not None:
        mapped[-1] = last.point
    route = shapely.LineString(mapped)
    if last is None:
        route = substring(route, 0, DECK_TUNNEL_REACH_M)
    elif (route := _deck_aligned_approach(route, -last.tangent)) is None:
        return None
    smoothed = _deck_aligned_approach(shapely.reverse(route), -first.tangent)
    return None if smoothed is None else shapely.reverse(smoothed)


def _fit_bore_floor(section, terrain, first, last, terminal_minima):
    prior = section.pavement.prior.copy()
    covered = np.flatnonzero(section.required)
    prior[covered[0] : covered[-1] + 2] -= RAIL_BORE_CLEARANCE_M + LINING_DEPTH
    prior[0] = first.elevation
    if last is not None:
        prior[-1] = last.elevation
    section = replace(section, pavement=replace(section.pavement, prior=prior))
    trials = [(None, None)]
    if any(minimum is not None for minimum in terminal_minima):
        trials.append(terminal_minima)
    for minima in trials:
        fit = fit_floor(
            section,
            (first.grade, None if last is None else -last.grade),
            terrain,
            None,
            (RAIL_BORE_CLEARANCE_M, RAIL_BORE_CLEARANCE_M),
            grade=MAXIMUM_RAIL_GRADE,
            grade_change=MAXIMUM_GRADE_CHANGE,
            terminal_minima=minima,
        )
        if fit is not None:
            return tunnel_surface(section, *fit[:2])
    return None


def _fit_covered_suffix(section, terrain, first, terminal_minima):
    fallback = _fit_bore_floor(section, terrain, first, None, terminal_minima)
    if fallback is None:
        return None
    lo = int(np.flatnonzero(section.coverable)[0])
    hi = fallback.covered[0]
    panels = np.arange(len(section.cells))
    for _ in range(5):
        if lo >= hi:
            break
        middle = (lo + hi) // 2
        earlier = replace(section, required=section.required | (panels >= middle))
        bore = _fit_bore_floor(earlier, terrain, first, None, terminal_minima)
        if bore is None:
            lo = middle + 1
        else:
            fallback = bore
            hi = bore.covered[0]
    return fallback


def _fit_deck_bore(
    route,
    first,
    last,
    protected,
    occupied,
    vertices,
    outside_height,
    *,
    terminal_minima=(None, None),
):
    width = RAIL_BORE_WIDTH_M
    corridor = route.buffer(width, cap_style="square", join_style="mitre")
    ground, quads, height = _context_terrain(corridor, vertices, outside_height)
    if not np.isfinite(ground).all():
        return None
    faces = terrain_triangles(quads)
    terrain = shapely.STRtree(shapely.polygons(ground[faces, :2]))

    def section(require_midpoint_cover):
        return prepare_tunnel(
            route,
            width,
            (2 * width, route.length - 2 * width if last is not None else route.length),
            corridor.envelope,
            protected,
            occupied,
            terrain,
            GroundSections(ground, quads, height, ()),
            height,
            (ground, faces),
            rail_floor=True,
            approach_width=BALLAST_WIDTH,
            buried_end=last is None,
            require_midpoint_cover=require_midpoint_cover,
        )

    normal = section(True)
    if normal is None:
        return None
    lattice = ground, faces
    bore = _fit_bore_floor(normal, lattice, first, last, terminal_minima)
    if bore is None and last is None and (deferred := section(False)) is not None:
        bore = _fit_covered_suffix(deferred, lattice, first, terminal_minima)
    if bore is None or bore.openings.intersection(protected).area > AREA_TOLERANCE_M2:
        return None
    hardware = _track_hardware(bore, first.track)
    return (
        None
        if hardware is None
        else RailTunnel(replace(bore, buried_end=last is None), hardware, frozenset())
    )


def _deck_revisions(ends, tunnel, adjustable, site, vertices, extent):
    revisions = {}
    for port, station in zip(ends, (0, -1), strict=True):
        if port is None or port.owner not in adjustable:
            continue
        running_bed = float(tunnel.bore.points[station, 0, 2])
        if abs(port.elevation - running_bed) <= 1e-7:
            continue
        deck = replace(adjustable[port.owner], elevation=running_bed - BALLAST_DEPTH)
        cut = viaduct_excavation(deck, vertices, site.faces, extent, site.water)
        cap = shapely.Point(port.point)
        if cut.intersection(site.protected).area > AREA_TOLERANCE_M2 or any(
            not piece.dwithin(cap, CONTACT_TOLERANCE_M)
            for piece in shapely.get_parts(cut)
            if piece.area > AREA_TOLERANCE_M2
        ):
            return None
        revisions[port.owner] = deck, cut
    return revisions


def plan_deck_tunnels(
    graph,
    project,
    decks,
    extent,
    protected,
    occupied,
    vertices,
    height,
    *,
    elevated_decks=(),
    site=None,
):
    protected = shapely.union_all(protected)
    occupied = shapely.union_all(occupied)
    courses = []
    for join, opposite, axis in _direct_tunnel_axes(graph, project):
        reverse = shapely.reverse(axis)
        first = _direct_deck_port(join, axis, decks, elevated_decks, extent, project)
        last = _direct_deck_port(
            opposite, reverse, decks, elevated_decks, extent, project
        )
        courses.append(
            (axis, reverse, first, last, opposite is not None, join.bridge.domain[0])
        )
    counts = Counter(
        port.owner
        for _, _, first, last, _, _ in courses
        for port in (first, last)
        if port is not None
    )
    adjustable = {
        id(deck): deck
        for deck in elevated_decks
        if site is not None
        and id(deck) not in site.locked
        and counts[id(deck)] == 1
        and deck.minimum_elevation is not None
        and deck.minimum_elevation < deck.elevation
    }
    tunnels, revisions = [], {}
    for axis, reverse, first, last, has_opposite, mode in courses:
        if (
            site is not None
            and site.gallery_bases
            and mode == "light_rail"
            and first is not None
            and last is not None
        ):
            gallery = fit_rail_gallery(
                axis, first, last, site.gallery_bases, occupied, extent
            )
            if gallery is not None:
                tunnels.append(gallery)
                occupied = occupied.union(gallery.bore.footprint)
                continue
        if not has_opposite:
            attempts = [(axis, first, None)]
        else:
            reach = min((axis.length - RAIL_BORE_WIDTH_M) / 2, DECK_TUNNEL_REACH_M)
            attempts = [
                (substring(line, 0, reach), start, None)
                for line, start in ((axis, first), (reverse, last))
                if start is not None and reach >= 4 * RAIL_BORE_WIDTH_M
            ]
        if first is not None and last is not None and first.track == last.track:
            attempts.insert(0, (axis, first, last))
        for centreline, start, end in attempts:
            if (
                start is None
                or (route := _deck_bore_layout(centreline, start, end)) is None
            ):
                continue
            tunnel = _fit_deck_bore(
                route,
                start,
                end,
                protected,
                occupied,
                vertices,
                height,
                terminal_minima=tuple(
                    adjustable[port.owner].minimum_elevation + BALLAST_DEPTH
                    if port is not None and port.owner in adjustable
                    else None
                    for port in (start, end)
                ),
            )
            if tunnel is None:
                continue
            changed = _deck_revisions(
                (start, end), tunnel, adjustable, site, vertices, extent
            )
            if changed is None:
                continue
            revisions.update(changed)
            occupied = occupied.union(tunnel.bore.footprint)
            bore = tunnel.bore
            tunnels.append(
                replace(
                    tunnel,
                    bore=replace(
                        bore,
                        openings=bore.openings.intersection(extent),
                        footprint=bore.footprint.intersection(extent),
                    ),
                    clip_bounds=extent.bounds,
                )
            )
            if end is not None:
                break
    return DeckTunnelPlan(tuple(tunnels), revisions)
