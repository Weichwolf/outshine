"""Fit a light-rail descent across independently mapped ground corridors."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from types import SimpleNamespace

import numpy as np
import shapely
from scipy import sparse
from scipy.optimize import linprog
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.route_sections import profile_triangles, route_sections
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import (
    at_grade_width,
    route_area,
    terrain_triangles,
)
from outshine.terrain.lattice import context_terrain

from .bridges import (
    GUARD_INSET_M,
    GUARD_POST_HALF_WIDTH_M,
    draw_pier,
    edge_guards,
    slab,
)
from .deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from .deck_rail_tunnels import outlined_deck_ports
from .elevated_rail import DECK_CLEARANCE_MARGIN
from .horizontal import plan_horizontal_axis
from .passage_pavement import triangle_weights
from .rail_approaches import (
    MAXIMUM_BALLAST_CUT,
    _grade_for_section,
    light_rail_road_rows,
    rail_neighbors,
)
from .rail_formation import RailFormation
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH, TRAM_GRADE_LIMIT
from .rail_plazas import RailPlaza, fit_rail_plaza
from .rail_profiles import ballast_profile
from .rail_tunnels import _deck_aligned_approach, _track_hardware
from .rail_turnouts import MINIMUM_TURN_RADIUS_M
from .road_bridges import PIER_INTERVAL_M
from .road_tunnels import TerrainTunnel
from .route_tiles import geography
from .surface import close_surface
from .viaducts import DEFAULT_ROAD_CLEARANCE_M, Viaduct

RAIL_CROSSFALL_TRANSITION_M = 2 * BALLAST_WIDTH
PIER_RADIUS_M = 0.65
MAXIMUM_BENT_REACH_M = 1.5 * BALLAST_WIDTH


@dataclass(frozen=True, slots=True)
class RailBent:
    columns: tuple[shapely.Polygon, ...]
    crosshead: shapely.Polygon | None
    seat: float


@dataclass(frozen=True, slots=True)
class RailCrossingApproach:
    owner: int
    deck_opening: shapely.Polygon
    formation: RailFormation
    suspended: RailFormation
    landing: RailFormation
    supports: tuple[RailBent, ...]
    hardware: tuple
    crossings: tuple
    bearing: Callable[[np.ndarray], np.ndarray]
    plaza: RailPlaza | None = None


def _smooth(line, port):
    for radius in MINIMUM_TURN_RADIUS_M * np.array([2, 4 / 3, 1]):
        try:
            xy, _ = plan_horizontal_axis(
                np.asarray(line.coords),
                {
                    "model": "clothoid",
                    "radius_m": radius,
                    "error_m": 0.01,
                    "end_guard_m": port.track.sleeper_width_m,
                    "maximum_shift_m": BALLAST_WIDTH / 2,
                },
            )
        except ValueError:
            continue
        approach = _deck_aligned_approach(
            shapely.reverse(shapely.LineString(xy)), -port.tangent
        )
        if approach is not None:
            return shapely.reverse(approach)
    return None


def _constraints(bed, terrain, height, zones):
    xyz = bed.points[bed.faces]
    panels = shapely.polygons(xyz)
    upper, lower = terrain.query(panels, "intersects")
    patches = shapely.intersection(panels[upper], terrain.geometries[lower])
    points, ids = shapely.get_coordinates(patches, return_index=True)
    yield points, upper[ids], height(points) - MAXIMUM_BALLAST_CUT - 3 * BALLAST_DEPTH
    for shape, clearance in zones:
        hits = np.flatnonzero(shapely.intersects(patches, shape))
        points, ids = shapely.get_coordinates(
            shapely.intersection(patches[hits], shape), return_index=True
        )
        if len(points):
            yield (
                points,
                upper[hits[ids]],
                height(points)
                + clearance
                + DECK_CLEARANCE_MARGIN
                + SLAB_DEPTH
                + BALLAST_DEPTH,
            )


def _floor(station, sections, terrain, height, zones, port, end):
    centre = sections.mean(axis=1)
    prior = height(centre) + BALLAST_DEPTH
    if not np.isfinite(prior).all():
        return None
    grade = _grade_for_section(station, sections, TRAM_GRADE_LIMIT)
    bed = ballast_profile(
        station, sections, prior, np.full(len(station), -np.inf), maximum_grade=grade
    )
    matrices = [bed.matrix]
    limits = [bed.limits]
    xy = bed.points[bed.faces]
    depth = np.linalg.norm(sections[:, 1] - sections[:, 0], axis=1)
    blend = np.maximum(0, 1 - station / RAIL_CROSSFALL_TRANSITION_M)
    offsets = (port.crossfall * depth * blend)[:, None] * np.array([-0.5, 0.5])
    for points, face, z in _constraints(bed, terrain, height, zones):
        vertices = bed.faces[face]
        weights = triangle_weights(xy[face], points)
        limits.append((offsets.ravel()[vertices] * weights).sum(axis=1) - z)
        matrices.append(
            sparse.coo_matrix(
                (
                    -weights.ravel(),
                    (np.repeat(np.arange(len(points)), 3), vertices.ravel() // 2),
                ),
                shape=(len(points), 2 * len(station)),
            )
        )
    if not np.isfinite(np.concatenate(limits)).all():
        return None
    fit = linprog(
        bed.cost,
        A_ub=sparse.vstack(matrices),
        b_ub=np.concatenate(limits),
        A_eq=sparse.vstack((bed.end_rows(0), bed.end_rows(-1))),
        b_eq=[port.elevation, port.grade, end[0], -end[1]],
        bounds=bed.bounds,
        method="highs",
        options={"time_limit": 2.0},
    )
    if not fit.success:
        return None
    return np.dstack((sections, fit.x[: len(station), None] + offsets))


def _formation(xyz, sections, centre):
    footprint = shapely.union_all(
        shapely.polygons(np.concatenate((sections[:-1], sections[1:, ::-1]), axis=1))
    )
    faces = profile_triangles(len(xyz), width=2)
    surface = SurfaceSampler(
        Mesh(xyz.reshape(-1, 3), faces[:, ::-1]), xy_tolerance_m=4e-6
    )
    ends = tuple(shapely.linestrings(sections[[0, -1]]))
    return RailFormation(footprint, centre, surface, open_ends=ends)


def _pedestal(xy):
    return shapely.Point(xy).buffer(PIER_RADIUS_M, quad_segs=2)


def _hardware(footprint, xyz, recipe):
    bore = TerrainTunnel(
        footprint,
        shapely.Polygon(),
        xyz,
        profile_triangles(len(xyz), width=2),
        (0, len(xyz) - 1),
        0,
    )
    return _track_hardware(bore, recipe)


def _crosshead(index, sections, xyz, exclusions, terrain, height, zones, blocked):
    centre = sections[index].mean(axis=0)
    beyond = sections[index, 1] - centre
    beyond /= np.linalg.norm(beyond)
    offsets = np.arange(BALLAST_WIDTH / 2, MAXIMUM_BENT_REACH_M + 0.01, 0.55)
    ends, piers = [], []
    for sign in (-1, 1):
        for offset in offsets:
            end = centre + sign * offset * beyond
            pier = _pedestal(end)
            if not exclusions.intersects(pier):
                ends.append(end)
                piers.append(pier)
                break
        else:
            return None
    crosshead = shapely.LineString(ends).buffer(PIER_RADIUS_M, cap_style="square")
    if crosshead.intersects(blocked):
        return None
    seat = float(xyz[index, :, 2].max() - BALLAST_DEPTH)
    soffit = seat - SLAB_DEPTH
    ground = terrain.geometries[terrain.query(crosshead, "intersects")]
    for shape, clearance in zones:
        cut = crosshead.intersection(shape)
        points = shapely.get_coordinates(shapely.intersection(ground, cut))
        if len(points) and np.max(height(points)) + clearance > soffit:
            return None
    return RailBent(tuple(piers), crosshead, seat)


def _bents(station, sections, xyz, footprint, zones, blocked, terrain, height):
    exclusions = shapely.union_all([blocked, *(shape for shape, _ in zones)])
    centres = sections.mean(axis=1)
    columns = [_pedestal(xy) for xy in centres]
    single = shapely.covers(footprint, columns) & ~shapely.intersects(
        exclusions, columns
    )
    maximum = 2 * PIER_INTERVAL_M + np.diff(station).max()
    supports = []
    at = 0
    while station[-1] - station[at] > 1.5 * PIER_INTERVAL_M:
        space = station - station[at]
        window = np.flatnonzero((space >= PIER_INTERVAL_M / 2) & (space <= maximum))
        window = window[window < len(station) - 1]
        order = window[np.argsort(abs(space[window] - PIER_INTERVAL_M), kind="stable")]
        direct = order[single[order]]
        if len(direct):
            at = direct[0]
            seat = float(xyz[at, :, 2].max() - BALLAST_DEPTH)
            supports.append(RailBent((columns[at],), None, seat))
            continue
        for index in order:
            bent = _crosshead(
                index, sections, xyz, exclusions, terrain, height, zones, blocked
            )
            if bent is not None:
                at = index
                supports.append(bent)
                break
        else:
            return None
    return tuple(supports)


def _finish(
    station, sections, xyz, footprint, zones, aliases, port, height, terrain, blocked
):
    crossed = shapely.union_all([shape for shape, _ in zones])
    panels = shapely.polygons(
        np.concatenate((sections[:-1], sections[1:, ::-1]), axis=1)
    )
    touched = np.flatnonzero(shapely.intersects(panels, crossed))
    if not len(touched):
        return None
    low = height(sections.reshape(-1, 2)).reshape(-1, 2)
    elevated = (xyz[:, :, 2] - low).max(axis=1) > SLAB_DEPTH + BALLAST_DEPTH
    finish = max(int(touched[-1]), int(np.flatnonzero(elevated).max(initial=-1))) + 1
    if finish >= len(station) - 1:
        return None
    supports = _bents(
        station[: finish + 1],
        sections[: finish + 1],
        xyz[: finish + 1],
        footprint,
        zones,
        blocked,
        terrain,
        height,
    )
    if supports is None:
        return None
    centre = sections.mean(axis=1)
    formation = _formation(xyz, sections, centre)
    suspended = _formation(
        xyz[: finish + 1], sections[: finish + 1], centre[: finish + 1]
    )
    landing = _formation(xyz[finish:], sections[finish:], centre[finish:])
    hardware = _hardware(footprint, xyz, port.track)
    if hardware is None:
        return None
    opening = shapely.LineString(
        port.point + BALLAST_WIDTH * np.array([[-1], [1]]) * port.tangent
    ).buffer(
        BALLAST_WIDTH / 2 + GUARD_INSET_M + GUARD_POST_HALF_WIDTH_M, cap_style="flat"
    )
    return RailCrossingApproach(
        port.owner,
        opening,
        replace(formation, replaced_road=footprint.intersection(aliases)),
        suspended,
        landing,
        supports,
        hardware,
        zones,
        height,
    )


def _join_plaza(fit, line, run, xyz, paved, blocked, height, recipe, reach):
    toe = line.interpolate(run)
    plazas = shapely.union_all(
        [
            shapely.make_valid(shape)
            for shape, tags in paved
            if shape.geom_type.endswith("Polygon")
            and tags.get("class") == "path"
            and tags.get("subclass") == "pedestrian"
            and at_grade_width(tags) is not None
            and shape.covers(toe)
        ]
    )
    if plazas.is_empty:
        return fit
    tail = substring(line, run, min(line.length, run + reach))
    roads, _ = light_rail_road_rows(paved, line, tail.buffer(2 * BALLAST_WIDTH))
    occupied = blocked.union(
        shapely.union_all(
            [
                route_area(axis, at_grade_width(tags))
                for axis, tags in roads
                if tags.get("class") != "path"
            ]
        )
    )
    plaza = fit_rail_plaza(line, run, xyz, plazas, occupied, height, recipe, reach)
    if plaza is None:
        return fit
    hardware = _hardware(
        shapely.union_all([fit.formation.footprint, plaza.pavement.footprint]),
        np.concatenate((xyz, plaza.trackbed[1:])),
        recipe,
    )
    return replace(fit, plaza=plaza, hardware=hardware) if hardware is not None else fit


def fit_crossing_approach(
    line, port, vertices, outside_height, width_m, paved, blocked
):
    length = min(line.length, width_m)
    if length <= PIER_INTERVAL_M:
        return None
    scope = substring(line, 0, length).buffer(2 * BALLAST_WIDTH)
    roads, aliases = light_rail_road_rows(paved, line, scope)
    motor, walks = [], []
    for axis, tags in roads:
        if tags.get("class") == "path" and axis.geom_type.endswith("Polygon"):
            continue
        group = walks if tags.get("class") == "path" else motor
        group.append(route_area(axis, at_grade_width(tags)).intersection(scope))
    road = shapely.union_all(motor)
    if not road.intersects(line):
        return None
    zones = (
        (road, DEFAULT_ROAD_CLEARANCE_M),
        (shapely.union_all(walks), LOWER_CLEARANCE["path"]),
    )
    aliases = shapely.union_all(
        [route_area(axis, at_grade_width(tags)) for axis, tags in aliases]
    ).difference(
        shapely.union_all(
            [route_area(axis, at_grade_width(tags)) for axis, tags in roads]
        )
    )
    xy, quads, height = context_terrain(
        scope, vertices, outside_height, BALLAST_WIDTH / 2
    )
    terrain = shapely.STRtree(shapely.polygons(xy[terrain_triangles(quads), :2]))
    point = port.point + port.seat_offset_m * port.tangent
    port = replace(
        port, point=point, elevation=port.elevation + port.seat_offset_m * port.grade
    )
    for run in np.arange(PIER_INTERVAL_M, length - 6, 5):
        anchors = shapely.get_coordinates(
            shapely.line_interpolate_point(line, run + np.array([-6, 0, 6]))
        )
        target = height(anchors)
        end_grade = (target[2] - target[0]) / 12
        if (
            not np.isfinite(target).all()
            or abs(end_grade) > TRAM_GRADE_LIMIT
            or abs(target[1] + BALLAST_DEPTH - port.elevation) >= run * TRAM_GRADE_LIMIT
        ):
            continue
        coords = np.asarray(substring(line, 0, run).coords).copy()
        coords[0] = port.point
        course = _smooth(shapely.LineString(coords), port)
        if course is None:
            continue
        first_segment = np.linalg.norm(np.diff(np.asarray(course.coords[:2]), axis=0))
        contact = min(first_segment, port.track.sleeper_width_m)
        layout = route_sections(
            course, BALLAST_WIDTH, keep_knots=False, fixed_stations=(contact,)
        )
        if layout is None:
            continue
        station, sections, _, footprint = layout
        if footprint.intersection(blocked).area > 1e-6:
            break
        xyz = _floor(
            station,
            sections,
            terrain,
            height,
            zones,
            port,
            (target[1] + BALLAST_DEPTH, end_grade),
        )
        if (
            xyz is not None
            and (
                fit := _finish(
                    station,
                    sections,
                    xyz,
                    footprint,
                    zones,
                    aliases,
                    port,
                    height,
                    terrain,
                    blocked,
                )
            )
            is not None
        ):
            return _join_plaza(
                fit,
                line,
                run,
                xyz,
                paved,
                blocked,
                outside_height,
                port.track,
                width_m,
            )
    return None


def plan_crossing_approaches(source, decks, extent, vertices, paved, blocked):
    candidates = [
        (deck, track)
        for deck in decks
        if isinstance(deck, Viaduct)
        for track in deck.tracks
        if track.source_parts
    ]
    if not candidates or (graph := getattr(source, "transport_graph", None)) is None:
        return ()
    known = {
        (
            portal.structure.domain[1],
            tuple(source.metric(*geography(portal.ground.point))[0]),
        )
        for portal in graph.portals
        if portal.structure.domain[0] == "light_rail"
        and portal.structure.domain[2] == "bridge"
    }
    neighbours, _ = rail_neighbors(source.features, mode="light_rail")
    width = max(
        extent.bounds[2] - extent.bounds[0], extent.bounds[3] - extent.bounds[1]
    )
    fits = []
    for deck, track in candidates:
        deck_extent = deck.footprint.envelope
        for axis in (track.axis, shapely.reverse(track.axis)):
            point = np.asarray(axis.coords[-1])
            level = track.terminal_layer(point, deck.outline_layer)
            if (level, tuple(point)) not in known or len(neighbours[tuple(point)]) != 1:
                continue
            line = neighbours[tuple(point)][0]
            tangent = point - axis.coords[-2]
            tangent /= np.linalg.norm(tangent)
            contacts = tuple(
                outlined_deck_ports(deck, track, point, tangent, deck_extent)
            )
            if len(contacts) != 1:
                continue
            (port,) = contacts
            seam = shapely.LineString(
                point + np.array([[port.seat_offset_m], [0]]) * tangent
            ).buffer(BALLAST_WIDTH)
            scope = substring(line, 0, min(line.length, 2 * width)).buffer(
                2 * BALLAST_WIDTH
            )
            fit = fit_crossing_approach(
                line,
                port,
                vertices,
                source.covered_height,
                width,
                paved,
                shapely.union_all(
                    [
                        blocked,
                        deck.footprint.difference(seam),
                        *(other.footprint for other in decks if other is not deck),
                        *(
                            shapely.make_valid(shape)
                            for name, shape, _ in source.features
                            if name in {"building", "water"} and shape.intersects(scope)
                        ),
                    ]
                ),
            )
            if fit is not None:
                fits.append(fit)
                blocked = blocked.union(fit.formation.footprint)
                if fit.plaza is not None:
                    blocked = blocked.union(fit.plaza.pavement.footprint)
    return tuple(fits)


def draw_crossing_approach(meshes, approach, extent):
    def add(material, vertices, faces):
        vertices, faces = crop_triangles(vertices, faces, extent.bounds)
        if len(faces):
            meshes.add(material, vertices, faces)

    output = SimpleNamespace(add=add)
    bed = approach.suspended.surface.mesh
    solid = close_surface(bed, SLAB_DEPTH + BALLAST_DEPTH)
    add("rail ballast", solid.vertices, solid.triangles[: len(bed.triangles)])
    add("bridge deck", solid.vertices, solid.triangles[len(bed.triangles) :])
    top = lambda xy: approach.suspended.heights(np.c_[xy, np.zeros(len(xy))])
    for bent in approach.supports:
        if bent.crosshead is not None and bent.crosshead.intersects(extent):
            slab(
                output,
                "bridge deck",
                bent.crosshead,
                lambda xy, seat=bent.seat: np.full(len(xy), seat),
                SLAB_DEPTH,
            )
        for column in bent.columns:
            if column.intersects(extent):
                draw_pier(
                    output,
                    column,
                    lambda xy, seat=bent.seat: np.full(
                        len(xy), seat - SLAB_DEPTH + 0.08
                    ),
                    approach.bearing,
                )
    open_edges = tuple(
        edge.buffer(GUARD_INSET_M + GUARD_POST_HALF_WIDTH_M)
        for edge in approach.suspended.open_ends
    )
    edge_guards(
        output,
        approach.suspended.footprint,
        SimpleNamespace(height=top),
        open_edges,
        all_edges=True,
        join_corners=True,
    )
    for material, vertices, faces in approach.hardware:
        add(material, vertices, faces)
