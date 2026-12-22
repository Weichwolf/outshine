"""Assemble closed slabs and edge guards for mapped bank-to-bank bridges."""

from collections import defaultdict
from dataclasses import dataclass, replace
from functools import cache, partial
from itertools import pairwise

import numpy as np
import shapely
from shapely.affinity import affine_transform

from outshine.architecture.transport.balanced_cantilever import (
    BalancedCantilever,
    cantilever_deck_outline,
    cantilever_foundations,
    cantilever_surfaces,
    draw_cantilever_steel,
    fit_mapped_cantilever,
)
from outshine.architecture.transport.bridge_junctions import (
    BANK_OVERLAY_GRID_M,
    BANK_SHOULDER_M,
    bridge_path_tags,
    bridge_routes,
    complete_bank_contacts,
    merge_bridge_context,
    route_with_banks,
)
from outshine.architecture.transport.bridge_lane_layout import (
    ApproachRoads,
    BridgeRoadPaint,
    mapped_deck_lanes,
)
from outshine.architecture.transport.bridge_truss import draw_open_truss
from outshine.architecture.transport.bridgehead_recipe import BridgeheadRecipe
from outshine.architecture.transport.deck_grades import section_deck_edge
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.pavement_paint import draw_projected_paint
from outshine.architecture.transport.rail_parameters import (
    BALLAST_WIDTH,
    TRAM_BED_WIDTH_M,
    TRAM_GRADE_LIMIT,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.route_class import route_class
from outshine.architecture.transport.route_graph import NON_PUBLIC
from outshine.architecture.transport.stair_bridge_arch import ARCH_STONE
from outshine.architecture.transport.stair_guards import MAX_GUARD_INFILL_SPACING_M
from outshine.architecture.transport.stepped_bridge import (
    RAMP_RAIL_RADIUS_M,
    SOFFIT_DEPTH_M,
    StairRoute,
    SteppedBridge,
    bridge_frame,
    local_deck,
    ramp_footprints,
    stepped_route,
)
from outshine.architecture.transport.stone_balustrades import (
    BALUSTRADE_STONE,
    CAP_BOTTOM_M,
    CAP_TOP_M,
    PLINTH_TOP_M,
    stone_guard_runs,
)
from outshine.architecture.transport.tram_routes import linked_tram_routes, tram_network
from outshine.architecture.transport.water_span import (
    StairRampRetrofit,
    WaterSpan,
    crosses_water,
    fit_camber,
    fit_connected_span,
    solve_water_span,
)
from outshine.geometry.mesh_buffers import cap_coordinates
from outshine.geometry.mesh_members import circular_sweep, rectangular_member
from outshine.geometry.polygons import polygons
from outshine.terrain.ground_surface import (
    ROAD_WIDTH,
    at_grade_routes,
    clip_route_areas,
    path_material,
    path_width,
    route_area,
)
from outshine.terrain.support_products import DeckFaces
from outshine.water.navigation import navigation_axes

STAIR_SOFFIT_THICKNESS = 0.40
SOFFIT_EDGE_MARGIN = 0.22
ROAD_GUARD_SHOULDER_M = 0.26
GUARD_CONTACT_M = 2e-6
GUARD_INSET_M = 0.08
GUARD_BAR_WIDTH_M = 0.032
GUARD_POST_HALF_WIDTH_M = 0.036
GUARD_POST_SPACING_M = 1.8
DECK_EDGE_ALIGNMENT = 0.72
FOOTING_EMBED_M = 3.0
RAMP_PLATE = "non-slip steel plate"
RAMP_HANDRAIL = "stainless steel"


def unclaimed_bridge_outline(outline, fitted_deck, carried_rails):
    if fitted_deck is None and carried_rails is None:
        return outline
    remaining = []
    for part in polygons(outline):
        if fitted_deck is not None and part.intersection(fitted_deck).area > 1e-6:
            continue
        if carried_rails is not None:
            routes = carried_rails.geometries[carried_rails.query(part, "intersects")]
            interior = shapely.difference(
                shapely.intersection(routes, part), part.boundary
            )
            if (shapely.length(interior) >= BALLAST_WIDTH).any():
                continue
        remaining.append(part)
    return shapely.union_all(remaining)


def cap_mesh(polygon, height, sections=None):
    pieces = polygon if sections is None else shapely.intersection(polygon, sections)
    xy = cap_coordinates(pieces)
    return np.column_stack((xy, height(xy))), np.arange(len(xy)).reshape(-1, 3)


def _slab_sections(polygon, span):
    bounds = shapely.get_coordinates(polygon) - span.origin
    stations = bounds @ span.direction
    cross = span.direction[::-1] * [-1, 1]
    lateral = bounds @ cross
    first, last = stations.min() - 1, stations.max() + 1
    breaks = span.deck_breaks()
    ends = np.r_[first, breaks[(first < breaks) & (breaks < last)], last]
    corners = np.stack(
        [
            ends[:-1, None] * span.direction + (lateral.min() - 1) * cross,
            ends[1:, None] * span.direction + (lateral.min() - 1) * cross,
            ends[1:, None] * span.direction + (lateral.max() + 1) * cross,
            ends[:-1, None] * span.direction + (lateral.max() + 1) * cross,
        ],
        axis=1,
    )
    return shapely.polygons(corners + span.origin)


def slab_walls(meshes, material, polygon, height, thickness, *, span=None):
    for part in shapely.get_parts(shapely.orient_polygons(polygon)):
        for ring in (part.exterior, *part.interiors):
            xy = section_deck_edge(np.asarray(ring.coords), span)
            top = np.column_stack((xy, height(xy)))
            count = len(xy)
            a = np.arange(count - 1)
            sides = np.column_stack(
                (a, a + count, a + 1, a + 1, a + count, a + count + 1)
            )
            meshes.add(
                material,
                np.vstack((top, top - [0, 0, thickness])),
                sides.reshape(-1, 3),
            )


def slab(
    meshes,
    material,
    polygon,
    height,
    thickness,
    *,
    paved=None,
    pedestrian=None,
    walk_surfaces=(),
    recess=None,
    recess_thickness=STAIR_SOFFIT_THICKNESS,
    span=None,
    paint=None,
    top_holes=None,
    tram_courses=(),
):
    polygon = shapely.orient_polygons(polygon)
    sections = _slab_sections(polygon, span) if span is not None else None
    cap = partial(cap_mesh, height=height, sections=sections)
    top, faces = cap(polygon)
    surfaces = []
    remaining = polygon if top_holes is None else polygon.difference(top_holes)
    if tram_courses:
        from .tram_rails import (
            FLANGEWAY_DEPTH_M,
            draw_embedded_tram_surface,
            tram_rail_regions,
        )

        heads, grooves = tram_rail_regions(tram_courses, remaining)
        draw_embedded_tram_surface(meshes, "tram rail", *cap(heads), heads)
        floor, triangles = cap(grooves)
        meshes.add("tram flangeway", floor - [0, 0, FLANGEWAY_DEPTH_M], triangles)
        remaining = remaining.difference(grooves)
    for surface, area in (("road", paved), ("paving", pedestrian), *walk_surfaces):
        if area is not None and not area.is_empty:
            assigned = remaining.intersection(area)
            remaining = remaining.difference(assigned)
            if assigned.area > 0:
                surfaces.append((surface, assigned))
    if not surfaces and top_holes is None and not tram_courses:
        meshes.add(material, top, faces)
    else:
        meshes.add(material, *cap(remaining))
        for surface, area in surfaces:
            vertices, triangles = cap(area)
            meshes.add(surface, vertices, triangles)
            if surface == "road" and paint is not None:
                draw_projected_paint(
                    meshes, shapely.get_parts(paint), vertices, triangles
                )
    wall_height, inset = height, 0.0
    if tram_courses:
        # An open trough cuts the wearing course all the way to both banks.
        inset = FLANGEWAY_DEPTH_M
        skin = shapely.orient_polygons(polygon.difference(grooves))
        slab_walls(meshes, material, skin, height, inset, span=span)

        def wall_height(xy):
            return height(xy) - inset

    if recess is None or recess.is_empty or thickness <= recess_thickness:
        meshes.add(material, top - [0, 0, thickness], faces[:, ::-1])
        slab_walls(meshes, material, polygon, wall_height, thickness - inset, span=span)
        return
    shoulder = polygon.difference(recess)
    shallow = polygon.intersection(recess)
    slab_walls(
        meshes, material, polygon, wall_height, recess_thickness - inset, span=span
    )
    slab_walls(
        meshes,
        material,
        shoulder,
        lambda xy: height(xy) - recess_thickness,
        thickness - recess_thickness,
        span=span,
    )
    for area, depth in [(shoulder, thickness), (shallow, recess_thickness)]:
        vertices, triangles = cap(area)
        meshes.add(material, vertices - [0, 0, depth], triangles[:, ::-1])


def _guard_water(water):
    """Select whole water polygons before buffering a deck's transverse edges."""
    if (
        not isinstance(water, shapely.MultiPolygon) or len(water.geoms) < 16
        or shapely.get_precision(water)
    ):
        return lambda deck: water
    parts = shapely.get_parts(water)
    index = shapely.STRtree(parts)

    def nearby(deck):
        # Include just-outside contacts and retain source order and holes.
        if shapely.get_precision(deck):
            return water
        west, south, east, north = deck.bounds
        pad = 2 * GUARD_CONTACT_M
        rows = index.query(shapely.box(west - pad, south - pad, east + pad, north + pad))
        if not len(rows):
            return None
        return parts[rows[0]] if len(rows) == 1 else shapely.multipolygons(parts[np.sort(rows)])

    return nearby


def guard_segments(polygon, direction, access, water, *, carriageway=None):
    openings = shapely.union_all(access).buffer(GUARD_CONTACT_M)
    wet = None
    if direction is not None and water is not None:
        wet = water.difference(polygon).buffer(GUARD_CONTACT_M)
        if carriageway is not None:
            wet = wet.difference(carriageway.buffer(GUARD_CONTACT_M))
    for ring in [polygon.exterior, *polygon.interiors]:
        rails = shapely.linestrings(list(pairwise(ring.coords)))
        if not openings.is_empty:
            rails = shapely.get_parts(shapely.difference(rails, openings))
        for rail in rails:
            if rail.geom_type != "LineString" or rail.is_empty:
                continue
            a, b = np.asarray(rail.coords)[[0, -1]]
            delta = b - a
            length = np.linalg.norm(delta)
            if (
                direction is None
                or abs(delta @ direction) >= DECK_EDGE_ALIGNMENT * length
            ):
                yield rail
            elif wet is not None:
                for part in shapely.get_parts(rail.intersection(wet)):
                    if part.geom_type == "LineString" and not part.is_empty:
                        start, end = np.asarray(part.coords)[[0, -1]]
                        yield (
                            part if (end - start) @ delta > 0 else shapely.reverse(part)
                        )


def _guard_runs(rails, span, steps):
    for rail in rails:
        for start, end in pairwise(np.asarray(rail.coords)):
            if steps is None:
                yield start, end
                continue
            a, b = (np.stack((start, end)) - span.origin) @ span.direction
            if abs(b - a) <= 1e-6:
                yield start, end
                continue
            breaks = steps.anchors[1:-1]
            points = np.sort(
                (breaks[(breaks > min(a, b)) & (breaks < max(a, b))] - a) / (b - a)
            )
            cuts = start + np.r_[0.0, points, 1.0][:, None] * (end - start)
            yield from pairwise(cuts)


def _stone_edge_guards(meshes, outline, span, steps, access, water, pavement):
    outline = shapely.orient_polygons(outline)
    edges = list(
        guard_segments(outline, span.direction, access, water, carriageway=pavement)
    )
    runs = stone_guard_runs(edges, outline, span, steps)
    if not runs:
        return False
    frame = bridge_frame(span)
    region = local_deck(outline, span, frame)
    xmin, ymin, xmax, ymax = region.bounds
    breaks = steps.anchors[(xmin < steps.anchors) & (steps.anchors < xmax)]
    to_world = np.r_[frame.T.ravel(), span.origin]
    sections = [
        affine_transform(shapely.box(a, ymin - 1, b, ymax + 1), to_world)
        for a, b in pairwise(np.r_[xmin - 1, breaks, xmax + 1])
    ]
    for band, vertices, faces in runs:
        for section in sections:
            for part in polygons(band.intersection(section)):
                for rise, depth in (
                    (PLINTH_TOP_M, 0.32),
                    (CAP_TOP_M, CAP_TOP_M - CAP_BOTTOM_M),
                ):
                    top = lambda xy, lift=rise: (
                        steps.elevation((xy - span.origin) @ span.direction) + lift
                    )
                    slab(meshes, BALUSTRADE_STONE, part, top, depth)
        meshes.add(BALUSTRADE_STONE, vertices, faces)
    return True


def _guard_bars(meshes, polygon, start, end, height, side_mounted):
    bar = shapely.LineString([start, end]).buffer(
        -GUARD_BAR_WIDTH_M if side_mounted else GUARD_BAR_WIDTH_M,
        cap_style="flat",
        single_sided=side_mounted,
    )
    if side_mounted:
        bar = bar.difference(polygon)
    for rise in (0.55, 1.05):
        for strip in polygons(bar):
            slab(
                meshes, "bridge metal", strip, lambda xy, h=rise: height(xy) + h, 0.065
            )


def _guard_members(meshes, bases, top_at, depth):
    """Batch simple seats in order. Keep split ends, holes and notches intact."""
    quads = shapely.get_type_id(bases) == shapely.GeometryType.POLYGON
    quads &= shapely.get_num_coordinates(bases) == 5
    first = 0
    for stop in np.append(np.flatnonzero(~quads), len(bases)):
        if stop > first:
            rows = slice(first, stop)
            seats = shapely.orient_polygons(bases[rows])
            caps = cap_coordinates(seats)
            if len(caps) == 6 * len(seats):
                _quad_members(meshes, seats, caps, partial(top_at, rows=rows), depth)
                first = stop
        # A clipped ring can retain a repeated or collinear point.
        for i in range(first, min(stop + 1, len(bases))):
            for base in polygons(bases[i]):
                slab(meshes, "bridge metal", base, lambda xy, i=i: top_at(xy, i), depth)
        first = stop + 1


def _quad_members(meshes, bases, caps, height, depth):
    """Emit the same caps and closed side rings as slab, in member order."""
    count = len(bases)
    caps = caps.reshape(count, 6, 2)
    rings = shapely.get_coordinates(bases).reshape(count, 5, 2)
    xy = np.concatenate((caps, rings), axis=1)
    top = np.concatenate((xy, height(xy)[..., None]), axis=2)
    bottom = top - [0, 0, depth]
    vertices = np.concatenate((top[:, :6], bottom[:, :6], top[:, 6:], bottom[:, 6:]), axis=1)
    sides = np.arange(4)[:, None] + [12, 17, 13, 13, 17, 18]
    faces = np.r_[np.arange(6), [8, 7, 6, 11, 10, 9], sides.ravel()]
    indices = np.arange(count)[:, None] * 22 + faces
    meshes.add("bridge metal", vertices.reshape(-1, 3), indices.reshape(-1, 3))


def _side_posts(polygon, positions, along, half):
    seat = positions[:, None] + np.array([[-half], [half]]) * along[..., None, :]
    outer = seat + half * (along[..., ::-1] * [1, -1])[..., None, :]
    posts = shapely.polygons(np.concatenate((seat, outer[:, ::-1]), axis=1))
    return shapely.difference(posts, polygon)


def _guard_posts(
    meshes, polygon, positions, along, height, side_mounted, depth, *, half=GUARD_POST_HALF_WIDTH_M,
):
    if not len(positions):
        return
    if side_mounted:
        posts = _side_posts(polygon, positions, along, half)
    else:
        x, y = positions.T
        posts = shapely.box(x - half, y - half, x + half, y + half)

    def top_at(xy, rows):
        return height(xy.reshape(-1, 2)).reshape(xy.shape[:-1]) + 1.05

    _guard_members(meshes, posts, top_at, depth)


def _graded_members(meshes, xyz, tangent, grades, bases, owners, rises, depth):
    # Each member follows its own segment, including at grade breaks.
    def top_at(xy, rows):
        ids = owners[rows]
        start = xyz[ids]
        offset = xy - start[..., None, :2]
        along = (offset @ tangent[ids, :, None])[..., 0]
        return start[..., 2, None] + along * grades[ids, None] + rises[rows, None]

    _guard_members(meshes, bases, top_at, depth)


def retaining_edge_guards(meshes, pavement, runs, *, infill=False):
    half = GUARD_POST_HALF_WIDTH_M
    for run in runs:
        xyz = np.asarray(run.coords)
        delta = np.diff(xyz, axis=0)
        length = np.linalg.norm(delta[:, :2], axis=1)
        tangent = delta[:, :2] / length[:, None]
        grades = delta[:, 2] / length

        draw = partial(_graded_members, meshes, xyz, tangent, grades)
        edges = shapely.linestrings(np.stack((xyz[:-1, :2], xyz[1:, :2]), axis=1))
        bars = shapely.buffer(edges, -GUARD_BAR_WIDTH_M, cap_style="flat", single_sided=True)
        bars = shapely.difference(bars, pavement)
        draw(
            np.repeat(bars, 2), np.repeat(np.arange(len(bars)), 2),
            np.tile([0.55, 1.05], len(bars)), 0.065,
        )
        stations = np.r_[0, np.cumsum(length)]
        run_length = stations[-1]
        count = max(2, int(np.ceil(run_length / GUARD_POST_SPACING_M)) + 1)
        end_margin = min(half, run_length / 4)
        posts = np.linspace(end_margin, run_length - end_margin, count)
        members = [(posts, 1.21, half)]
        if infill:
            balusters = np.concatenate(
                [
                    np.linspace(
                        lo, hi, int(np.ceil((hi - lo) / MAX_GUARD_INFILL_SPACING_M)) + 1
                    )[1:-1]
                    for lo, hi in pairwise(posts)
                ]
            )
            members.append((balusters, 0.97, 0.010))
        for positions, depth, width in members:
            # Bound temporary seat and cap arrays even on long, unbroken banks.
            for first in range(0, len(positions), 1024):
                batch = positions[first:first + 1024]
                owners = np.searchsorted(stations[1:], batch)
                offsets = batch - stations[owners]
                xy = xyz[owners, :2] + offsets[:, None] * tangent[owners]
                bases = _side_posts(pavement, xy, tangent[owners], width)
                draw(bases, owners, np.full(len(owners), 1.05), depth)


def edge_guards(
    meshes,
    polygon,
    span,
    access=(),
    *,
    water=None,
    carriageway=None,
    steps=None,
    all_edges=False,
    join_corners=False,
    section_length=None,
    side_mounted=False,
):
    if side_mounted or join_corners:
        polygon = shapely.orient_polygons(polygon)
    rails = guard_segments(
        polygon,
        None if all_edges else span.direction,
        access,
        water,
        carriageway=carriageway,
    )
    if join_corners:
        chains = shapely.line_merge(shapely.MultiLineString(list(rails)), directed=True)
        rails = shapely.get_parts(
            shapely.offset_curve(chains, GUARD_INSET_M, join_style="mitre")
        )
        rails = (rail for rail in rails if rail.geom_type == "LineString")
    if section_length is not None:
        rails = (shapely.segmentize(rail, section_length) for rail in rails)
    if isinstance(span, WaterSpan) and span.crown is not None:
        rails = (
            shapely.LineString(section_deck_edge(np.asarray(rail.coords), span))
            for rail in rails
        )
    height = span.height
    if steps is not None:
        height = lambda xy: steps.elevation((xy - span.origin) @ span.direction)
    posts = set()
    for a, b in _guard_runs(rails, span, steps):
        delta = b - a
        length = np.linalg.norm(delta)
        if length < (1e-6 if join_corners else 0.16):
            continue
        along = delta / length
        outward = np.array([along[1], -along[0]])
        inset = 0.0 if join_corners or side_mounted else -GUARD_INSET_M * outward
        start, end = a + inset, b + inset
        _guard_bars(meshes, polygon, start, end, height, side_mounted)
        divisions = max(1, int(np.ceil(length / GUARD_POST_SPACING_M)))
        positions = np.linspace(start, end, divisions + 1)
        if join_corners:
            unique = []
            for xy in positions:
                key = tuple(xy)
                if key not in posts:
                    unique.append(xy)
                    posts.add(key)
            positions = np.asarray(unique)
        depth = 1.21 if side_mounted else 1.15 if steps is not None else 1.05
        _guard_posts(meshes, polygon, positions, along, height, side_mounted, depth)


def edge_girders(meshes, polygon, span, openings, *, width=0.18):
    rails = guard_segments(polygon, None, openings, None)
    chains = shapely.line_merge(shapely.MultiLineString(list(rails)), directed=True)
    bands = shapely.buffer(chains, width, cap_style="flat", join_style="mitre")
    bands = bands.intersection(polygon.buffer(-2e-5, join_style="mitre"))
    bands = bands.difference(shapely.union_all(openings).buffer(0.20))
    for band in polygons(shapely.segmentize(bands, 1.8)):
        slab(meshes, "bridge metal", band, lambda xy: span.height(xy) + 1.05, 1.25)


def opens_deck_side(edges, span):
    for edge in edges:
        for line in shapely.get_parts(edge):
            if line.geom_type != "LineString":
                continue
            sides = np.diff(np.asarray(line.coords), axis=0)
            length = np.linalg.norm(sides, axis=1)
            if np.any(
                (length > 1e-6)
                & (abs(sides @ span.direction) >= DECK_EDGE_ALIGNMENT * length)
            ):
                return True
    return False


@dataclass(frozen=True)
class WaterCrossing:
    footprint: shapely.Geometry
    span: WaterSpan
    pavement: shapely.Geometry
    layer: int
    bank_contact: shapely.Geometry | None = None
    pedestrian_paving: shapely.Geometry | None = None
    follows_path: bool = False
    outline_id: int | None = None
    stair_recess: shapely.Geometry | None = None
    inferred_carriageway: bool = False
    axis: shapely.LineString | None = None
    stair_route: StairRoute | None = None
    steps: SteppedBridge | None = None
    walk_surfaces: tuple[tuple[str, shapely.Geometry], ...] = ()
    cantilever: BalancedCantilever | None = None
    road_access: BridgeheadRecipe | None = None
    navigation: tuple[shapely.Geometry, float] | None = None
    stair_retrofit: StairRampRetrofit | None = None
    stone_faced_arch: bool = False
    stone_balustrade: bool = False
    road_paint: shapely.Geometry | None = None
    route_context: tuple = ()
    arch_centres: int = 1
    pier_layout_width_m: float | None = None
    tram_courses: tuple[shapely.LineString, ...] = ()
    pier_stations: tuple[float, ...] = ()

    @property
    def requires_bank_fit(self):
        return self.follows_path or self.inferred_carriageway

    @property
    def path_areas(self):
        areas = tuple(area for _, area in self.walk_surfaces if not area.is_empty)
        if self.pedestrian_paving is not None and not self.pedestrian_paving.is_empty:
            return (self.pedestrian_paving, *areas)
        return areas

    @property
    def thickness(self):
        if self.steps is not None:
            return SOFFIT_DEPTH_M
        if self.axis is not None:
            return float(np.clip(self.footprint.area / self.axis.length / 10, 0.4, 1.2))
        return min(3.2, self.span.length / 40)


def _mapped_walk_span(footprint, routes, other_modes, landings, water, height):
    if not footprint.intersects(water):
        return None
    if any(
        line.intersection(footprint).length > ROAD_WIDTH["path"] for line in other_modes
    ):
        return None
    matching = footprint.buffer(2e-6)
    candidates = {
        shapely.normalize(line): width
        for line, mode, width, _ in routes
        if mode == "pedestrian" and matching.covers(line) and crosses_water(line, water)
    }
    if len(candidates) != 1:
        return None
    ((line, width),) = candidates.items()
    ends = (line.coords[0], line.coords[-1])
    if not all(
        end in landings
        and shapely.dwithin(shapely.Point(end), footprint.boundary, width)
        for end in ends
    ):
        return None
    fitted = fit_connected_span(line, landings, width, water, height)
    if fitted is None or abs(fitted[1].grade) > MAXIMUM_GRADE:
        return None
    return line, fitted[1]


def _extended_walk(line, banks, tags, approaches, water, width, roads):
    """Continue a wet bridge stub along its two unique legs to dry vertices."""
    if tags.get("access") in NON_PUBLIC or tags.get("foot") in NON_PUBLIC:
        return None
    legs = []
    for end in (line.coords[0], line.coords[-1]):
        if not water.contains(shapely.Point(end)) or len(banks[end]) != 1:
            return None
        leg = banks[end][0]
        ground = approaches.get((0, leg))
        if (
            not ground
            or ground.get("access") in NON_PUBLIC
            or ground.get("foot") in NON_PUBLIC
        ):
            return None
        if leg.coords[0] != end:
            leg = shapely.reverse(leg)
        if len(leg.coords) < 3 or water.intersects(shapely.Point(leg.coords[1])):
            return None
        tail = shapely.LineString(leg.coords[1:])
        legs.append(("transportation", tail, ground))
    axis = shapely.LineString(
        [legs[0][1].coords[0], *line.coords, legs[1][1].coords[0]]
    )
    ends = np.asarray(axis.coords)[[0, -1]]
    chord = ends[1] - ends[0]
    length = np.linalg.norm(chord)
    if length <= 0 or length < 0.95 * axis.length or not axis.is_simple:
        return None
    direction = chord / length
    peers = []
    for deck in roads:
        origin = deck.span.origin
        stations = (ends - origin) @ deck.span.direction
        if (
            abs(direction @ deck.span.direction) >= 0.9
            and stations.min() >= -width
            and stations.max() <= deck.span.length + width
            and shapely.dwithin(
                shapely.points(ends), deck.footprint, BANK_SHOULDER_M
            ).all()
        ):
            peers.append(deck)
    if len(peers) != 1:
        return None
    z = peers[0].span.height(ends)
    span = WaterSpan(
        ends[0], direction, length, float(z[0]), float((z[1] - z[0]) / length)
    )
    context = (("transportation", axis, tags), *legs)
    return (axis, span), context


def _shared_tram_deck(
    line, span, footprint, pavement, candidates, banks, water, height
):
    surfaces = [pavement]
    ends = shapely.points([line.coords[0], line.coords[-1]])
    for peer, mode, width, _ in candidates:
        if mode != "road" or peer == line or not peer.dwithin(footprint, width / 2):
            continue
        mouths = shapely.points([peer.coords[0], peer.coords[-1]])
        reach = width + footprint.area / line.length
        if not any(
            shapely.dwithin(ends, order, reach).all()
            for order in (mouths, mouths[::-1])
        ):
            continue
        lane = route_area(peer, width)
        if not lane.intersection(footprint).intersects(water) or not crosses_water(
            peer, water
        ):
            continue
        fit = fit_connected_span(peer, banks, width, water, height, full_width=True)
        if fit is None:
            continue
        axis, other = fit
        if abs(other.direction @ span.direction) < DECK_EDGE_ALIGNMENT:
            continue
        surfaces.append(route_area(axis, width))
    if len(surfaces) == 1:
        return footprint, pavement
    # Both pavement and slab must terminate on the same transverse bank edges.
    normal = np.array([-span.direction[1], span.direction[0]])
    basis = np.stack((span.direction, normal))
    local = (shapely.get_coordinates(surfaces) - span.origin) @ basis.T
    start, low = local.min(axis=0)
    end, high = local.max(axis=0)

    def strip(margin):
        corners = np.array(
            [
                [start, low - margin],
                [end, low - margin],
                [end, high + margin],
                [start, high + margin],
            ]
        )
        return shapely.Polygon(span.origin + corners @ basis)

    return strip(ROAD_GUARD_SHOULDER_M), strip(0)


def _axis_spans(
    features,
    outlines,
    extent,
    water,
    height,
    exclude,
    owned,
    topology,
    paint_layers,
    bank_context,
):
    contacts = complete_bank_contacts(topology, extent, water, bank_context)
    endpoints, routes = topology
    walk_tags = bridge_path_tags(features)
    trams = tram_network(features)
    approaches = None
    ferry_routes = shapely.STRtree(
        [
            geometry
            for name, geometry, tags in features
            if name == "transportation" and tags.get("class") == "ferry"
        ]
    )
    for level, parts in sorted(routes.items()):
        occupied = shapely.union_all(
            [
                *outlines[level],
                *(crossing.footprint for crossing in owned if crossing.layer == level),
            ]
        )
        roads = []
        extensions = []
        candidates = [
            (line, mode, width, kind)
            for line, mode, width, kind in parts
            if mode in endpoints
            and line.coords[0] in endpoints[mode]
            and line.coords[-1] in endpoints[mode]
            and extent.intersects(line)
            and water.intersects(line)
        ]
        corridors = {}
        if level in trams[0]:
            for line, mode, width, _ in candidates:
                if mode != "road":
                    continue
                corridor = route_area(line, width + 2 * ROAD_GUARD_SHOULDER_M)
                for track, _ in linked_tram_routes(
                    trams, level, corridor, line.length / 2
                ):
                    carried = track.intersection(corridor)
                    offsets = shapely.distance(
                        line, shapely.points(shapely.get_coordinates(carried))
                    )
                    corridors[line] = max(
                        corridors.get(line, width), 2 * offsets.max() + TRAM_BED_WIDTH_M
                    )
        for line, mode, width, kind in sorted(
            candidates,
            key=lambda item: (
                item[1] == "pedestrian",
                item[0] not in corridors,
                shapely.normalize(item[0]).wkb,
            ),
        ):
            road = mode == "road"
            if road and not crosses_water(line, water):
                continue
            footprint = route_area(line, width)
            carries_tram = road and line in corridors
            if carries_tram:
                width = corridors[line]
            span = None
            if not road and not water.intersects(line.boundary):
                span = solve_water_span(footprint, (line,), water, height)
            follows_path = not road and span is None
            pavement = shapely.Polygon()
            context = ()
            if road or follows_path:
                fitted = fit_connected_span(
                    line, endpoints[mode], width, water, height, full_width=carries_tram
                )
                if fitted is None and follows_path and roads:
                    if approaches is None:
                        approaches = bridge_path_tags(features, approaches=True)
                    extended = _extended_walk(
                        line,
                        endpoints[mode],
                        walk_tags[level, line],
                        approaches,
                        water,
                        width,
                        roads,
                    )
                    if extended is not None:
                        fitted, context = extended
                if fitted is None:
                    continue
                axis, span = fitted
                footing = width + 2 * ROAD_GUARD_SHOULDER_M if road else width
                footprint = route_area(axis, footing)
                if context:
                    # Keep the route node on the cap even when the bank rounds outward.
                    ports = shapely.MultiPoint([axis.coords[0], axis.coords[-1]])
                    footprint = shapely.snap(footprint, ports, BANK_OVERLAY_GRID_M)
                if road:
                    pavement = route_area(axis, width)
                    if carries_tram:
                        shared, paved = _shared_tram_deck(
                            line,
                            span,
                            footprint,
                            pavement,
                            candidates,
                            endpoints[mode],
                            water,
                            height,
                        )
                        if (
                            extent.intersects(shared)
                            and occupied.intersection(shared).area <= 1e-6
                            and not len(ferry_routes.query(shared, "intersects"))
                        ):
                            footprint, pavement = shared, paved
            if road and span.length < 0.95 * line.length:
                continue
            grade_limit = (
                GRADE_LIMITS.get(kind, GRADE_LIMITS["minor"]) if road else MAXIMUM_GRADE
            )
            if (
                footprint.geom_type != "Polygon"
                or not extent.intersects(footprint)
                or (exclude is not None and exclude.covers(footprint))
                or occupied.intersection(footprint).area > 1e-6
                or (road and len(ferry_routes.query(footprint, "intersects")) > 0)
                or abs(span.grade) > grade_limit
            ):
                continue
            crossing = WaterCrossing(
                shapely.orient_polygons(footprint),
                span,
                pavement,
                level,
                follows_path=follows_path,
                route_context=(
                    *context,
                    *contacts.get((mode, line.coords[0]), ()),
                    *contacts.get((mode, line.coords[-1]), ()),
                ),
                inferred_carriageway=road,
                walk_surfaces=()
                if road
                else ((path_material(walk_tags[level, line]), footprint),),
                road_paint=paint_layers[level].carriageway(
                    line, kind, width, pavement, fitted_axis=axis
                )
                if road and level in paint_layers
                else None,
            )
            if context:
                extensions.append(crossing)
                continue
            occupied = occupied.union(footprint)
            if road:
                roads.append(crossing)
            yield crossing
        for crossing in extensions:
            if occupied.intersection(crossing.footprint).area <= 1e-6:
                occupied = occupied.union(crossing.footprint)
                yield crossing


def owns_crossing_outline(footprint, layer, crossings, *, outline_id=None):
    area = footprint.area
    return area > 0 and any(
        crossing.layer == layer
        and (outline_id is None or crossing.outline_id in (None, outline_id))
        and crossing.footprint.intersection(footprint).area >= 0.8 * area
        for crossing in crossings
    )


def mapped_bridge_outlines(pieces, extent):
    groups = defaultdict(list)
    for geometry, tags in pieces:
        outline = shapely.make_valid(geometry)
        identifier = tags.get("id")
        anonymous_key = shapely.normalize(outline) if identifier is None else None
        groups[tags.get("layer", 1), identifier, anonymous_key].append(outline)
    for (level, identifier, _), outlines in groups.items():
        for footprint in polygons(shapely.union_all(outlines)):
            if footprint.intersects(extent):
                yield level, identifier, footprint


def _sidewalk_surfaces(footprint, span, pavement, walks, landings):
    groups = defaultdict(list)
    for line, material, width in walks:
        if not all(end in landings for end in (line.coords[0], line.coords[-1])):
            continue
        carried = line.intersection(footprint)
        if carried.length <= span.length / 2 or carried.intersection(pavement).length:
            continue
        merged = route_with_banks(line, landings)
        groups[material].append(route_area(merged, width))
    sides = footprint.difference(pavement)
    return tuple(
        (material, clip_route_areas(areas, sides))
        for material, areas in sorted(groups.items())
    )


def fit_joined_road_span(footprint, routes, water, height):
    candidates = [
        (line.intersection(footprint).length, line, kind)
        for line, mode, _, kind in routes
        if mode == "road" and kind in GRADE_LIMITS and line.intersects(footprint)
    ]
    for overlap, line, kind in sorted(
        candidates, key=lambda item: (-item[0], item[1].wkb)
    ):
        span = solve_water_span(footprint, (line,), water, height)
        if (
            span is not None
            and overlap > span.length / 2
            and abs(span.grade) <= GRADE_LIMITS[kind]
        ):
            return span
    return None


def _curved_tram_span(footprint, network, layer, water, height):
    routes = sorted(
        linked_tram_routes(network, layer, footprint),
        key=lambda pair: (-pair[0].intersection(footprint).length, pair[0].wkb),
    )
    for line, _ in routes:
        axis = shapely.line_merge(line.intersection(footprint))
        if (
            axis.geom_type != "LineString"
            or axis.is_empty
            or not axis.is_simple
            or not shapely.relate_pattern(axis, water, "1********")
        ):
            continue
        ends = np.asarray(axis.coords)[[0, -1]]
        if shapely.intersects_xy(water, *ends.T).any():
            continue
        chord = ends[1] - ends[0]
        length = np.linalg.norm(chord)
        if length == 0:
            continue
        elevations = height(ends)
        grade = (elevations[1] - elevations[0]) / length
        if np.isfinite(elevations).all() and abs(grade) <= TRAM_GRADE_LIMIT:
            return axis, WaterSpan(
                ends[0], chord / length, length, elevations[0], grade
            )
    return None


def plan_water_crossings(
    features,
    extent,
    water,
    height,
    *,
    exclude=None,
    owned=(),
    profiles=None,
    tram_context=None,
    bank_context=None,
):
    axes = shapely.STRtree(
        [
            line
            for layer, geometry, tags in features
            if layer == "waterway"
            and tags.get("class") in {"river", "canal", "stream"}
            and tags.get("brunnel") not in {"tunnel", "bridge"}
            for line in shapely.get_parts(geometry)
            if line.geom_type == "LineString" and not line.is_empty
        ]
    )
    for crossing in _water_spans(
        features,
        extent,
        water,
        height,
        exclude,
        owned,
        profiles,
        tram_context,
        bank_context,
    ):
        yield _keep_channel_open(crossing, water, axes)


def _water_spans(
    features,
    extent,
    water,
    height,
    exclude,
    owned,
    profiles,
    tram_context,
    bank_context,
):
    # A covered river still explains a mapped span. Keep this evidence local
    # to bridge planning so it cannot flood the surface or cut the terrain.
    covered = [
        shapely.make_valid(geometry)
        for name, geometry, tags in features
        if name == "water" and tags.get("brunnel") == "tunnel"
    ]
    if covered:
        water = shapely.union_all([water, *covered])
    if water.is_empty:
        return
    profiles = profiles or {}
    outlines = []
    routes, lanes = defaultdict(list), defaultdict(list)
    pedestrian, cycleways = defaultdict(list), defaultdict(list)
    sidewalks = defaultdict(list)
    other_modes = defaultdict(list)
    flights = defaultdict(dict)
    channels = navigation_axes(
        features,
        (
            profile.navigation
            for profile in profiles.values()
            if profile.navigation is not None
        ),
    )
    for name, geom, prop in features:
        if name != "transportation":
            continue
        kind = route_class(prop)
        if (
            geom.geom_type.endswith("Polygon")
            and kind == "path"
            and path_material(prop) == "paving"
        ):
            pedestrian[
                prop.get("layer", 1 if prop.get("brunnel") == "bridge" else None)
            ].append(shapely.make_valid(geom))
        if prop.get("brunnel") != "bridge":
            continue
        level = prop.get("layer", 1)
        if kind == "bridge" and geom.geom_type.endswith("Polygon"):
            outlines.append((geom, prop))
        elif geom.geom_type.endswith("LineString"):
            if (
                kind == "path"
                and prop.get("subclass") == "steps"
                and prop.get("foot") not in ("no", "private")
                and prop.get("access") not in ("no", "private")
            ):
                ramp = prop.get("ramp") in (1, "1", "yes", "true")
                for line in shapely.get_parts(shapely.normalize(geom)):
                    flights[level][line] = flights[level].get(line, False) or ramp
            if kind != "path":
                other_modes[level].append(geom)
            if kind in {"rail", "transit"} and prop.get("subclass") != "tram":
                continue
            routes[level].append(geom)
            if kind in ROAD_WIDTH and kind != "path":
                lanes[level].extend((line, prop) for line in shapely.get_parts(geom))
            elif kind == "path" and prop.get("subclass") == "cycleway":
                cycleways[level].append((geom, path_width(prop)))
            elif (
                kind == "path"
                and prop.get("subclass") in {"footway", "path", "pedestrian"}
                and prop.get("access") not in NON_PUBLIC
                and prop.get("foot") not in NON_PUBLIC
                and not prop.get("indoor")
            ):
                sidewalks[level].extend(
                    (line, path_material(prop), path_width(prop))
                    for line in shapely.get_parts(geom)
                )
    approach_roads = ApproachRoads(features)
    paint_layers = {
        level: BridgeRoadPaint(rows, approach_roads) for level, rows in lanes.items()
    }
    topology = bridge_routes(features)
    endpoints, bridge_axes = topology
    occupied = defaultdict(list)
    trams = None

    @cache
    def context_rows():
        return () if tram_context is None else tuple(tram_context())

    for level, outline_id, footprint in mapped_bridge_outlines(outlines, extent):
        occupied[level].append(footprint)
        if exclude is not None and exclude.covers(footprint):
            continue
        if owns_crossing_outline(footprint, level, owned, outline_id=outline_id):
            continue
        profile = profiles.get(outline_id)
        navigation = None
        if profile is not None and (opening := profile.navigation) is not None:
            axis = channels.get(opening.waterway_id)
            if axis is not None and axis.intersects(footprint):
                navigation = (route_area(axis, opening.width_m), opening.headroom_m)
        axes = bridge_axes.get(level, ())
        span = solve_water_span(footprint, routes[level], water, height)
        curved_axis = None
        if span is None and footprint.intersects(water):
            span = fit_joined_road_span(footprint, axes, water, height)
            if span is None and any(mode == "tram" for _, mode, _, _ in axes):
                if trams is None:
                    trams = tram_network(merge_bridge_context(features, context_rows()))
                fitted = _curved_tram_span(footprint, trams, level, water, height)
                if fitted is not None:
                    curved_axis, span = fitted
        if span is None:
            fitted = _mapped_walk_span(
                footprint,
                axes,
                other_modes[level],
                endpoints["pedestrian"],
                water,
                height,
            )
            if fitted is not None:
                axis, profile = fitted
                yield WaterCrossing(
                    shapely.orient_polygons(footprint),
                    profile,
                    shapely.Polygon(),
                    level,
                    pedestrian_paving=footprint,
                    follows_path=True,
                    outline_id=outline_id,
                    axis=axis,
                    navigation=navigation,
                )
            continue
        footprint = shapely.orient_polygons(footprint)
        paved = shapely.union_all(
            [
                route_area(line, width)
                for line, mode, width, _ in axes
                if mode == "road" and line.intersects(footprint)
            ]
        ).intersection(footprint)
        matching = footprint.buffer(2e-6)
        walks = shapely.union_all(
            [
                *pedestrian[level],
                *(area for area in pedestrian[None] if matching.covers(area)),
                *(
                    route_area(line, width)
                    for line, width in cycleways[level]
                    if line.intersects(footprint)
                ),
            ]
        ).intersection(footprint)
        stairs = None
        if flights[level]:
            stairs = stepped_route(
                footprint,
                span,
                flights[level],
                bridge_axes.get(level, ()),
                endpoints["pedestrian"],
                other_modes[level],
                water,
            )
        cantilever = None
        if stairs is None and profile is not None and profile.deck_grade is not None:
            span = replace(
                span,
                grade=profile.deck_grade,
                elevation=span.elevation
                + span.length * (span.grade - profile.deck_grade) / 2,
            )
        paint = None
        if (
            stairs is None
            and profile is not None
            and profile.approach_grade is not None
        ):
            span = (
                fit_camber(span, profile.approach_grade, profile.vertical_radius_m)
                or span
            )
            if (
                span.crown is not None
                and profile.cantilever is not None
                and not profile.cantilever.use_mapped_deck
            ):
                buildings = (
                    shape for layer, shape, _ in features if layer == "building"
                )
                surfaces = cantilever_surfaces(
                    span, profile.cantilever, footprint, buildings, height
                )
                if surfaces is not None:
                    footprint, paved, extra_walks = surfaces
                    walks = walks.union(extra_walks)
                    cantilever = profile.cantilever
                    occupied[level][-1] = footprint
        if (
            stairs is None
            and profile is not None
            and profile.cantilever is not None
            and profile.cantilever.use_mapped_deck
        ):
            ground = at_grade_routes(
                [
                    (geom, tags)
                    for name, geom, tags in features
                    if name == "transportation"
                ],
                footprint,
            )
            below = shapely.union_all(
                [
                    *ground.values(),
                    *(
                        geom
                        for name, geom, tags in features
                        if name == "building" and geom.intersects(footprint)
                    ),
                    navigation[0] if navigation is not None else None,
                ]
            )
            walking = shapely.union_all(
                [
                    walks,
                    *(
                        route_area(line, width)
                        for line, _, width in sidewalks[level]
                        if line.intersects(footprint)
                    ),
                ]
            ).intersection(footprint)
            travel = paved.union(walking)
            fitted = fit_mapped_cantilever(
                span, profile.cantilever, footprint, travel, below, height
            )
            if fitted is not None:
                span, cantilever = fitted, profile.cantilever
                lay = mapped_deck_lanes(
                    span, footprint, cantilever.carriageway_m, lanes[level]
                )
                if lay is not None:
                    lane_space, markings = lay
                    cleared = fit_mapped_cantilever(
                        span,
                        cantilever,
                        footprint,
                        travel.union(lane_space),
                        below,
                        height,
                    )
                    if (
                        cleared is not None
                        and lane_space.intersection(walking).area < 1e-6
                    ):
                        paved, paint = paved.union(lane_space), markings
        if (
            stairs is None
            and cantilever is None
            and not paved.is_empty
            and (layer_paint := paint_layers.get(level)) is not None
        ):
            paint = layer_paint.mapped_deck(axes, paved, span.length)
        context = ()
        if curved_axis is not None or (
            not extent.covers(footprint)
            and any(
                mode == "tram" and line.intersects(footprint)
                for line, mode, _, _ in axes
            )
        ):
            context = tuple(
                row
                for row in context_rows()
                if (curved_axis is not None or row[2].get("subclass") == "tram")
                and row[1].dwithin(footprint, span.length)
            )
        bank_paths = endpoints["pedestrian"]
        side_paths = sidewalks[level]
        if context and curved_axis is not None:
            linked_features = merge_bridge_context(features, context)
            bank_paths = bridge_routes(linked_features)[0]["pedestrian"]
            side_paths = [
                (line, path_material(tags), path_width(tags))
                for _, shape, tags in linked_features
                if route_class(tags) == "path"
                and tags.get("brunnel") == "bridge"
                and tags.get("layer", 1) == level
                and tags.get("subclass") in ("footway", "path", "pedestrian")
                and tags.get("access") not in NON_PUBLIC
                and tags.get("foot") not in NON_PUBLIC
                and not tags.get("indoor")
                and shape.geom_type.endswith("LineString")
                for line in shapely.get_parts(shape)
            ]
        yield WaterCrossing(
            footprint,
            span,
            paved,
            level,
            pedestrian_paving=walks,
            outline_id=outline_id,
            axis=curved_axis,
            stair_route=stairs,
            cantilever=cantilever,
            road_access=profile.road_access if cantilever is not None else None,
            navigation=navigation,
            stair_retrofit=profile.stair_retrofit if profile is not None else None,
            stone_faced_arch=profile.stone_faced_arch if profile is not None else False,
            stone_balustrade=profile.stone_balustrade if profile is not None else False,
            arch_centres=profile.arch_centres if profile is not None else 1,
            road_paint=paint,
            walk_surfaces=_sidewalk_surfaces(
                footprint, span, paved, side_paths, bank_paths
            )
            if not paved.is_empty or curved_axis is not None
            else (),
            route_context=context,
        )
    yield from _axis_spans(
        features,
        occupied,
        extent,
        water,
        height,
        exclude,
        owned,
        topology,
        paint_layers,
        bank_context,
    )


def _pier_layout(crossing):
    span = crossing.span
    axis = crossing.axis
    length = span.length if axis is None else axis.length
    width = crossing.pier_layout_width_m
    if width is None:
        width = crossing.footprint.area / length
    limit = max(35.0, 3 * width)
    return length, width, int(np.ceil(length / limit)), limit


def pier_positions(crossing):
    span, axis = crossing.span, crossing.axis
    length, width, intervals, _ = _pier_layout(crossing)
    stations = crossing.pier_stations or np.linspace(0, length, intervals + 1)[1:-1]
    for distance in stations:
        if axis is None:
            xy = span.origin + distance * span.direction
            direction = span.direction
        else:
            xy = shapely.get_coordinates(axis.interpolate(distance))[0]
            before, after = shapely.get_coordinates(
                shapely.line_interpolate_point(axis, [distance - 0.1, distance + 0.1])
            )
            direction = (after - before) / np.linalg.norm(after - before)
        lateral = np.array([-direction[1], direction[0]])
        yield xy, width, lateral


def pier_footprints(crossing):
    for xy, width, lateral in pier_positions(crossing):
        pier = shapely.LineString(
            [xy - 0.22 * width * lateral, xy + 0.22 * width * lateral]
        ).buffer(min(2.0, 0.065 * width))
        if crossing.navigation is not None and pier.intersects(crossing.navigation[0]):
            continue
        yield xy, pier


def _keep_channel_open(crossing, water, axes):
    """Keep the mapped flow line open without claiming a navigation envelope."""
    if (
        not len(axes)
        or crossing.navigation is not None
        or crossing.cantilever is not None
        or crossing.steps is not None
    ):
        return crossing
    length, _, intervals, limit = _pier_layout(crossing)
    if intervals < 2 or not len(axes.query(crossing.footprint)):
        return crossing

    def opening(station):
        candidate = replace(crossing, pier_stations=(station,))
        ((centre, column),) = pier_footprints(candidate)
        if not (water.covers(column) and crossing.footprint.covers(column)):
            return None
        gap = column.distance(axes.geometries[axes.nearest(column)])
        return (gap, *centre, station) if gap > 0 else None

    pitch = length / intervals
    stations = np.linspace(0, length, intervals + 1)
    placed = [0.0]
    for i, (xy, pier) in enumerate(pier_footprints(crossing), 1):
        station = stations[i]
        if water.contains(shapely.Point(xy)) and len(axes.query(pier, "intersects")):
            # Move at most a quarter bay while respecting both adjacent spans.
            left, right = station - pitch / 4, station + pitch / 4
            trials = (
                max(left, stations[i + 1] - limit),
                min(right, placed[-1] + limit),
            )
            choices = [site for trial in trials if (site := opening(trial))]
            if choices:
                station = max(choices)[-1]
            elif opening(left) and opening(right):
                # At the span limit, straddle the channel instead of dropping a support.
                placed.append(left)
                station = right
        placed.append(station)
    if np.array_equal(placed, stations[:-1]):
        return crossing
    return replace(crossing, pier_stations=tuple(placed[1:]))


def _stair_side(meshes, frame, origin, xy, low, high, material="bridge deck"):
    points = origin + xy @ frame
    low, high = np.broadcast_to(low, 2), np.broadcast_to(high, 2)
    vertices = np.column_stack((np.vstack((points, points)), np.r_[high, low]))
    faces = np.array([[0, 2, 1], [1, 2, 3]])[high > low]
    meshes.add(material, vertices, faces)


def _ramp_walls(meshes, frame, origin, ramp, start, end, tread, height):
    x = np.array([start, end])
    delta = height(x) - tread(x)
    if delta[0] * delta[1] < 0:
        x = np.r_[start, start + (end - start) * delta[0] / (delta[0] - delta[1]), end]
    for xs in pairwise(x):
        lower, upper = tread(np.array(xs)), height(np.array(xs))
        if np.allclose(lower, upper, atol=1e-9, rtol=0):
            continue
        for y, lower_side in zip(ramp.bounds[1::2], (True, False), strict=True):
            points = np.column_stack((xs, [y, y]))
            low, high = np.minimum(lower, upper), np.maximum(lower, upper)
            if lower_side != np.any(upper > lower):
                points, low, high = points[::-1], low[::-1], high[::-1]
            _stair_side(
                meshes,
                frame,
                origin,
                points,
                low,
                high,
            )


def _retrofit_handrails(meshes, span, steps, frame, ramp):
    low, high = ramp.bounds[1::2]
    lateral = np.r_[frame[1], 0.0]
    flights = steps.anchors.reshape(2, 2)[np.array(steps.ramp_flights)]
    for offset in (low - RAMP_RAIL_RADIUS_M, high + RAMP_RAIL_RADIUS_M):
        bearings = flights.ravel()
        xy = (
            span.origin
            + np.column_stack((bearings, np.full(len(bearings), offset))) @ frame
        )
        tops = np.column_stack((xy, steps.elevation(bearings) + 0.95))
        circular_sweep(meshes, tops, lateral, RAMP_RAIL_RADIUS_M, RAMP_HANDRAIL)
        start, end = bearings[[0, -1]]
        stations = np.linspace(start, end, int(np.ceil((end - start) / 1.6)) + 1)
        xy = (
            span.origin
            + np.column_stack((stations, np.full(len(stations), offset))) @ frame
        )
        levels = steps.treads[np.searchsorted(steps.stations[1:-1], stations)]
        tread = steps.tread_height(stations, levels)
        bases = np.column_stack((xy, tread - 0.02))
        tops = np.column_stack((xy, steps.elevation(stations) + 0.95))
        for base, top in zip(bases, tops, strict=True):
            rectangular_member(meshes, base, top, lateral, 0.03, 0.03, RAMP_HANDRAIL)


def draw_stepped_bridge(meshes, crossing, water, height):
    steps, span = crossing.steps, crossing.span
    frame = bridge_frame(span)
    local_frame = np.r_[frame.ravel(), -(frame @ span.origin)]
    local = local_deck(crossing.footprint, span, frame)
    y0, y1 = local.bounds[1::2]
    ramps = ramp_footprints(local, steps)
    ramp_area = shapely.union_all(ramps)
    ramp_stations = [ramp.bounds[::2] for ramp in ramps]
    ramp_levels = [
        steps.treads[
            np.searchsorted(steps.stations[1:-1], ends + np.array([-0.51e-6, 0.51e-6]))
        ]
        for ends in ramp_stations
    ]
    tread_breaks = steps.anchors if steps.retrofit is not None else steps.anchors[1:-1]
    arch_breaks = () if steps.arch is None else steps.arch.stations
    cuts = np.unique(
        np.round(np.r_[steps.stations, tread_breaks, *ramp_stations, arch_breaks], 6)
    )
    bounds = np.array(list(pairwise(cuts)))
    elevations = steps.treads[
        np.searchsorted(steps.stations[1:-1], bounds.mean(axis=1))
    ]
    sections = shapely.intersection(
        local, shapely.box(bounds[:, 0], y0, bounds[:, 1], y1), grid_size=1e-6
    )
    for i in np.flatnonzero(
        shapely.get_type_id(sections) == shapely.GeometryType.GEOMETRYCOLLECTION
    ):
        sections[i] = shapely.union_all(list(polygons(sections[i])))
    boundaries = shapely.boundary(sections)
    joins = shapely.intersection(boundaries[:-1], boundaries[1:])
    underside = lambda s: steps.elevation(s) - SOFFIT_DEPTH_M
    shell = "bridge deck"
    if steps.arch is not None:
        underside, shell = steps.arch.height, ARCH_STONE
    for i, (section, z) in enumerate(zip(sections, elevations, strict=True)):
        if section.area <= 1e-10:
            continue
        tread_height = lambda x, level=z: steps.tread_height(x, level)
        height_at_xy = lambda p, level=z: steps.tread_height(p[:, 0], level)
        vertices, faces = cap_mesh(section, height_at_xy)
        bottom = vertices.copy()
        bottom[:, 2] = underside(bottom[:, 0])
        bottom[:, :2] = span.origin + vertices[:, :2] @ frame
        meshes.add(shell, bottom, faces[:, ::-1])
        start, end = bounds[i]
        if ramps:
            vertices, faces = cap_mesh(section.difference(ramp_area), height_at_xy)
        vertices[:, :2] = span.origin + vertices[:, :2] @ frame
        meshes.add("paving", vertices, faces)
        for ramp, stations, levels in zip(
            ramps, ramp_stations, ramp_levels, strict=True
        ):
            if start < stations[0] or end > stations[1]:
                continue
            ramp_height = lambda x, xp=stations, fp=levels: steps.tread_height(
                x, np.interp(x, xp, fp)
            )
            strip = ramp.intersection(section)
            top, faces = cap_mesh(strip, lambda p, h=ramp_height: h(p[:, 0]))
            top[:, :2] = span.origin + top[:, :2] @ frame
            material = RAMP_PLATE if steps.retrofit is not None else "paving"
            meshes.add(material, top, faces)
            _ramp_walls(
                meshes, frame, span.origin, ramp, start, end, tread_height, ramp_height
            )
        skip = shapely.union_all(joins[max(0, i - 1) : i + 1])
        for part in shapely.get_parts(shapely.orient_polygons(section)):
            for ring in (part.exterior, *part.interiors):
                for start, end in pairwise(ring.coords):
                    edge = shapely.LineString([start, end])
                    for wall in shapely.get_parts(edge.difference(skip)):
                        if wall.length > 1e-6:
                            points = np.asarray(wall.coords)[[0, -1]]
                            soffit = underside(points[:, 0])
                            _stair_side(
                                meshes,
                                frame,
                                span.origin,
                                points,
                                soffit,
                                tread_height(points[:, 0]),
                                shell,
                            )
    for seam, (left, right) in zip(joins, pairwise(elevations), strict=True):
        if left == right:
            continue
        for part in shapely.get_parts(seam.difference(ramp_area)):
            if part.length > 1e-6:
                points = np.asarray(part.coords)[[0, -1]]
                if (points[1, 1] > points[0, 1]) == (right > left):
                    points = points[::-1]
                _stair_side(
                    meshes,
                    frame,
                    span.origin,
                    points,
                    steps.tread_height(points[:, 0], min(left, right)),
                    steps.tread_height(points[:, 0], max(left, right)),
                )
    if ramps and steps.retrofit is not None:
        _retrofit_handrails(meshes, span, steps, frame, ramps[0])
    dry = affine_transform(crossing.footprint.difference(water), local_frame)
    draw_stair_abutments(meshes, crossing, dry, frame, underside, height, shell)


def draw_stair_abutments(meshes, crossing, dry, frame, underside, height, material):
    if dry.is_empty:
        return
    span, anchors = crossing.span, crossing.steps.anchors
    x0, y0, x1, y1 = dry.bounds
    regions = (shapely.box(x0, y0, anchors[1], y1), shapely.box(anchors[2], y0, x1, y1))
    world_frame = np.r_[frame.T.ravel(), span.origin]
    top = lambda xy: underside((xy - span.origin) @ span.direction) + 0.01
    for region in regions:
        for part in shapely.get_parts(dry.intersection(region)):
            if part.geom_type != "Polygon" or part.area <= 1e-6:
                continue
            bank = affine_transform(part, world_frame)
            xy = shapely.get_coordinates(bank)
            ground = height(xy)
            if not np.isfinite(ground).all():
                continue
            deck = top(xy)
            foundation = min(ground.min() - SOFFIT_DEPTH_M, deck.min()) - 0.25
            slab(meshes, material, bank, top, float(deck.max() - foundation))


def draw_water_crossings(
    meshes,
    crossings,
    water,
    height,
    approaches=(),
    *,
    walk_edges=None,
    deck_limits=None,
    deck_contacts=None,
    cantilever_banks=None,
    footing_height=None,
    deck_faces=None,
):
    bearing = height if footing_height is None else footing_height
    guard_water = None
    covered = defaultdict(list)
    for crossing in crossings:
        footprint, span = crossing.footprint, crossing.span
        pavement = shapely.union_all(
            [crossing.pavement, *(a.deck_contact for a in approaches if a.span is span)]
        )
        limits = None if deck_limits is None else deck_limits.get(crossing.outline_id)
        if limits is not None:
            footprint = footprint.intersection(limits)
            pavement = pavement.intersection(limits)
        thickness = crossing.thickness
        if deck_faces is not None:
            starts = DeckFaces.starts(meshes)
        if crossing.steps is None:
            slab(
                meshes,
                "bridge deck",
                footprint,
                span.height,
                thickness,
                paved=pavement,
                pedestrian=crossing.pedestrian_paving,
                walk_surfaces=crossing.walk_surfaces,
                recess=crossing.stair_recess,
                span=span if span.crown is not None else None,
                paint=crossing.road_paint,
                tram_courses=crossing.tram_courses,
            )
        else:
            draw_stepped_bridge(meshes, crossing, water, height)
        if deck_faces is not None:
            DeckFaces.record(deck_faces, meshes, starts, crossing.layer, footprint)
        access = () if walk_edges is None else walk_edges.get(id(span), ())
        if deck_contacts is not None:
            access = (*access, *deck_contacts.get(crossing.outline_id, ()))
        if crossing.bank_contact is not None:
            access = (*access, crossing.bank_contact)
        side_truss = (
            crossing.steps is None
            and crossing.cantilever is None
            and crossing.axis is None
            and not opens_deck_side(access, span)
            and draw_open_truss(meshes, footprint, span)
        )
        guard_outline = footprint
        if crossing.cantilever is not None and not crossing.cantilever.use_mapped_deck:
            guard_outline = shapely.orient_polygons(
                cantilever_deck_outline(span, crossing.cantilever)
            )
            if limits is not None:
                guard_outline = guard_outline.intersection(limits)
        if guard_water is None:
            guard_water = _guard_water(water)
        nearby_water = guard_water(guard_outline)
        stone_guards = (
            crossing.stone_balustrade
            and crossing.steps is not None
            and _stone_edge_guards(
                meshes, guard_outline, span, crossing.steps, access, nearby_water, pavement
            )
        )
        if not stone_guards:
            edge_guards(
                meshes,
                guard_outline,
                span,
                access,
                water=nearby_water if guard_outline is footprint else None,
                carriageway=pavement,
                steps=crossing.steps,
                all_edges=limits is not None,
                join_corners=crossing.axis is not None,
                side_mounted=side_truss,
            )
        if crossing.steps is not None:
            covered[crossing.layer].append(footprint)
            continue
        if crossing.cantilever is not None:
            draw_cantilever_steel(
                meshes,
                span,
                crossing.cantilever,
                thickness,
                approaches_owned=limits is not None,
            )
            if cantilever_banks is not None:
                for bank in cantilever_banks.get(crossing.outline_id, ()):
                    bank.draw(meshes)
            for pier in cantilever_foundations(span, crossing.cantilever):
                level = (
                    float(span.height(np.asarray(pier.centroid.coords))[0]) - thickness
                )
                draw_pier(
                    meshes,
                    pier,
                    lambda points, z=level: np.full(len(points), z),
                    bearing,
                )
            covered[crossing.layer].append(footprint)
            continue
        for xy, pier in pier_footprints(crossing):
            if not footprint.contains(shapely.Point(xy)) or not water.contains(
                shapely.Point(xy)
            ):
                continue
            if crossing.axis is not None and not footprint.covers(pier):
                continue
            top = lambda points, deck=span, offset=thickness - 0.03: (
                deck.height(points) - offset
            )
            draw_pier(meshes, pier, top, bearing)
        covered[crossing.layer].append(footprint)
    return {layer: shapely.union_all(parts) for layer, parts in covered.items()}


def draw_pier(meshes, footprint, top, bearing):
    sites = np.vstack((shapely.get_coordinates(footprint), footprint.centroid.coords))
    bed = bearing(sites)
    supported = np.isfinite(bed)
    if not supported.any():
        return False
    depth = max(
        1.0,
        float(np.max(top(sites[supported]) - bed[supported])) + FOOTING_EMBED_M,
    )
    slab(meshes, "bridge deck", footprint, top, depth)
    return True
