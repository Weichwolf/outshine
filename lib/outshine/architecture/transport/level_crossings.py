"""Join evidenced level crossings to the paved ground."""

from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import combinations

import numpy as np
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    at_grade_width,
    carriageway_footprint,
    clip_route_areas,
    path_material,
    terrain_triangles,
)
from outshine.terrain.lattice import terrain_height

from .crossing_corridors import (
    boundary_exits,
    crossing_roads,
    crossing_windows,
    stock_exit,
    through_axes,
    transverse_direction,
)
from .crossing_turnouts import (
    branch_footprint,
    mapped_forks,
    mapped_layouts,
    shared_approach,
)
from .rail_crossing_surface import (
    RAIL_RISE_M,
    ROAD_GRADE,
    TRACK_LIFT_M,
    CrossingTrack,
    crossing_embankment,
    fit_crossing_surface,
)
from .rail_design import default_rail_design
from .rail_formation import RailFormation
from .rail_hardware import RailRecipe
from .rail_hardware._geometry import SECTION
from .rail_itineraries import FixedRailTrack
from .rail_parameters import (
    BALLAST_WIDTH,
    RAIL_CONTACT_TOLERANCE_M,
    TRACK_HALF_WIDTH,
    TRAM_GRADE_LIMIT,
)
from .rail_routes import ground_rail_extensions, surface_rail_courses
from .rail_switch_hardware import (
    TREAD_WIDTH_M,
    SwitchMeshes,
    drape_section,
    plan_switch_hardware,
    sleeper_footprints,
)
from .rail_turnouts import ALIGNMENT_ALLOWANCE_M, TrackLayout, Turnout, round_exit_bends
from .rail_vehicle import (
    CAR_LENGTH_M,
    CAR_MARGIN_M,
    CAR_WIDTH_M,
    passenger_path_clear,
    passenger_reservation,
)
from .route_graph import _attributes
from .route_tiles import geography
from .tram_rails import (
    FLANGEWAY_DEPTH_M,
    FLANGEWAY_WIDTH_M,
    RAIL_HEAD_WIDTH_M,
    track_strips,
)

PREFERRED_HALF_BED_M = 2.6
CONTACT_REACH_M = 15.0
RESERVATION_GAP_M = 0.05
GRID_M = 1e-6
RECIPE = RailRecipe()
TRACK_CORE_HALF_M = max(RECIPE.sleeper_length_m, CAR_WIDTH_M) / 2 + CAR_MARGIN_M


@dataclass(frozen=True, slots=True)
class LevelCrossing:
    footprint: shapely.Polygon
    fixed_products: tuple
    axes: tuple[shapely.LineString, ...]
    surface: Mesh
    switch: tuple[RailFormation, SwitchMeshes] | None = None
    walk_contact: Mesh | None = None

    @property
    def products(self):
        if self.switch is None:
            return self.fixed_products
        return (*self.fixed_products, *self.switch[1])

    def train_clearance(self):
        """Reserve every switch position, including the sweep through bends."""
        axes = self.axes if self.switch is None else self.switch[0].layout.axes
        return shapely.union_all(
            [passenger_reservation(axis, TRACK_HALF_WIDTH) for axis in axes]
        )

    def tracks(self):
        sampler = SurfaceSampler(self.surface)

        def ballast_height(xy):
            return sampler.partition_heights(xy) - RAIL_RISE_M

        for axis in self.axes:
            yield FixedRailTrack(axis, RECIPE.gauge_m, ballast_height)


def public_paved_walks(transport):
    """Ground-level public paths that can receive a rail crossing."""
    for geometry, tags in transport:
        if (
            tags.get("class") != "path"
            or path_material(tags) not in PAVED_WALK_MATERIALS
        ):
            continue
        attrs = _attributes(tags)
        if (
            attrs.domain != ("land", 0, "", "", False)
            or "walk" not in attrs.public_modes
        ):
            continue
        for line in shapely.get_parts(geometry):
            if line.geom_type == "LineString":
                yield line, tags


def rail_walk_guides(transport, crossings):
    """Use the same local paths as the pavement, including joins at tile edges."""
    index = shapely.STRtree(
        [c.footprint for c in crossings if c.walk_contact is not None]
    )
    for line, _ in public_paved_walks(transport):
        if len(index.query(line, "intersects")):
            yield line


def _pavement_direction(graph, node, project):
    neighbours = set()
    for path in graph.paths:
        for i, vertex in enumerate(path.nodes):
            if vertex == node:
                neighbours.update(
                    entry.point
                    for entry in path.nodes[max(0, i - 1) : i + 2]
                    if entry != node
                )
    if len(neighbours) != 2:
        return None
    xy = project(*np.asarray([geography(point) for point in sorted(neighbours)]).T)
    direction = xy[1] - xy[0]
    length = np.linalg.norm(direction)
    return direction / length if length > 1e-6 else None


def _strips(axes, offset, width, domain):
    return clip_route_areas(track_strips(axes, offset, width), domain)


def _ballast_bank(bank, core, outline, vertices, terrain, triangles, index, top):
    if bank.area <= GRID_M**2:
        return
    # Node the outer rim at the same lattice edges as the cut terrain.
    rim = outline.boundary
    cells = terrain.geometries[terrain.query(rim, "intersects")]
    seams = shapely.multilinestrings(shapely.get_exterior_ring(cells))
    bank = bank.difference(seams, grid_size=GRID_M)
    points, faces = drape_section(triangles, index, bank, None, top)
    xy = points[:, :2]
    samples = shapely.points(xy)
    inner = shapely.distance(samples, core)
    outer = shapely.distance(samples, rim)
    blend = inner / np.maximum(inner + outer, GRID_M)
    points[:, 2] += blend * (terrain_height(vertices, xy) - points[:, 2])
    yield "rail ballast", points, faces


def _meshes(surface, outline, axes, roads, vertices, terrain, hardware=None):
    roads = {name: clip_route_areas((mask,), outline) for name, mask in roads.items()}
    paving = shapely.union_all(list(roads.values()), grid_size=GRID_M)
    track = outline.difference(paving, grid_size=GRID_M)
    half = TRACK_CORE_HALF_M
    core = shapely.union_all(
        shapely.buffer(axes, half, cap_style="square", join_style="mitre"),
        grid_size=GRID_M,
    )
    bed = clip_route_areas((track,), core, grid_size=GRID_M)
    shoulder_width = 2 * TRACK_LIFT_M
    approach = paving.buffer(shoulder_width)
    shoulders = clip_route_areas((bed,), approach)
    # Snapping a tapered bank can leave a zero-width tail beside the polygons.
    bank = polygonal_area(track.difference(core, grid_size=GRID_M))
    bank = bank.difference(approach.boundary, grid_size=GRID_M)
    ballast = bed.difference(shoulders, grid_size=GRID_M)

    def shoulder_top(xy):
        distance = shapely.distance(shapely.points(xy), paving)
        weight = np.clip(distance / shoulder_width, 0, 1)
        return -FLANGEWAY_DEPTH_M - (RAIL_RISE_M - FLANGEWAY_DEPTH_M) * weight

    running = (RECIPE.gauge_m + RAIL_HEAD_WIDTH_M) / 2
    flange = (RECIPE.gauge_m - FLANGEWAY_WIDTH_M) / 2
    if hardware is None:
        heads = _strips(axes, running, RAIL_HEAD_WIDTH_M, outline)
        grooves = _strips(axes, flange, FLANGEWAY_WIDTH_M, paving)
        heads = heads.difference(grooves.buffer(4 * GRID_M), grid_size=GRID_M)
        treads = _strips(axes, running, TREAD_WIDTH_M, outline)
        if not heads.buffer(5 * GRID_M).covers(treads):
            return (), None
    else:
        heads = hardware.heads
        grooves = _strips(axes, flange, FLANGEWAY_WIDTH_M, paving)
    ramp = SECTION[5, 1] - SECTION[6, 1]
    web = _strips(axes, running, 2 * SECTION[3, 0], track)
    foot = _strips(axes, running, SECTION[1, 0] - SECTION[0, 0], track)
    sleepers = (
        hardware.sleepers
        if hardware is not None
        else sleeper_footprints(axes, outline, RECIPE)
    ).intersection(track, grid_size=GRID_M)
    slots = shapely.union_all([heads, grooves])
    panels = paving.difference(slots, grid_size=GRID_M)
    sections = [
        ("rail ballast", ballast, -TRACK_LIFT_M, -RAIL_RISE_M),
        ("rail ballast", shoulders, -TRACK_LIFT_M, shoulder_top),
        ("rail sleeper", sleepers, -RAIL_RISE_M, -SECTION[6, 1]),
        ("rail head", foot, -SECTION[6, 1], SECTION[2, 1] - SECTION[6, 1]),
        ("rail head", web, SECTION[2, 1] - SECTION[6, 1], ramp),
        ("rail head", heads, ramp, 0.0),
        ("tram flangeway", grooves, -RAIL_RISE_M, -FLANGEWAY_DEPTH_M),
        *(
            (name, clip_route_areas((mask,), panels), -RAIL_RISE_M, 0.0)
            for name, mask in roads.items()
        ),
    ]
    triangles = surface.vertices[surface.triangles]
    index = shapely.STRtree(shapely.polygons(triangles[:, :, :2]))
    # A pedestrian steps across the narrow flangeway at pavement height.
    # Keep the actual slots and rail heads intact for rendering and trains.
    walk_slots = clip_route_areas(
        [roads[k] for k in PAVED_WALK_MATERIALS if k in roads], slots, grid_size=GRID_M
    )
    contact = None
    if walk_slots.area > 1e-9:
        contact = Mesh(*drape_section(triangles, index, walk_slots, None, 0.0))
    products = tuple(
        _ballast_bank(
            bank, core, outline, vertices, terrain, triangles, index, shoulder_top
        )
    ) + tuple(
        (name, *drape_section(triangles, index, domain, low, high))
        for name, domain, low, high in sections
        if not domain.is_empty and domain.area > 1e-9
    )
    return products, contact


def _crossing_pavement(roads, paving, outline):
    local = clip_route_areas((paving,), outline)
    joined = local.buffer(TRACK_LIFT_M).buffer(-TRACK_LIFT_M)
    infill = clip_route_areas((joined.difference(local, grid_size=GRID_M),), outline)
    if infill.is_empty:
        return roads, local
    panels = dict(roads)
    panels["paving"] = panels["paving"].union(infill, grid_size=GRID_M)
    return panels, polygonal_area(local.union(infill, grid_size=GRID_M))


def _track_approaches(
    line, contact, extent, reserved, *, preferred=PREFERRED_HALF_BED_M
):
    station = line.project(contact)
    if min(station, line.length - station) < CONTACT_REACH_M:
        return None
    approach = substring(line, station - CONTACT_REACH_M, station + CONTACT_REACH_M)
    clearances = [extent.boundary.distance(approach)]
    if not reserved.is_empty:
        clearances.append(reserved.distance(approach))
        # Preserve a reachable junction even when a wider shoulder would cut it off.
        for start, end in ((0, station), (station, line.length)):
            arm = substring(line, start, end)
            room = reserved.distance(arm)
            if room >= BALLAST_WIDTH / 2 + RESERVATION_GAP_M + GRID_M:
                clearances.append(room)
    half_width = min(preferred, min(clearances) - RESERVATION_GAP_M - GRID_M)
    if half_width < BALLAST_WIDTH / 2:
        return None
    allowance = half_width + RESERVATION_GAP_M
    zone = extent.buffer(-allowance).difference(reserved.buffer(allowance))
    path = next(
        (
            segment
            for segment in shapely.get_parts(line.intersection(zone))
            if segment.geom_type == "LineString" and segment.distance(contact) < GRID_M
        ),
        None,
    )
    if path is None:
        return None
    joined = path.project(contact)
    if min(joined, path.length - joined) < CONTACT_REACH_M - GRID_M:
        return None
    outline = path.buffer(half_width, cap_style="flat", join_style="mitre")
    if outline.geom_type != "Polygon" or outline.intersection(reserved).area > 1e-6:
        return None
    return path, outline, half_width


@dataclass(frozen=True, slots=True)
class CrossingRequest:
    contact: shapely.Point
    course: shapely.LineString
    road_direction: np.ndarray
    adjacent: tuple["CrossingRequest", ...] = ()
    light_rail: bool = False
    linked_walk: bool = False
    street: bool = False
    walk_link: tuple[shapely.LineString, float] | None = None

    def prepare(self, extent, paving, protected):
        permitted = self.contact.buffer(CONTACT_REACH_M)
        if self.adjacent:
            permitted = shapely.union_all(
                [permitted, *(r.contact.buffer(CONTACT_REACH_M) for r in self.adjacent)]
            )
        reserved = protected.union(paving.difference(permitted))
        track = _track_approaches(self.course, self.contact, extent, reserved)
        return CrossingTrack(*track, self.road_direction) if track is not None else None


def _track_groups(tracks):
    if not tracks:
        return []
    footprints = np.asarray([track.footprint for track in tracks])
    i, j = shapely.STRtree(footprints).query(footprints, "intersects")
    overlap = shapely.area(shapely.intersection(footprints[i], footprints[j])) > 1e-6
    count = len(tracks)
    adjacency = coo_matrix(
        (np.ones(overlap.sum()), (i[overlap], j[overlap])), shape=(count, count)
    )
    groups, labels = connected_components(adjacency, directed=False)
    return [np.flatnonzero(labels == group) for group in range(groups)]


def _linked_tracks(
    requests, extent, paving, protected, *, isolated=False, widen_landings=True
):
    """Fit the rail and paved approaches together across consecutive contacts."""
    requests = [r for request in requests for r in (request, *request.adjacent)]
    by_course = defaultdict(list)
    for request in requests:
        by_course[request.course].append(request)
    if not isolated and len(by_course) == len(requests):
        return ()
    windows = shapely.union_all([r.contact.buffer(CONTACT_REACH_M) for r in requests])
    reserved = protected.union(paving.difference(windows))
    # Include the approach to each crossing so its grade can meet the rail.
    # Keep the pavement edge inside the patch even at branching walkways.
    if widen_landings:
        approaches = (
            paving.intersection(windows).buffer(TRACK_LIFT_M).intersection(windows)
        )
    result = []
    directions = tuple((r.contact, r.road_direction) for r in requests)
    for course, stops in by_course.items():
        first = stops[0]
        fit = _track_approaches(
            course,
            first.contact,
            extent,
            reserved,
            preferred=BALLAST_WIDTH / 2 if widen_landings else PREFERRED_HALF_BED_M,
        )
        if fit is None:
            return ()
        axis, bed, half = fit
        if any(not axis.dwithin(stop.contact, GRID_M) for stop in stops):
            return ()
        if not widen_landings:
            result.append(
                CrossingTrack(
                    axis, bed, half, first.road_direction, crossings=directions
                )
            )
            continue
        zone = axis.buffer(half + TRACK_LIFT_M / ROAD_GRADE, cap_style="flat")
        landings = [
            part
            for part in shapely.get_parts(zone.intersection(approaches))
            if part.intersects(axis)
        ]
        outline = shapely.union_all([bed, *landings])
        if (
            outline.geom_type != "Polygon"
            or not extent.covers(outline)
            or protected.intersects(outline)
        ):
            # The extra landing can hit a neighbouring structure even when
            # the full track and its swept passenger envelope fit.
            if not passenger_path_clear(axis, protected):
                return ()
            result.append(
                CrossingTrack(
                    axis, bed, half, first.road_direction, crossings=directions
                )
            )
            continue
        # A cut against a reservation has no adjoining bed to pin its height.
        free_exit = False
        for side in (-1, 0):
            end = shapely.Point(axis.coords[side])
            if end.dwithin(
                reserved, half + RESERVATION_GAP_M + GRID_M
            ) and not end.dwithin(course.boundary, GRID_M):
                if side == 0:
                    axis = axis.reverse()
                free_exit = True
                break
        result.append(
            CrossingTrack(
                axis,
                outline,
                half,
                first.road_direction,
                free_exit=free_exit,
                crossings=directions,
            )
        )
    return result


def _clear_walk_edge(tail, sidewalk, paving):
    """Shift free knots away from a parallel walk, keeping the tie point fixed."""
    required = TRACK_CORE_HALF_M + RESERVATION_GAP_M
    # Keep the mapped centreline between the running rails.
    if tail.distance(sidewalk) < required - RECIPE.gauge_m / 2:
        return None
    xy = np.asarray(tail.coords).copy()
    free = xy[1:]
    knots = shapely.points(free)
    near = shapely.distance(knots, sidewalk) < required
    if not near.any():
        return None
    edges = shapely.shortest_line(knots[near], sidewalk)
    edge = shapely.get_coordinates(edges)[1::2]
    normal = free[near] - edge
    free[near] = (
        edge + normal * ((required + GRID_M) / np.linalg.norm(normal, axis=1))[:, None]
    )
    aligned = shapely.LineString(xy)
    return aligned if aligned.distance(paving) >= required else None


def _through_shoulder(track, course, extent, paving, protected, *, sidewalk=None):
    """Carry the rail past a tight paved edge without shrinking the car envelope."""
    end = shapely.Point(track.axis.coords[-1])
    half = BALLAST_WIDTH / 2
    clearance = half + RESERVATION_GAP_M
    if not end.dwithin(course, GRID_M) or end.dwithin(
        extent.boundary, track.half_width + RESERVATION_GAP_M + GRID_M
    ):
        return None
    station = course.project(end)
    if course.project(shapely.Point(track.axis.coords[-2])) > station:
        course = course.reverse()
        station = course.length - station
    inner = extent.buffer(-clearance)
    rest = substring(course, station, course.length)
    if rest.geom_type != "LineString" or inner.covers(rest):
        return None
    tail = next(
        (
            part
            for part in shapely.get_parts(rest.intersection(inner))
            if part.geom_type == "LineString" and part.dwithin(end, GRID_M)
        ),
        None,
    )
    if tail is None or not tail.dwithin(inner.boundary, GRID_M):
        return None
    room = tail.distance(paving)
    if room >= clearance:
        return None
    if room < TRACK_CORE_HALF_M + RESERVATION_GAP_M:
        if sidewalk is None:
            return None
        tail = _clear_walk_edge(tail, sidewalk, paving)
        if tail is None:
            return None
    if tail.dwithin(protected, clearance):
        return None
    axis = shapely.LineString([*track.axis.coords, *tail.coords[1:]])
    if not axis.is_simple or not passenger_path_clear(axis, protected):
        return None
    # Check car overhang across the join. Earlier contacts already share
    # their pavement with the rails and are fixed by the crossing fit.
    approach = substring(axis, max(0, track.axis.length - CAR_LENGTH_M), axis.length)
    if not passenger_path_clear(approach, paving.difference(track.footprint)):
        return None
    bed = axis.buffer(half, cap_style="flat", join_style="mitre")
    area = track.footprint.union(bed.difference(paving.buffer(RESERVATION_GAP_M)))
    if (
        area.geom_type != "Polygon"
        or area.intersects(protected)
        or not extent.covers(area)
    ):
        return None
    return replace(track, axis=axis, footprint=area, free_exit=True)


def _paired_turnouts(requests, beds, forks, protected, paving, extent):
    half = BALLAST_WIDTH / 2
    for pivot, members, legs in forks:
        if not all(r.course.dwithin(pivot, GRID_M) for r in requests):
            continue
        # A request can extend beyond the mapped course. Match its contact
        # to a distinct exit instead of comparing the entire centreline.
        exits = [
            {i for i, leg in enumerate(legs) if leg.dwithin(r.contact, GRID_M)}
            for r in requests
        ]
        if not all(exits) or len(exits[0] | exits[1]) < 2:
            continue
        for i in (0, 1):
            main, side = beds[i], beds[1 - i]
            axis = main.axis
            if shapely.Point(axis.coords[-1]).dwithin(pivot, GRID_M):
                axis = axis.reverse()
            if not shapely.Point(axis.coords[0]).dwithin(pivot, GRID_M):
                continue
            request = requests[1 - i]
            clipped = side.axis
            if clipped.project(pivot) > clipped.length / 2:
                clipped = clipped.reverse()
            if not axis.dwithin(clipped, RECIPE.sleeper_length_m + RESERVATION_GAP_M):
                continue
            branch = shared_approach(axis, clipped, request.contact, RECIPE)
            if branch is None:
                continue
            area = branch.buffer(half, cap_style="flat", join_style="mitre")
            if (
                area.geom_type != "Polygon"
                or not extent.covers(area)
                or protected.intersects(area)
            ):
                continue
            extra = area.difference(
                main.footprint.union(side.footprint), grid_size=GRID_M
            )
            if extra.intersection(paving).area > GRID_M:
                continue
            if not all(
                passenger_path_clear(path, protected) for path in (axis, branch)
            ):
                continue
            main = replace(main, axis=axis)
            side = replace(side, axis=branch, footprint=area, half_width=half)
            longer = _through_shoulder(
                main, requests[i].course, extent, paving, protected
            )
            if longer is not None:
                yield (
                    (longer, side),
                    TrackLayout((), (Turnout(members, longer.axis, branch),)),
                )
            yield (main, side), TrackLayout((), (Turnout(members, axis, branch),))


def _build_crossing(
    tracks, roads, paving, vertices, terrain, *, layout=None, tunnels=(), grading=None
):
    axes = np.asarray([track.axis for track in tracks])
    i, j = np.triu_indices(len(tracks), k=1)
    if layout is None and np.any(
        shapely.dwithin(axes[i], axes[j], RECIPE.sleeper_length_m + RESERVATION_GAP_M)
    ):
        return None
    outline = tracks[0].footprint
    if len(tracks) > 1:
        outline = shapely.union_all(
            [track.footprint for track in tracks], grid_size=GRID_M
        )
    if outline.geom_type != "Polygon":
        return None
    panels, contact_pavement = _crossing_pavement(roads, paving, outline)
    surface = fit_crossing_surface(
        tracks,
        outline,
        contact_pavement,
        vertices,
        terrain,
        tunnels=tunnels,
        grading=grading,
    )
    if surface is None:
        return None
    if layout is None:
        products, contact = _meshes(
            surface, outline, tuple(axes), panels, vertices, terrain
        )
        return (
            LevelCrossing(outline, products, tuple(axes), surface, walk_contact=contact)
            if products
            else None
        )
    # Paving stays fixed as trains switch paths. Every exit must have its
    # own unobstructed groove wherever it enters the road surface.
    grooves = _strips(
        layout.axes,
        (RECIPE.gauge_m - FLANGEWAY_WIDTH_M) / 2,
        FLANGEWAY_WIDTH_M,
        contact_pavement,
    )
    # Each branch and finally the through route must be selectable.
    for selected in reversed(range(-1, len(layout.turnouts))):
        hardware = plan_switch_hardware(
            layout,
            layout.axes,
            outline,
            required_positions=tuple(
                (i, i == selected) for i in range(len(layout.turnouts))
            ),
        )
        if hardware is None or hardware.tread.intersects(grooves):
            return None
    products, contact = _meshes(
        surface, outline, layout.axes, panels, vertices, terrain, hardware
    )
    parts = tuple(p for p in products if p[0] in {"rail sleeper", "rail head"})
    if len(parts) != 4:
        return None
    fixed = tuple(p for p in products if p[0] not in {"rail sleeper", "rail head"})
    bed = Mesh(surface.vertices - [0, 0, RAIL_RISE_M], surface.triangles)
    running = layout.running_axes(hardware.positions)
    formation = RailFormation(
        outline,
        np.asarray(running[0].coords),
        SurfaceSampler(bed),
        running_axes=running,
        layout=layout,
    )
    return LevelCrossing(
        outline, fixed, running, surface, (formation, SwitchMeshes(*parts)), contact
    )


def _stock_reservations(stock, paving, edge_contacts):
    stops = tuple(
        (request.contact, request.road_direction)
        for requests in edge_contacts.values()
        for request in requests
        if stock.dwithin(request.contact, GRID_M)
    )
    if stops:
        windows = shapely.union_all(
            [point.buffer(CONTACT_REACH_M) for point, _ in stops]
        )
        yield paving.difference(windows), stops
    yield paving, ()


def _switch_tracks(joined, axis, forks, extent, protected, paving, edge_contacts):
    for side in (0, -1):
        turn = forks.get(axis.coords[side])
        if turn is None:
            continue
        main = joined.axis if side == 0 else joined.axis.reverse()
        half = BALLAST_WIDTH / 2
        for road, stops in _stock_reservations(turn.stock, paving, edge_contacts):
            branch = stock_exit(
                main,
                turn,
                extent,
                protected.union(road),
                half + RESERVATION_GAP_M + GRID_M,
            )
            if branch is None or any(
                not branch.dwithin(point, GRID_M) for point, _ in stops
            ):
                continue
            outline = branch.buffer(half, cap_style="flat", join_style="mitre")
            if outline.geom_type != "Polygon" or outline.intersects(protected):
                continue
            if outline.difference(joined.footprint, grid_size=GRID_M).intersects(road):
                continue
            if not passenger_path_clear(branch, protected) or not passenger_path_clear(
                main, protected
            ):
                continue
            layout = TrackLayout((), (Turnout(turn.members, main, branch),))
            yield (
                layout,
                CrossingTrack(
                    branch, outline, half, joined.road_direction, crossings=stops
                ),
            )


def _local_crossings(
    graph, project, courses, local, carriageways, roads, design_for, gaps
):
    """Fit transverse public paths and recover local road crossings at rail knots."""
    heavy = (
        surface_rail_courses(graph, project, source_only=True)
        if graph.rail_geometry is not None
        else courses
    )
    lines = [
        line
        for nodes, line in heavy
        if nodes[0].domain == ("rail", 0, "", "", False) and local.intersects(line)
    ]
    first_light = len(lines)
    # Use only open light rail. Plaza tracks already own their paving.
    for nodes, line in courses:
        if nodes[0].domain == ("light_rail", 0, "", "", False) and local.intersects(
            line
        ):
            design = design_for(line)
            if design is not None and design.track == RECIPE:
                lines.append(line)
    if not lines:
        return
    index = shapely.STRtree(lines)
    path_requests = []
    walks = defaultdict(list)
    short = defaultdict(list)
    nearby = defaultdict(list)
    street_nodes = {
        item.road for item in graph.contacts if item.rail.domain[0] == "light_rail"
    }
    for path in graph.paths:
        attrs = path.attributes
        if attrs.domain != ("land", 0, "", "", False):
            continue
        is_path = attrs.kind == "path"
        surface = carriageways
        if is_path:
            tags = dict(attrs.tags)
            subclass = tags.get("subclass", "")
            mode = "bicycle" if subclass == "cycleway" else "walk"
            if mode not in attrs.public_modes or subclass not in {
                "cycleway",
                "",
                "path",
                "footway",
                "pedestrian",
                "crossing",
            }:
                continue
            surface = roads.get(path_material(tags))
        elif attrs.kind not in {"minor", "service", "track", "tertiary", "secondary"}:
            continue
        if surface is None or surface.is_empty:
            continue
        points = project(*np.asarray([geography(n.point) for n in path.nodes]).T)
        road = shapely.LineString(points)
        if is_path and first_light < len(lines):
            group = mode, path_material(tags)
            walks[group].append(road)
        for i in index.query(road, "crosses"):
            line = lines[i]
            contact = line.intersection(road)
            if contact.geom_type != "Point":
                for point in shapely.get_parts(contact):
                    if (
                        point.geom_type == "Point"
                        and local.covers(point)
                        and surface.covers(point)
                    ):
                        gaps.setdefault(point.coords[0], "multiple_intersections")
                continue
            if not local.covers(contact) or not surface.covers(contact):
                continue
            gaps.setdefault(contact.coords[0], "unconfirmed_intersection")
            direction = transverse_direction(
                line, road, contact, CONTACT_REACH_M, PREFERRED_HALF_BED_M
            )
            if i >= first_light and not is_path:
                # One shared road node can anchor the adjacent parallel track.
                if direction is not None and any(
                    node in street_nodes
                    and contact.dwithin(shapely.Point(xy), CONTACT_REACH_M)
                    for node, xy in zip(path.nodes, points, strict=True)
                ):
                    yield CrossingRequest(
                        contact, line, direction, light_rail=True, street=True
                    )
                continue
            if direction is None and is_path:
                if i >= first_light:
                    short[group].append((road, line, contact))
                else:
                    # A footway can turn along the track just beyond the bed.
                    direction = transverse_direction(
                        line,
                        road,
                        contact,
                        2 * PREFERRED_HALF_BED_M,
                        PREFERRED_HALF_BED_M,
                    )
            if direction is not None:
                request = CrossingRequest(
                    contact,
                    line,
                    direction,
                    light_rail=i >= first_light,
                    walk_link=(road, at_grade_width(tags))
                    if is_path and mode == "walk" and len(points) == 2
                    else None,
                )
                if is_path:
                    path_requests.append(request)
                else:
                    nearby[line].append(request)
            if is_path or attrs.kind in {"tertiary", "secondary"}:
                continue
            knots = shapely.MultiPoint(list(line.coords)[1:-1])
            if not knots.dwithin(contact, RECIPE.gauge_m / 2):
                if attrs.kind == "service":
                    # A yard road may turn immediately after clearing the ballast.
                    across = transverse_direction(
                        line,
                        road,
                        contact,
                        2 * PREFERRED_HALF_BED_M,
                        PREFERRED_HALF_BED_M,
                    )
                    if across is not None:
                        yield CrossingRequest(contact, line, across)
                continue
            station = road.project(contact)
            delta = np.diff(points, axis=0)
            stations = np.r_[0, np.cumsum(np.linalg.norm(delta, axis=1))]
            if np.min(abs(stations - station)) <= GRID_M:
                continue
            segment = delta[np.searchsorted(stations, station) - 1]
            yield CrossingRequest(contact, line, segment / np.linalg.norm(segment))

    for group, candidates in short.items():
        chains = shapely.line_merge(shapely.MultiLineString(walks[group]))
        tree = shapely.STRtree(shapely.get_parts(chains))
        for road, line, contact in candidates:
            for k in tree.query(road, "covered_by"):
                chain = tree.geometries[k]
                if (
                    chain.length <= road.length
                    or not chain.is_simple
                    or chain.is_closed
                ):
                    continue
                direction = transverse_direction(
                    line, chain, contact, CONTACT_REACH_M, PREFERRED_HALF_BED_M
                )
                if direction is not None:
                    yield CrossingRequest(
                        contact, line, direction, light_rail=True, linked_walk=True
                    )
                    break

    for request in path_requests:
        adjacent = tuple(
            r
            for r in nearby[request.course]
            if r.contact.dwithin(
                request.contact, CONTACT_REACH_M + PREFERRED_HALF_BED_M
            )
        )
        yield replace(request, adjacent=adjacent)


def _walk_continuations(direct, linked, extend):
    """Locate walk crossings on the unique continuation through a rail fork."""
    if not linked:
        return {}
    index = shapely.STRtree([r.contact for r in linked])
    found = {}
    for course in dict.fromkeys(r.course for r in direct):
        for line in (course, course.reverse()):
            longer = extend(line, line.length + CONTACT_REACH_M)
            if longer.length <= line.length:
                continue
            tail = substring(longer, line.length, longer.length)
            for i in index.query(tail, "dwithin", GRID_M):
                request = linked[i]
                if tail.intersection(request.course).length > GRID_M:
                    found.setdefault(course, []).append(request)
    return found


def _light_rail_beds(
    requests, extent, paving, protected, extend, continuations, carriageways
):
    """Keep the full open courses between obstacles, including parallel tracks."""
    half = BALLAST_WIDTH / 2
    by_course = defaultdict(list)
    windows = []
    for request in requests:
        by_course[request.course].append(request)
        if not request.street:
            windows.append(request.contact.buffer(2 * PREFERRED_HALF_BED_M))
            continue
        # A junction may run beside a track beyond the transverse approach.
        overlap = carriageways.intersection(
            request.course.buffer(half + RESERVATION_GAP_M)
        )
        windows.extend(
            part.buffer(GRID_M)
            for part in shapely.get_parts(overlap)
            if part.covers(request.contact)
        )
    if continuations:
        openings = [
            r.contact.buffer(CONTACT_REACH_M).intersection(
                r.course.buffer(half + RESERVATION_GAP_M)
            )
            for stops in continuations.values()
            for r in stops
        ]
        paving = paving.difference(shapely.union_all(openings))
    outside = paving.difference(shapely.union_all(windows))
    reserved = protected.union(outside)
    room = extent.buffer(-half).difference(reserved.buffer(half))
    for course, stops in by_course.items():
        through = course in continuations
        stops.extend(continuations.get(course, ()))
        original = course
        extensions = []
        for reverse in (False, True):
            oriented = course.reverse() if reverse else course
            if room.contains(shapely.Point(oriented.coords[-1])):
                longer = extend(oriented, oriented.length + CONTACT_REACH_M)
                if longer.length > oriented.length:
                    extensions.append(substring(longer, oriented.length, longer.length))
                    course = longer.reverse() if reverse else longer

        corridor, obstacles = room, reserved
        if through or (requests[0].linked_walk and len(stops) > 1):
            # Embed a bordering plaza edge along a confirmed through route.
            # For isolated walk links keep both running heads clear.
            path = course if through else original
            clearance = GRID_M if through else RECIPE.gauge_m / 2 + RAIL_HEAD_WIDTH_M
            edge = outside.intersection(path.buffer(half + RESERVATION_GAP_M))
            shoulder = shapely.union_all(
                [
                    part
                    for part in shapely.get_parts(edge)
                    if part.distance(path) > clearance and part.disjoint(carriageways)
                ]
            )
            if not shoulder.is_empty:
                obstacles = protected.union(outside.difference(shoulder.buffer(GRID_M)))
                corridor = extent.buffer(-half).difference(obstacles.buffer(half))
        for extra in extensions:
            corridor = corridor.union(
                extra.buffer(half)
                .difference(obstacles.buffer(half - RESERVATION_GAP_M))
                .intersection(extent.buffer(-half))
            )
        # Preserve line contacts for distance, but overlay only the area reservations.
        occupied = polygonal_area(obstacles)
        for axis in shapely.get_parts(course.intersection(corridor)):
            if axis.geom_type != "LineString":
                continue
            hits = [r for r in stops if axis.dwithin(r.contact, GRID_M)]
            contacts = tuple((r.contact, r.road_direction) for r in hits)
            width = min(half, axis.distance(obstacles))
            outline = axis.buffer(width, cap_style="flat", join_style="mitre")
            if (
                outline.geom_type == "Polygon"
                and outline.intersection(occupied).area <= GRID_M
            ):
                yield CrossingTrack(
                    axis,
                    outline,
                    width,
                    stops[0].road_direction,
                    crossings=contacts,
                    grade=TRAM_GRADE_LIMIT,
                    walk_link=hits[0].walk_link if len(hits) == 1 else None,
                )


def _rounded_bed(bed, pavement, obstacles):
    curve = round_exit_bends(bed.axis, BALLAST_WIDTH, region=pavement)
    if (
        curve is not bed.axis
        and bed.footprint.buffer(GRID_M).covers(
            curve.buffer(TRACK_CORE_HALF_M, cap_style="flat", join_style="mitre")
        )
        and passenger_path_clear(curve, obstacles)
    ):
        return replace(bed, axis=curve)
    return bed


def _paired_walk_beds(first, second, extent, pavement, blocked, carriageways):
    """Join two separated ballast strips only along an existing paved walk."""
    if len(first.crossings) != 1 or len(second.crossings) != 1:
        return None
    a, u = first.crossings[0]
    b, v = second.crossings[0]
    link = shapely.LineString([a, b])
    if link.length > 2 * PREFERRED_HALF_BED_M or link.length < RECIPE.sleeper_length_m:
        return None
    direction = np.subtract(b.coords[0], a.coords[0]) / link.length
    if min(abs(direction @ u), abs(direction @ v)) < 0.99:
        return None
    strip = link.buffer(TRACK_CORE_HALF_M, cap_style="flat")
    if (
        not pavement.covers(link)
        or strip.intersects(blocked)
        or strip.intersects(carriageways)
    ):
        return None
    join = strip.intersection(pavement, grid_size=GRID_M)
    pair = []
    for bed in (first, second):
        axis = bed.axis
        for end in (0, -1):
            point = shapely.Point(axis.coords[end])
            if point.distance(extent.boundary) <= bed.half_width + GRID_M:
                bed = replace(
                    bed, axis=axis if end == -1 else axis.reverse(), free_exit=True
                )
                break
        pair.append(
            replace(
                bed, walk=True, footprint=bed.footprint.union(join, grid_size=GRID_M)
            )
        )
    return pair if any(b.free_exit for b in pair) else None


def _walk_end_options(pair):
    """Preserve as many isolated bed end datums as the walk allows."""
    ends = [
        (i, side)
        for i, bed in enumerate(pair)
        for side in (0, -1)
        if side == 0 or not bed.free_exit
    ]
    for count in range(len(ends) + 1):
        for released in combinations(ends, count):
            yield tuple(
                replace(
                    bed,
                    free_start=(i, 0) in released,
                    free_exit=bed.free_exit or (i, -1) in released,
                )
                for i, bed in enumerate(pair)
            )


def _through_walk_beds(beds):
    """Reserve through tracks before competing spurs at inferred walk crossings."""
    through = []
    for group in _track_groups(beds):
        selected = []
        candidates = (beds[i] for i in group if beds[i].crossings)
        for bed in sorted(candidates, key=lambda b: b.axis.length, reverse=True):
            if not any(
                bed.axis.dwithin(b.axis, RECIPE.sleeper_length_m + RESERVATION_GAP_M)
                for b in selected
            ):
                selected.append(bed)
        through.extend(selected)
    return through


def _reaches_boundary(oriented, axis, extent, half_width):
    return (
        oriented.length > axis.length
        and shapely.Point(oriented.coords[0]).dwithin(
            shapely.Point(axis.coords[0]), GRID_M
        )
        and extent.boundary.distance(shapely.Point(oriented.coords[-1]))
        <= half_width + RESERVATION_GAP_M + GRID_M
    )


def _through_track(track, request, extent, paving, fixed, exits, roads):
    inner = extent.buffer(-BALLAST_WIDTH / 2 - RESERVATION_GAP_M)
    open_area = request.contact.buffer(CONTACT_REACH_M)
    for reverse in (True, False):
        axis = track.axis.reverse() if reverse else track.axis
        choices = []
        for line in through_axes(axis, exits, inner, RECIPE):
            extension = substring(line, axis.length, line.length)
            permitted = shapely.union_all(
                [open_area, *crossing_windows(extension, roads, CONTACT_REACH_M)]
            )
            reserved = fixed.union(paving.difference(permitted))
            path = line.reverse() if reverse else line
            result = _track_approaches(path, request.contact, extent, reserved)
            if result is None:
                continue
            candidate = CrossingTrack(*result, request.road_direction)
            oriented = candidate.axis.reverse() if reverse else candidate.axis
            if _reaches_boundary(oriented, axis, extent, candidate.half_width):
                choices.append((candidate, permitted))
        if len(choices) == 1:
            track, open_area = choices[0]
    return track


def _placed_crossings(placed, gaps, local):
    """Resolve contacts carried by another approach or a selectable switch exit."""
    if gaps and placed:
        tracks = shapely.STRtree(
            [
                axis
                for panel in placed
                for axis in (
                    panel.axes if panel.switch is None else panel.switch[0].layout.axes
                )
            ]
        )
        locations = list(gaps)
        matched, _ = tracks.query(
            shapely.points(locations), "dwithin", ALIGNMENT_ALLOWANCE_M
        )
        for index in np.unique(matched):
            point = locations[index]
            if gaps[point] != "missing_pavement":
                del gaps[point]
    if gaps:
        boundary = local.boundary
        for point, reason in gaps.items():
            if boundary.dwithin(shapely.Point(point), CONTACT_REACH_M):
                gaps[point] = f"near_crop_{reason}"
    return tuple(placed)


def plan_level_crossings(
    graph,
    project,
    courses,
    extent,
    roads,
    blocked,
    vertices,
    quads,
    *,
    tunnels=(),
    station_surfaces=None,
    gaps=None,
    design_for=default_rail_design,
):
    gaps = {} if gaps is None else gaps
    contacts = [item for item in graph.contacts if item.rail.domain[0] == "rail"]
    if not courses:
        return ()
    by_node = defaultdict(list)
    relevant = {item.rail for item in contacts}
    for nodes, line in courses:
        for node in relevant.intersection(nodes):
            by_node[node].append(line)
    carriageways = carriageway_footprint(roads)
    local = extent.buffer(-BALLAST_WIDTH / 2 - RESERVATION_GAP_M)
    inferred = tuple(
        _local_crossings(
            graph, project, courses, local, carriageways, roads, design_for, gaps
        )
    )
    if not contacts and not inferred:
        return _placed_crossings((), gaps, local)
    paving = shapely.union_all(list(roads.values()), grid_size=GRID_M)
    permanent = shapely.union_all(
        [
            *blocked,
            *(t.openings if t.covered is not None else t.footprint for t in tunnels),
        ]
    )
    covers = tuple(t for t in tunnels if t.covered is not None)
    fixed = (
        shapely.union_all([permanent, *(t.footprint for t in covers)])
        if covers
        else permanent
    )
    requests = []
    deferred = defaultdict(list)
    edge_contacts = defaultdict(list)

    def defer(request):
        if any(t.footprint.dwithin(request.contact, CONTACT_REACH_M) for t in covers):
            deferred[request.course].append(request)
        elif local.boundary.dwithin(request.contact, CONTACT_REACH_M):
            edge_contacts[request.course].append(request)

    for item in contacts:
        arms = by_node[item.rail]
        xy = project(*np.asarray([geography(item.rail.point)]).T)[0]
        contact = shapely.Point(xy)
        if not local.covers(contact):
            continue
        if len(arms) != 1:
            gaps[contact.coords[0]] = "ambiguous_track" if arms else "missing_track"
            continue
        if not carriageways.covers(contact):
            gaps[contact.coords[0]] = "missing_pavement"
            continue
        direction = _pavement_direction(graph, item.road, project)
        if direction is None:
            gaps[contact.coords[0]] = "ambiguous_road"
            continue
        request = CrossingRequest(contact, arms[0], direction)
        gaps[contact.coords[0]] = "unfitted_approach"
        if (track := request.prepare(extent, paving, fixed)) is not None:
            requests.append((request, track))
        else:
            defer(request)
    extended = set()
    extend = None
    light = [r for r in inferred if r.light_rail]
    for request in inferred:
        gaps[request.contact.coords[0]] = "unfitted_approach"
        if request.light_rail:
            continue
        if any(
            old.course.dwithin(request.contact, GRID_M)
            and request.contact.dwithin(old.contact, CONTACT_REACH_M)
            for old, _ in requests
        ):
            continue
        track = request.prepare(extent, paving, fixed)
        if track is None:
            defer(request)
            continue
        if extend is None:
            extend = ground_rail_extensions(graph, project)
        for reverse in (True, False):
            axis = track.axis.reverse() if reverse else track.axis
            longer = extend(axis, axis.length + CONTACT_REACH_M)
            if longer.length <= axis.length:
                continue
            trial = CrossingRequest(
                request.contact,
                longer.reverse() if reverse else longer,
                request.road_direction,
            )
            candidate = trial.prepare(extent, paving, fixed)
            if candidate is None:
                continue
            oriented = candidate.axis.reverse() if reverse else candidate.axis
            if (
                _reaches_boundary(oriented, axis, extent, candidate.half_width)
                or oriented.length >= longer.length - GRID_M
            ):
                extended.add(len(requests))
                track = candidate
        requests.append((request, track))
    if not requests and not deferred and not light:
        return _placed_crossings((), gaps, local)
    for request, _ in requests:
        gaps[request.contact.coords[0]] = "unfitted_surface"
    candidates, tracks = zip(*requests, strict=True) if requests else ((), ())
    terrain = shapely.STRtree(shapely.polygons(vertices[terrain_triangles(quads), :2]))
    placed = []
    protected = fixed
    exits = routes = mapped = None
    reservations = shapely.STRtree([track.footprint for track in tracks])

    def fit_group(beds, obstacles, bores=(), pavement=paving, *, layout=None):
        candidates = [beds]
        if (
            layout is None
            and not bores
            and (len(beds) == 1 or all(b.walk for b in beds))
        ):
            rounded = tuple(_rounded_bed(b, pavement, obstacles) for b in beds)
            if any(x is not y for x, y in zip(rounded, beds, strict=True)):
                candidates.insert(0, rounded)
        for candidate in candidates:
            # Only commit changes to the shared terrain after both routes fit.
            datum = (
                crossing_embankment(
                    candidate, bores, vertices, quads, obstacles, CONTACT_REACH_M
                )
                if bores
                else vertices.copy()
            )
            fitted = _build_crossing(
                candidate,
                roads,
                pavement,
                datum,
                terrain,
                layout=layout,
                tunnels=bores,
                grading=None if bores else (quads, obstacles),
            )
            if fitted is not None:
                if datum is not vertices:
                    vertices[:, 2] = datum[:, 2]
                return fitted
        return None

    pending = set(range(len(tracks)))

    def fit_exit(track, course, own):
        for axis in (track.axis, track.axis.reverse()):
            longer = _through_shoulder(
                replace(track, axis=axis),
                course,
                extent,
                paving,
                protected,
                sidewalk=roads.get("sidewalk"),
            )
            if longer is None:
                continue
            added = longer.footprint.difference(track.footprint.buffer(GRID_M))
            if any(
                i in pending and i not in own
                for i in reservations.query(added, "intersects")
            ):
                continue
            fitted = fit_group((longer,), protected)
            if fitted is not None:
                return fitted
        return None

    groups = _track_groups(tracks)
    # One route can span disjoint approach footprints. Fit it before
    # individual spurs reserve the space needed for its vertical curve.
    by_course = defaultdict(list)
    for group_id, group in enumerate(groups):
        for i in group:
            by_course[candidates[i].course].append((group_id, i))
    for entries in sorted(by_course.values(), key=len, reverse=True):
        if entries[0][0] == entries[-1][0]:
            continue
        indices = [i for _, i in entries]
        stops = [candidates[i] for i in indices]
        linked = _linked_tracks(stops, extent, paving, protected)
        if not linked or not passenger_path_clear(linked[0].axis, protected):
            continue
        crossing = fit_exit(linked[0], stops[0].course, indices)
        if crossing is None:
            crossing = fit_group(linked, protected)
        if crossing is not None:
            pending.difference_update(indices)
            placed.append(crossing)
            protected = protected.union(crossing.footprint)

    def overlaps_pending(area):
        # Earlier groups have either become protected geometry or failed.
        return any(i in pending for i in reservations.query(area, "intersects"))

    for members in groups:
        group = [i for i in members if i in pending]
        pending.difference_update(group)
        selected = []
        for i in group:
            track = tracks[i]
            if protected.intersection(track.footprint).area > 1e-6:
                track = candidates[i].prepare(extent, paving, protected)
            if track is not None:
                selected.append(track)
        if not selected:
            continue
        crossing = None
        if len(group) == 1:
            base = selected[0]
            extra = ()
            if exits is None:
                exits, forks = boundary_exits(courses, extent, design_for, RECIPE)
            axis = selected[0].axis
            if axis.coords[0] in exits or axis.coords[-1] in exits:
                if routes is None:
                    routes = crossing_roads(graph, project)
                joined = _through_track(
                    selected[0],
                    candidates[group[0]],
                    extent,
                    paving,
                    protected,
                    exits,
                    routes,
                )
                if joined is not selected[0] and not overlaps_pending(joined.footprint):
                    for layout, stock in _switch_tracks(
                        joined, axis, forks, extent, protected, paving, edge_contacts
                    ):
                        if overlaps_pending(stock.footprint):
                            continue
                        crossing = _build_crossing(
                            (joined, stock),
                            roads,
                            paving,
                            vertices,
                            terrain,
                            layout=layout,
                        )
                        if crossing is not None:
                            extra = (stock,)
                            break
                    if crossing is None:
                        crossing = _build_crossing(
                            (joined,), roads, paving, vertices, terrain
                        )
                    if crossing is not None:
                        base = joined
            if mapped is None:
                mapped = tuple(mapped_forks(courses, extent, design_for, RECIPE))
            if mapped:
                if extend is None:
                    extend = ground_rail_extensions(graph, project)
                if routes is None:
                    routes = crossing_roads(graph, project)
                previous = crossing.switch[0].layout if extra else None
                for proposal, path in mapped_layouts(
                    base.axis,
                    previous,
                    mapped,
                    local.buffer(-GRID_M),
                    RECIPE,
                    extend,
                    protected,
                ):
                    area = branch_footprint(
                        path,
                        base.footprint,
                        protected,
                        paving,
                        routes,
                        CONTACT_REACH_M,
                        RESERVATION_GAP_M,
                    )
                    if area is None or overlaps_pending(area):
                        continue
                    side = CrossingTrack(
                        path,
                        area,
                        BALLAST_WIDTH / 2,
                        base.road_direction,
                        free_exit=True,
                    )
                    candidate = _build_crossing(
                        (base, *extra, side),
                        roads,
                        paving,
                        vertices,
                        terrain,
                        layout=proposal,
                    )
                    if candidate is not None:
                        crossing = candidate
                        break
        if crossing is None:
            current = [candidates[i] for i in group]
            courses_in_group = dict.fromkeys(c.course for c in current)
            extra = [r for course in courses_in_group for r in deferred.get(course, ())]
            # Only a full interior approach on the same course may carry a
            # clipped contact. Keep the regular fit as a fallback.
            edge = [
                r for course in courses_in_group for r in edge_contacts.get(course, ())
            ]
            attempts = []
            if edge:
                attempts.append(([*current, *edge], protected, (), False))
            if extra:
                locked = shapely.union_all([permanent, *(c.footprint for c in placed)])
                attempts.append(([*current, *extra], locked, covers, True))
            if len(current) > 1 or current[0].adjacent:
                attempts.append((current, protected, (), True))
            for stops, obstacles, bores, widen in attempts:
                linked = _linked_tracks(
                    stops, extent, paving, obstacles, widen_landings=widen
                )
                if not linked or any(
                    overlaps_pending(track.footprint) for track in linked
                ):
                    continue
                crossing = fit_group(linked, obstacles, bores)
                if crossing is not None:
                    break
        if crossing is None and len(group) == 1:
            crossing = fit_exit(selected[0], current[0].course, group)
        if crossing is None:
            crossing = fit_group(selected, protected)
        if (
            crossing is None
            and len(selected) == len(group) == 2
            and len(courses_in_group) == 2
        ):
            if mapped is None:
                mapped = tuple(mapped_forks(courses, extent, design_for, RECIPE))
            for pair, layout in _paired_turnouts(
                current, selected, mapped, protected, paving, extent
            ):
                if any(overlaps_pending(t.footprint) for t in pair):
                    continue
                crossing = fit_group(pair, protected, layout=layout)
                if crossing is not None:
                    break
        if crossing is not None:
            placed.append(crossing)
            protected = protected.union(crossing.footprint)
        elif len(group) > 1 or group[0] in extended:
            for i in group:
                track = candidates[i].prepare(extent, paving, protected)
                if track is None:
                    continue
                crossing = fit_group((track,), protected)
                if crossing is not None:
                    placed.append(crossing)
                    protected = protected.union(crossing.footprint)
    # A bore can occupy the only crossing on a course. Group overlapping
    # approaches across parallel tracks before fitting the shared pavement.
    isolated = deferred.keys() - {c.course for c in candidates}
    if isolated:
        locked = shapely.union_all([permanent, *(c.footprint for c in placed)])
        beds = [
            bed
            for course, stops in deferred.items()
            if course in isolated
            for bed in _linked_tracks(stops, extent, paving, locked, isolated=True)
        ]
        for group in _track_groups(beds):
            crossing = fit_group([beds[i] for i in group], locked, covers)
            if crossing is not None:
                placed.append(crossing)
                locked = locked.union(crossing.footprint)
    if not light:
        return _placed_crossings(placed, gaps, local)
    locked = shapely.union_all([fixed, *(c.footprint for c in placed)])
    extend = ground_rail_extensions(graph, project, kind="transit", mode="light_rail")
    for linked in (False, True):
        selected = [r for r in light if r.linked_walk == linked]
        if not selected:
            continue
        pavement, reserved = paving, locked
        continuations = {}
        if not linked:
            continuations = _walk_continuations(
                selected, [r for r in light if r.linked_walk], extend
            )
        if (linked or continuations) and station_surfaces is not None:
            platforms, station_walks = station_surfaces
            pavement = carriageways.union(station_walks)
            # Fitted platform edges may coincide with the ballast edge.
            reserved = locked.union(platforms.buffer(-RAIL_CONTACT_TOLERANCE_M))
        beds = tuple(
            _light_rail_beds(
                selected,
                extent,
                pavement,
                reserved,
                extend,
                continuations,
                carriageways,
            )
        )
        if linked:
            beds = _through_walk_beds(beds)
        groups = _track_groups(beds)
        paired = set()
        for index, group in enumerate(groups):
            if index in paired:
                continue
            # Adjacent track may share ballast even when it misses the walkway.
            shared = [beds[i] for i in group]
            if not any(bed.crossings for bed in shared):
                continue
            crossing = None
            if len(shared) == 1:
                for j in range(index + 1, len(groups)):
                    if j in paired or len(groups[j]) != 1:
                        continue
                    other = beds[groups[j][0]]
                    pair = _paired_walk_beds(
                        shared[0], other, extent, pavement, locked, carriageways
                    )
                    if pair:
                        for trial in _walk_end_options(pair):
                            crossing = fit_group(trial, locked, pavement=pavement)
                            if crossing is not None:
                                break
                        if crossing is not None:
                            paired.add(j)
                            shared = pair
                            break
            for bed in shared:
                for point, _ in bed.crossings:
                    gaps[point.coords[0]] = "unfitted_surface"
            if crossing is None:
                crossing = fit_group(shared, locked, pavement=pavement)
            if crossing is not None:
                placed.append(crossing)
                locked = locked.union(crossing.footprint)
    return _placed_crossings(placed, gaps, local)
