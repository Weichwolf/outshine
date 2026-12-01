"""Join a reversible deck lane to separated directional bores."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from types import SimpleNamespace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.ground_surface import route_area, terrain_triangles

from .bridge_junctions import patch_mesh
from .deck_road_tunnels import (
    APPROACH_SLAB_DEPTH,
    ROAD_SOFFIT_CLEARANCE,
    SERVICE_BORE_WIDTH,
    DeckRoadTunnel,
    _follow_tunnel,
    _minimum_floor,
    _outgoing,
    _outgoing_direction,
    _slope,
    _tunnel_rows,
    draw_deck_road_tunnel,
)
from .passage_pavement import MAXIMUM_GRADE, GroundSections
from .rail_parameters import BALLAST_WIDTH
from .rail_tunnels import _context_terrain
from .road_grades import GRADE_LIMITS
from .road_tunnels import (
    GRADE_CHANGE_PER_M,
    LINING_DEPTH,
    MINIMUM_CLEARANCE,
    PREFERRED_CLEARANCE,
    fit_floor,
    prepare_tunnel,
    tunnel_surface,
    wall_panels,
)
from .surface import _sorted_boundary, close_surface
from .viaduct_excavation import viaduct_excavation

CONTACT_TOLERANCE = 2e-6


@dataclass(frozen=True, slots=True)
class DeckRoadFork:
    parent: int
    footprint: shapely.Polygon
    deck_cut: shapely.Geometry
    deck_pavement: shapely.Geometry
    openings: shapely.Geometry
    floor: Mesh
    slab: Mesh
    walls: np.ndarray
    arms: tuple[DeckRoadTunnel, DeckRoadTunnel]


@dataclass(frozen=True, slots=True)
class ForkSite:
    extent: shapely.Geometry
    occupied: shapely.Geometry
    protected: shapely.Geometry
    roads: shapely.Geometry
    water: shapely.Geometry
    vertices: np.ndarray
    quads: np.ndarray
    height: Callable[[np.ndarray], np.ndarray]
    support_floors: tuple
    approach_grade: float


def _directional_bores(point, kind, tunnels, ground):
    arms = tunnels[point, kind]
    if len(arms) != 2:
        return ()
    ways = {}
    for line, tags in arms:
        direction = _outgoing_direction(line, _outgoing(line, point), tags)
        if len(direction) != 1:
            return ()
        (sign,) = direction
        course = _follow_tunnel(tunnels, ground, point, kind, direction, first=line)
        if course is None or sign in ways:
            return ()
        ways[sign] = course
    return ways[-1], ways[1]


def _fork_edges(trunk, lanes, width):
    rings = [route_area(axis, width) for axis, _, _ in lanes]
    overlap = rings[0].intersection(rings[1])
    if overlap.is_empty:
        return None
    corners = shapely.points(shapely.get_coordinates(overlap))
    lengths = [
        float(shapely.line_locate_point(axis, corners).max()) + width
        for axis, _, _ in lanes
    ]
    if any(
        run + 4 * width >= arm[0].length
        for run, arm in zip(lengths, lanes, strict=True)
    ):
        return None
    legs = [substring(arm[0], 0, run) for run, arm in zip(lengths, lanes, strict=True)]
    tails = [
        (substring(axis, run, axis.length), ground)
        for (axis, ground, _), run in zip(lanes, lengths, strict=True)
    ]
    root = route_area(trunk, width)
    fork = shapely.union_all([root, *(route_area(line, width) for line in legs)])
    if fork.geom_type != "Polygon" or not fork.is_valid:
        return None
    return fork, tuple(tails)


def _connector_height(deck, trunk, grade):
    start, *_, end = np.asarray(trunk.coords)
    forward = end - start
    forward /= np.linalg.norm(forward)
    initial = deck.surface_gradient(start)
    initial_grade = initial @ forward
    crossfall = initial - initial_grade * forward
    level = deck.height(start)
    transition = max(0.01, abs(grade - initial_grade) / (GRADE_CHANGE_PER_M * 0.8))

    def heights(xy):
        offset = xy - start
        along = offset @ forward
        ease = np.clip(along, 0, transition)
        z = initial_grade * ease + (grade - initial_grade) * ease**2 / (2 * transition)
        return level + z + grade * (along - ease) + offset @ crossfall

    return heights, forward


def _checked_arm(axis, lead, heights, grade, width, site, obstacles, receiving_width):
    reach = min(
        lead.length - width,
        2 * (PREFERRED_CLEARANCE + LINING_DEPTH) / MAXIMUM_GRADE + 24,
    )
    if reach < width:
        return None
    trial = substring(lead, 0, reach)
    room = shapely.LineString([*axis.coords, *trial.coords[1:]]).buffer(2 * width)
    xy, quads, base = _context_terrain(room, site.vertices, site.height)
    if not np.isfinite(xy).all():
        return None
    faces = terrain_triangles(quads)
    terrain = shapely.STRtree(shapely.polygons(xy[faces, :2]))
    ground = GroundSections(xy, quads, base, ())
    protected = site.protected.difference(
        route_area(lead, receiving_width).buffer(CONTACT_TOLERANCE)
    )
    preferred = (MAXIMUM_GRADE + site.approach_grade) / 2
    for ramp_grade in np.linspace(preferred, site.approach_grade, 3):
        for fraction in (0.4, 0.55, 0.7, 0.85, 1.0):
            apron = substring(lead, 0, reach * fraction)
            course = shapely.LineString([*axis.coords, *apron.coords[1:]])
            end_grade = _slope(base, course, 2.0)
            if abs(end_grade) > ramp_grade:
                continue
            for delay in (0.2, 0.4, 0.6):
                section = prepare_tunnel(
                    course,
                    width,
                    (axis.length * delay, axis.length),
                    room.envelope,
                    protected,
                    obstacles,
                    terrain,
                    ground,
                    base,
                    (xy, faces),
                    start_height=heights,
                )
                if section is None:
                    continue
                coverable = section.station[1:] <= axis.length + CONTACT_TOLERANCE
                if not coverable[section.required].all():
                    continue
                prior = section.pavement.prior.copy()
                first, last = np.flatnonzero(section.required)[[0, -1]]
                prior[first : last + 2] -= PREFERRED_CLEARANCE + LINING_DEPTH
                section = replace(
                    section,
                    coverable=coverable,
                    pavement=replace(section.pavement, prior=prior),
                )
                profile = np.where(
                    section.station[:-1] >= axis.length, ramp_grade, MAXIMUM_GRADE
                )
                fit = fit_floor(
                    section,
                    (grade, end_grade),
                    (xy, faces),
                    None,
                    (MINIMUM_CLEARANCE, PREFERRED_CLEARANCE),
                    grade=profile,
                    floor_minima=tuple(_minimum_floor(section, site.support_floors)),
                )
                if (
                    fit is not None
                    and (bore := tunnel_surface(section, *fit[:2])) is not None
                ):
                    return bore
    return None


def _shared_mesh(area, trunk, floor_height, tails, earth, road_area, above):
    floor = patch_mesh(area, floor_height, np.zeros(2), 2.0)
    if not len(floor.triangles):
        return None
    if not road_area.is_empty:
        pts, deck_faces, ground_faces = surface_overlay(floor, earth, road_area)
        clearance = face_height(floor, deck_faces, pts) - face_height(
            earth, ground_faces, pts
        )
        if (
            clearance.min(initial=np.inf)
            < ROAD_SOFFIT_CLEARANCE + APPROACH_SLAB_DEPTH - CONTACT_TOLERANCE
        ):
            return None
    under = shapely.intersects_xy(above.footprint, *floor.vertices[:, :2].T)
    if np.any(
        above.soffit(floor.vertices[under, :2]) - floor.vertices[under, 2]
        < PREFERRED_CLEARANCE + 0.15
    ):
        return None
    mouths = [
        shapely.Point(trunk.coords[0]),
        *(shapely.Point(leg.coords[0]) for leg, _ in tails),
    ]
    walls = floor.vertices[_sorted_boundary(floor.triangles)]
    positions = shapely.linestrings(walls[:, :, :2])
    at_links = shapely.union_all(shapely.buffer(mouths, SERVICE_BORE_WIDTH * 0.55))
    closed = ~shapely.intersects(positions, at_links)
    return floor, close_surface(floor, APPROACH_SLAB_DEPTH), walls[closed]


def _fit_fork(deck, above, trunk, lanes, site):
    width = SERVICE_BORE_WIDTH
    layout = _fork_edges(trunk, lanes, width)
    if layout is None:
        return None
    area, tails = layout
    if area.intersection(site.occupied).area > CONTACT_TOLERANCE:
        return None
    cells = terrain_triangles(site.quads)
    earth = Mesh(site.vertices, cells)
    under = site.roads.intersection(deck.footprint)
    if (
        area.intersection(
            site.protected.difference(under.buffer(CONTACT_TOLERANCE))
        ).area
        > CONTACT_TOLERANCE
    ):
        return None
    for grade in (-0.075, -0.07, -0.065):
        elevations, forward = _connector_height(deck, trunk, grade)
        assembly = _shared_mesh(area, trunk, elevations, tails, earth, under, above)
        if assembly is None:
            continue
        floor, slab, walls = assembly
        placed = []
        reserved = site.occupied
        for (axis, lead), (_, _, receiving) in zip(tails, lanes, strict=True):
            norm = np.diff(np.asarray(axis.coords)[:2], axis=0)[0]
            norm /= np.linalg.norm(norm)
            bore = _checked_arm(
                axis,
                lead,
                elevations,
                float(grade * (norm @ forward)),
                width,
                site,
                reserved,
                receiving,
            )
            if bore is None or bore.footprint.intersection(area).area > 1e-3:
                break
            placed.append(
                DeckRoadTunnel(bore, id(deck), shapely.Polygon(), shapely.Polygon(), 0)
            )
            reserved = reserved.union(bore.footprint)
        if len(placed) != 2:
            continue
        surface = SimpleNamespace(footprint=area, height=elevations)
        cut = viaduct_excavation(surface, site.vertices, cells, site.extent, site.water)
        return DeckRoadFork(
            id(deck),
            area,
            area.intersection(deck.footprint),
            shapely.Polygon(),
            shapely.union_all([cut, *(arm.bore.openings for arm in placed)]),
            floor,
            slab,
            walls,
            tuple(placed),
        )
    return None


def plan_deck_road_forks(
    features,
    decks,
    extent,
    structures,
    roads,
    water,
    vertices,
    quads,
    height,
    rail_tunnels,
    road_tunnels,
    *,
    obstacles=(),
):
    parents = [
        deck for deck in decks if deck.stack_spacing == 0 and deck.prescribed_profile
    ]
    if not parents:
        return ()
    uppers = {deck.footprint: deck for deck in decks if deck.stack_spacing}
    tunnels, ground = _tunnel_rows(features)
    if not tunnels:
        return ()
    roads = shapely.union_all(roads)
    protected = shapely.union_all([roads, *structures])
    occupied = shapely.union_all(
        [
            water,
            *(item.bore.footprint for item in road_tunnels),
            *(rail.bore.openings for rail in rail_tunnels),
            *obstacles,
        ]
    )
    support_floors = [
        (
            Mesh(rail.bore.points.reshape(-1, 3), rail.bore.faces),
            rail.bore.footprint.difference(rail.bore.openings),
            rail.bore.clearance + LINING_DEPTH,
        )
        for rail in rail_tunnels
    ]
    output = []
    for deck in parents:
        above = uppers.get(deck.footprint)
        if above is None:
            continue
        stations = shapely.union_all([area for _, area in deck.supports or ()])
        rails = shapely.union_all(
            [route_area(track.axis, BALLAST_WIDTH) for track in deck.tracks]
        )
        for name, axis, tags in features:
            if (
                name != "transportation"
                or id(axis) not in deck.carriageways
                or tags.get("oneway") != "reversible"
                or tags.get("motor_vehicle") != "private"
            ):
                continue
            for point in (axis.coords[0], axis.coords[-1]):
                if not extent.covers(shapely.Point(point)):
                    continue
                arms = _directional_bores(point, tags["class"], tunnels, ground)
                if not arms or any(
                    width is None or width < SERVICE_BORE_WIDTH for _, _, width in arms
                ):
                    continue
                trunk = _outgoing(axis, point).reverse()
                site = ForkSite(
                    extent=extent,
                    occupied=shapely.union_all([occupied, stations, rails]),
                    protected=protected,
                    roads=roads,
                    water=water,
                    vertices=vertices,
                    quads=quads,
                    height=height,
                    support_floors=tuple(support_floors),
                    approach_grade=GRADE_LIMITS[tags["class"]],
                )
                fork = _fit_fork(deck, above, trunk, arms, site)
                if fork is not None:
                    output.append(fork)
                    occupied = shapely.union_all(
                        [
                            occupied,
                            fork.footprint,
                            *(arm.bore.footprint for arm in fork.arms),
                        ]
                    )
    return tuple(output)


def draw_deck_road_fork(meshes, fork, height, extent):
    def add(material, vertices, faces):
        local, selected = crop_triangles(vertices, np.asarray(faces), extent.bounds)
        if len(selected):
            meshes.add(material, local, selected)

    faces = len(fork.floor.triangles)
    add("road", fork.slab.vertices, fork.slab.triangles[:faces])
    add("bridge deck", fork.slab.vertices, fork.slab.triangles[faces:])
    top = fork.walls.copy()
    top[:, :, 2] = np.maximum(
        top[:, :, 2], height(top[:, :, :2].reshape(-1, 2)).reshape(-1, 2)
    )
    wall_panels(SimpleNamespace(add=add), fork.walls, top)
    for arm in fork.arms:
        draw_deck_road_tunnel(meshes, arm, height, extent)
