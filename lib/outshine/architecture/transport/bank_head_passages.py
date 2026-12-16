"""Continue a bank path through the dry abutment of a low crossing."""

from dataclasses import replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.ground_surface import (
    PASSAGE_WIDTH_M,
    at_grade_width,
    ground_route_source,
)
from outshine.terrain.wall_ground import WallGround

from .bank_cycle_passages import _continuation, _fit_paths, _refine_corridor
from .bank_cycleways import RIDER_WIDTH_M
from .bridge_passages import CLEARANCE_M, transverse_contacts, water_clearance
from .grade_constraints import LANDING_CROSSFALL
from .passage_pavement import MAXIMUM_GRADE, PROFILE_REACH_M, GroundSections
from .road_tunnels import (
    LINING_DEPTH,
    draw_terrain_tunnel,
    fit_floor,
    prepare_tunnel,
    tunnel_surface,
)
from .stair_landings import LandingPiece
from .stairs import GROUND_FLIGHT_LIMIT, fit_stairway
from .tunnel_guards import RETAINING_GUARD_DROP_M, draw_tunnel_approach_guards
from .tunnel_lighting import draw_tunnel_luminaires, pedestrian_luminaires


class _BankGround(GroundSections):
    """Sample seams on the final bank triangulation, including fitted paths."""

    def __init__(self, vertices, faces):
        triangles = vertices[faces]
        self.surface = WallGround.from_triangles(triangles)
        self.terrain = self.surface.heights
        self.patches = ()
        self.cells = shapely.STRtree(shapely.polygons(triangles[:, :, :2]))
        self.edges = shapely.STRtree(shapely.boundary(self.cells.geometries))


def _floor(section, lattice, water_floor):
    # Match the two full ground seams. Let the solver choose the terminal
    # slopes within the same face grade and curvature bounds as the bore.
    pavement = section.pavement
    pins = [([i], np.ones(1), pavement.prior[i]) for i in (0, len(section.station) - 1)]
    minimum = water_floor - pavement.offset_bounds()[0]
    lower = [([i], np.ones(1), z) for i, z in enumerate(minimum)]
    # Leave space for the recessed ceiling lights and their mounts.
    clearance = CLEARANCE_M + 0.08
    fit = fit_floor(
        section,
        None,
        lattice,
        None,
        (clearance, clearance),
        floor_minima=lower + pins,
        floor_maxima=pins,
    )
    if fit is None:
        return None
    bore = tunnel_surface(section, *fit[:2])
    if bore is None:
        return None
    # Between the two ramp lows, prefer a single crest over additional
    # buried inlets. Minimize the sum of absolute changes to fitted rows.
    z = fit[0]
    lows = np.flatnonzero((np.diff(z)[:-1] < 0) & (np.diff(z)[1:] > 0)) + 1
    if len(lows) > 2:
        first, last = lows[[0, -1]]
        crest = first + np.argmax(z[first : last + 1])
        fixed = [([i], np.ones(1), z[i]) for i in range(len(z)) if not first < i < last]
        slopes = [
            ([i, i + 1], np.array([-1, 1]) if i < crest else np.array([1, -1]), 0.0)
            for i in range(first, last)
        ]
        smooth = fit_floor(
            replace(section, pavement=replace(pavement, prior=z)),
            None,
            lattice,
            None,
            (clearance, clearance),
            floor_minima=lower + fixed + slopes,
            floor_maxima=fixed,
        )
        if smooth is not None:
            candidate = tunnel_surface(section, *smooth[:2])
            if candidate is not None and candidate.cover == bore.cover:
                bore = candidate
    # Keep two centimetres of the fitted clearance for the final bank tie.
    return replace(bore, clearance=clearance - 0.02)


def _rider_grades_fit(line, bore):
    faces = bore.points.reshape(-1, 3)[bore.faces]
    shapes = shapely.polygons(faces[:, :, :2])
    strips = shapely.buffer(
        shapely.get_segments(line), RIDER_WIDTH_M / 2, cap_style="flat"
    )
    leg, face = shapely.STRtree(shapes).query(strips, "intersects")
    keep = shapely.area(shapely.intersection(shapes[face], strips[leg])) > 1e-9
    along = np.diff(line.coords, axis=0)[leg[keep]]
    along /= np.linalg.norm(along, axis=1)[:, None]
    points = faces[face[keep]]
    edges = points[:, 1:] - points[:, :1]
    slopes = np.linalg.solve(edges[:, :, :2], edges[:, :, 2:])[:, :, 0]
    return np.all(abs((slopes * along).sum(axis=1)) <= MAXIMUM_GRADE + 1e-7) and np.all(
        abs((slopes * along[:, ::-1] * [-1, 1]).sum(axis=1)) <= LANDING_CROSSFALL + 1e-7
    )


def _alignments(axis, retained, rim, centre, width, height):
    a, b = map(np.asarray, rim.coords)
    if axis.project(shapely.Point(a)) > axis.project(shapely.Point(b)):
        a, b = b, a
    along = (b - a) / rim.length
    dry = along[::-1] * [1, -1]
    if (centre - a) @ dry > 0:
        dry = -dry
    first, last = axis.project(shapely.Point(a)), axis.project(shapely.Point(b))
    if not retained.length < first < last:
        return

    def point(d):
        return np.array(axis.interpolate(d).coords[0])

    # Keep two widths of the original tangent at each contact.
    ends = []
    for d in np.arange(
        last + 4 * width, min(axis.length, last + PROFILE_REACH_M), width / 2
    ):
        left, right = point(d - 2 * width), point(d)
        direction = (right - left) / (2 * width)
        if abs(np.linalg.norm(direction) - 1) > 1e-6:
            continue
        offset = RIDER_WIDTH_M * np.linspace(-0.5, 0.5, 11)
        z = height(right + offset[:, None] * direction[::-1] * [-1, 1])
        if np.max(abs(np.diff(z))) <= LANDING_CROSSFALL * RIDER_WIDTH_M / 10 + 1e-7:
            ends.append(d)
    starts = np.arange(
        retained.length - 3 * width, max(0, first - PROFILE_REACH_M), -3 * width
    )
    # Rank by length of mapped path displaced, then by inland offset.
    for d, e in sorted(
        ((d, e) for d in starts for e in ends), key=lambda item: item[1] - item[0]
    ):
        if d + 2 * width > first - 7 * width:
            continue
        for inset in np.arange(2, 4.01, 0.25):
            line = shapely.LineString(
                [
                    point(d),
                    point(d + 2 * width),
                    a + width * (-7 * along + (inset - 1) * dry),
                    a + width * (-3 * along + inset * dry),
                    b + width * (-4.5 * along + 1.5 * dry),
                    b + width * (-along + dry),
                    point(e - 2 * width),
                    point(e),
                ]
            )
            if line.is_simple:
                yield d, e, line


def extend_bank_passage(
    ride,
    transport,
    crossings,
    source,
    water,
    bodies,
    extent,
    protected,
    occupied,
    lattice,
):
    retained = dict(ride.continuations).get("bypass")
    if retained is None or not water:
        return ride
    axis = _continuation(ride.replacement, transport, extent.buffer(-ride.width))
    if axis is None or not axis.intersects(occupied):
        return ride
    contacts = list(transverse_contacts(axis, crossings, bodies))
    if len(contacts) != 1:
        return ride
    index, entry, exit_station = contacts[0]
    bridge = crossings[index]
    if retained.length >= entry or bridge.footprint.geom_type != "Polygon":
        return ride
    floors = [(shape, body) for body, shape in water]
    points = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, [entry, exit_station])
    )
    if np.all(
        bridge.span.height(points) - bridge.thickness
        >= water_clearance(source, floors, points) + CLEARANCE_M
    ):
        return ride
    rims = [
        edge
        for edge in shapely.get_segments(bridge.footprint.exterior)
        if edge.length > 6 * ride.width
        and edge.dwithin(axis, ride.width * 3)
        and not edge.intersects(bodies)
    ]
    if len(rims) != 1:
        return ride
    others = [
        part.buffer(width / 2, cap_style="flat")
        for geom, tags in transport
        if tags.get("class") == "path" and (width := at_grade_width(tags))
        for part in shapely.get_parts(geom)
        if part.geom_type == "LineString"
        and ground_route_source(part, tags) != ride.replacement.source
    ]
    must = shapely.union_all([protected, *others])
    forbidden = shapely.union_all([occupied, bodies, *(c.footprint for c in crossings)])
    ground = _BankGround(*lattice)
    attempts = 0
    for start, end, line in _alignments(
        axis,
        retained,
        rims[0],
        np.array(bridge.footprint.centroid.coords[0]),
        ride.width,
        ground.heights,
    ):
        if line.distance(forbidden) < ride.width / 2:
            continue
        full = shapely.LineString([*substring(axis, 0, start).coords, *line.coords[1:]])
        if not full.is_simple:
            continue
        section = prepare_tunnel(
            line,
            ride.width,
            (0, line.length),
            extent,
            must,
            forbidden,
            ground.cells,
            ground,
            None,
            lattice,
            allow_open=True,
        )
        if section is None or not section.required.any():
            continue
        levels = water_clearance(source, floors, section.sections.mean(axis=1))
        bore = _floor(section, lattice, levels)
        if bore is not None and _rider_grades_fit(line, bore):
            tails = dict(ride.continuations)
            tails["bypass"] = full
            return replace(
                ride,
                continuations=tuple(tails.items()),
                bore=bore,
                bore_claim=replace(ride.replacement, axis=substring(axis, start, end)),
            )
        attempts += 1
        if attempts >= 32:
            break
    return ride


def draw_bank_bore(meshes, ride, height, protected):

    bore = ride.bore
    if bore is None:
        return ride
    start = len(meshes.get(ride.material, ((), ()))[1])
    draw_terrain_tunnel(meshes, bore, height, floor_material=ride.material)
    draw_tunnel_approach_guards(meshes, bore, height, protected)
    lights = pedestrian_luminaires(bore)
    draw_tunnel_luminaires(meshes, lights)
    return replace(
        ride, luminaires=lights, bore_faces=slice(start, start + len(bore.faces))
    )


def _raised_flight(stair, landings, cover, height):
    # Keep the opposite walk fixed unless the new bank would leave
    # an exposed retaining drop beside that walk too.
    contacts = {}
    levels = np.array([p.elevation for p in stair.ports], dtype=float)
    surface = height(np.asarray([p.point for p in stair.ports]))
    for index, port in enumerate(stair.ports):
        edge = shapely.LineString(port.edge)
        pieces = [
            p
            for p in landings
            if isinstance(p, LandingPiece) and p.footprint.dwithin(edge, 2e-6)
        ]
        area = shapely.union_all([p.footprint for p in pieces])
        if (
            not area.intersects(cover)
            and surface[index] - levels[index] < RETAINING_GUARD_DROP_M
        ):
            continue
        if (
            not np.isfinite(surface[index])
            or surface[index] <= levels[index]
            or not area.buffer(2e-6).covers(edge)
            or any(p.shared_walk is not None for p in pieces)
        ):
            return None
        contacts[index] = pieces
        levels[index] = surface[index]
    axis = shapely.LineString([p.point for p in stair.ports])
    new = fit_stairway(
        axis,
        round(shapely.LineString(stair.ports[0].edge).length, 6),
        lambda xy: levels,
        stair.material,
        max_risers=GROUND_FLIGHT_LIMIT,
    )
    if new is None or new.footprint.hausdorff_distance(stair.footprint) > 2e-6:
        return None
    return new, contacts


def _landing_patch(lattice, port, pieces, protected):
    # The two triangles of a straight landing share a level stair edge
    # and meet the bank along the opposite edge.
    area = shapely.union_all([p.footprint for p in pieces])
    if area.geom_type != "Polygon" or len(area.exterior.coords) != 5:
        return None
    edge = shapely.LineString(port.edge)
    corners = np.asarray(area.exterior.coords[:-1])
    opposite = corners[~shapely.dwithin(shapely.points(corners), edge, 2e-6)]
    if len(opposite) != 2:
        return None
    path = shapely.LineString([port.point, opposite.mean(axis=0)])
    # A user leaves the last tread in the stair frame before turning
    # onto the approach. Bound crossfall in both frames at that turn.
    width = edge.length
    normal = np.diff(edge.coords, axis=0)[0, ::-1] * [-1, 1] / width
    if normal @ (opposite.mean(axis=0) - port.point) < 0:
        normal = -normal
    exit_leg = shapely.LineString([port.point, port.point + PASSAGE_WIDTH_M * normal])
    for spacing in (RIDER_WIDTH_M / 2, RIDER_WIDTH_M / 4):
        points, faces = _refine_corridor(*lattice, path, spacing)
        fitted = _fit_paths(
            points,
            faces,
            [path, exit_leg],
            path,
            2 * width / 3,
            RIDER_WIDTH_M,
            protected,
            level_port=port,
        )
        if fitted is not points:
            return fitted, faces
    return None


def _covered(bore, lattice):
    floor = Mesh(*bore.lining_floor())
    bank = Mesh(*lattice)
    xy, i, j = surface_overlay(floor, bank, bore.footprint)
    space = face_height(bank, j, xy) - face_height(floor, i, xy)
    return len(xy) > 0 and space.min() >= bore.clearance + LINING_DEPTH - 1e-6


def reseat_bank_stairs(
    bores, stairs, ground_stairs, landings, earthworks, lattice, protected
):
    """Stage isolated stair and landing edits with the bore, or reject both."""
    cover = shapely.union_all([b.footprint for b in bores])
    fixed = protected.union(shapely.union_all([b.openings for b in bores]))
    changes = {}
    flights = {}
    adjacent = [piece for piece in landings if piece.footprint.intersects(cover)]
    for stair in ground_stairs:
        if not any(p.footprint.dwithin(stair.footprint, 2e-6) for p in adjacent):
            continue
        if any(
            other is not stair and other.footprint.dwithin(stair.footprint, 1e-5)
            for other in stairs
        ):
            continue
        height = WallGround.from_triangles(lattice[0][lattice[1]]).heights
        result = _raised_flight(stair, landings, cover, height)
        if result is None:
            continue
        new, contacts = result
        for index, pieces in contacts.items():
            patch = _landing_patch(
                lattice,
                new.ports[index],
                pieces,
                fixed.difference(stair.footprint.buffer(2e-6)),
            )
            if patch is None:
                return None
            lattice = patch
            for piece in pieces:
                # Follow the fitted terrain all the way to the level seam.
                changes[id(piece)] = replace(
                    piece, corner_values=np.tile([0.0, 1.0], (3, 1))
                )
        flights[id(stair)] = new
    if any(id(p) not in changes for p in adjacent) or not all(
        _covered(b, lattice) for b in bores
    ):
        return None
    return (
        [flights.get(id(x), x) for x in stairs],
        [flights.get(id(x), x) for x in ground_stairs],
        [changes.get(id(x), x) for x in landings],
        [(changes.get(id(x), x), m) for x, m in earthworks],
        lattice,
    )
