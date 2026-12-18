"""Fit shared shore feeders and reserve their openings in the lower deck."""

from dataclasses import dataclass, replace
from itertools import pairwise
from types import SimpleNamespace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.bridge_approaches import (
    DESIGN_TIE_IN_M,
    GroundRoadArm,
)
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.bridges import (
    cap_mesh,
    edge_girders,
    edge_guards,
    slab,
)
from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from outshine.architecture.transport.footbridge_truss import (
    FootbridgeTruss,
    fit_footbridge_trusses,
)
from outshine.architecture.transport.pavement_paint import draw_projected_paint
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.rail_parameters import BALLAST_DEPTH
from outshine.architecture.transport.ramp_lane_packing import (
    LANE_GIRDER_WIDTH_M,
    pack_ramp_lanes,
)
from outshine.architecture.transport.road_bridge_networks import fit_bridge_surface
from outshine.architecture.transport.road_bridges import _lower_routes
from outshine.architecture.transport.stacked_bridge_approaches import (
    SHORE_PATH_CROSSFALL,
    StackedBridgeApproach,
    _anchor_cuts,
    _retaining_wall,
    fit_stacked_bridge_approaches,
    shore_ground,
)
from outshine.architecture.transport.stacked_bridge_ramps import (
    EDGE_GIRDER_SLAB_DEPTH_M,
    WALK_BEAM_SPAN_M,
    _ramp_supports,
    fit_stacked_bridge_ramps,
)
from outshine.architecture.transport.surface import close_surface
from outshine.architecture.transport.viaducts import (
    PIER_RADIUS_M,
    VEHICLE_CLEARANCE_M,
    Viaduct,
    _draw_shore,
    carried_clearance,
)
from outshine.architecture.transport.walk_landings import (
    WalkLanding,
    fit_walk_landing,
    ground_with_landing,
)
from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.polygons import polygons
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.ground_surface import (
    ROAD_WIDTH,
    indexed_surface_elevations,
    route_area,
)

FEEDER_TIE_REACH_M = 40.0
DECK_ATTACHMENT_REACH_M = 15.0
FIT_CLEARANCE_MARGIN_M = 0.15
TRACK_RISE = BALLAST_DEPTH + RAIL_TOP_ABOVE_BED
LANDING_ARM_WIDTHS = 4.0
LANDING_SNAP_MARGIN_M = 5e-6
RAIL_CLEARANCE_MARGIN_M = 0.02
SHARED_PIER_RADIUS_M = 0.6


@dataclass(frozen=True, slots=True)
class FeederLayout:
    footprint: shapely.Polygon
    axes: tuple
    ties: tuple
    tails: tuple
    seam: shapely.LineString
    arms: tuple[GroundRoadArm, ...]
    landings: tuple


@dataclass(frozen=True, kw_only=True)
class BridgeFeeder(StackedBridgeApproach):
    seed: Mesh
    axes: tuple
    grades: np.ndarray
    lower_routes: tuple
    trusses: tuple[FootbridgeTruss, ...] = ()
    ground_paint: shapely.Geometry | None = None
    walk_landing: WalkLanding | None = None


def _tie_edge(axis, width):
    before, end = np.asarray(axis.coords)[-2:]
    along = end - before
    across = along[::-1] * [-1, 1] / np.linalg.norm(along)
    return shapely.LineString(end + np.outer([-0.5, 0.5], across * width))


def _junction_arms(feeder, ordinary):
    arms = feeder.ground.junction
    if not arms:
        return ()
    if ordinary is not None:
        strip = route_area(ordinary, feeder.width)
        if not any(strip.intersects(route_area(arm.axis, arm.width)) for arm in arms):
            return ()
    clipped = []
    for arm in arms:
        reach = min(LANDING_ARM_WIDTHS * arm.width, arm.axis.length - 4.0)
        if reach < arm.width:
            return ()
        clipped.append(replace(arm, axis=substring(arm.axis, 0.0, reach)))
    return tuple(clipped)


def _feeder_layout(upper, group):
    traced = np.asarray(group[0].axis.coords)
    link = shapely.LineString(traced[-2:])
    mouth = link.intersection(upper.footprint.boundary)
    if mouth.geom_type != "Point" or mouth.is_empty:
        return None
    axes, ties, tails = [], [], []
    arms, landings = [], []
    tie_reach = DESIGN_TIE_IN_M if group[0].outbound else FEEDER_TIE_REACH_M
    for feeder in group:
        street = shapely.LineString(feeder.ground.points)
        reach = min(tie_reach, street.length - 5.0)
        tail = substring(street, 0, reach) if reach >= 6.0 else None
        street_arms = _junction_arms(feeder, tail)
        if street_arms:
            tail = street
            footprint = shapely.union_all(
                [
                    route_area(tail, feeder.width),
                    *(route_area(arm.axis, arm.width) for arm in street_arms),
                ],
                grid_size=1e-6,
            )
            landings.append((shapely.Point(tail.coords[-1]), footprint))
            arms.extend(street_arms)
            ties.extend(_tie_edge(arm.axis, arm.width) for arm in street_arms)
        elif tail is None:
            return None
        else:
            ties.append(_tie_edge(tail, feeder.width))
        coords = np.asarray(tail.coords)
        axes.append(shapely.LineString([*coords[:0:-1], *feeder.axis.coords]))
        tails.append(tail)
    widths = [feeder.width for feeder in group]
    strip = shapely.union_all(
        [
            *(
                route_area(axis, width)
                for axis, width in zip(axes, widths, strict=True)
            ),
            *(landing for _, landing in landings),
        ],
        grid_size=1e-6,
    )
    attachment = mouth.buffer(DECK_ATTACHMENT_REACH_M)
    if group[0].outbound:
        attachment = attachment.union(link.buffer(max(widths), quad_segs=2))
    footprint = strip.difference(attachment.intersection(upper.footprint))
    seam = shapely.line_merge(
        strip.intersection(attachment).intersection(upper.footprint.boundary)
    )
    if (
        footprint.geom_type != "Polygon"
        or seam.is_empty
        or seam.length < min(widths) / 2
    ):
        return None
    if landings and any(
        tie.difference(footprint.boundary.buffer(LANDING_SNAP_MARGIN_M)).length > 1e-6
        for tie in ties
    ):
        return None
    return FeederLayout(
        footprint,
        tuple(axes),
        tuple(ties),
        tuple(tails),
        seam,
        tuple(arms),
        tuple(landings),
    )


def _landing_walk_edges(footprint, landing, features):
    if landing.is_empty:
        return ()
    width = ROAD_WIDTH["path"]
    paths = [
        route_area(axis, width)
        for axis, tags in features
        if tags.get("class") == "path" and shapely.dwithin(axis, landing, width / 2)
    ]
    return _walk_contact_edges(footprint, landing, paths)


def _walk_contact_edges(footprint, landing, paths):
    width = ROAD_WIDTH["path"]
    contact = footprint.boundary.intersection(
        landing.buffer(LANDING_SNAP_MARGIN_M)
    ).intersection(shapely.union_all(paths))
    return tuple(
        edge
        for edge in shapely.get_parts(shapely.line_merge(contact))
        if edge.geom_type == "LineString" and edge.length >= width / 4
    )


def _shared_ground_paths(group, tails, features):
    joins = {}
    width = ROAD_WIDTH["path"]
    for feeder, tail in zip(group, tails, strict=True):
        strip = route_area(tail, width)
        nodes = shapely.points(feeder.ground.points)
        aligned = shapely.LineString(feeder.ground.points).buffer(2e-6)
        for axis, tags in features:
            if tags.get("class") != "path" or not axis.intersects(strip):
                continue
            vertices = shapely.points(shapely.get_coordinates(axis))
            if not np.any(shapely.dwithin(nodes[:, None], vertices, 2e-6)):
                continue
            if axis.intersection(aligned).length > 1e-3:
                continue
            joins[axis] = joins.get(axis, shapely.Polygon()).union(strip)
    return joins


def _clears_upper_deck(top, deck, join):
    occupied = deck.footprint.difference(join.buffer(5e-6))
    panels = shapely.polygons(top.vertices[top.triangles, :2])
    overlap = shapely.intersection(panels, occupied)
    faces = np.flatnonzero(shapely.area(overlap) > 1e-9)
    xy, owner = shapely.get_coordinates(overlap[faces], return_index=True)
    if not len(xy):
        return True
    above = deck.soffit(xy) - face_height(top, faces[owner], xy)
    return bool(np.all(above >= VEHICLE_CLEARANCE_M - 2e-6))


def _building_floors(top, footprint, volumes, depth):
    for volume in volumes:
        if not footprint.intersects(volume.footprint):
            continue
        area = footprint.intersection(volume.footprint)
        if area.area <= 1e-8:
            continue
        roof = Mesh(*cap_mesh(area, lambda xy, z=volume.top: np.full(len(xy), z)))
        points, above, _ = surface_overlay(top, roof, area)
        if not len(points):
            continue
        road = face_height(top, above, points)
        if (road <= volume.bottom - VEHICLE_CLEARANCE_M).all():
            continue
        if (road - depth < volume.top + FIT_CLEARANCE_MARGIN_M - 2e-6).any():
            yield roof, area, FIT_CLEARANCE_MARGIN_M


def _draft_feeder(
    source,
    upper,
    lower,
    group,
    vertices,
    quads,
    *,
    building_volumes=(),
    shared=False,
    layout=None,
    road_paint=None,
    lane_axes=(),
    landing_exclusions=None,
):
    layout = _feeder_layout(upper, group) if layout is None else layout
    if layout is None:
        return None
    footprint, seam = layout.footprint, layout.seam
    context = source.road_bridge_context[1]
    landing = shapely.union_all([area for _, area in layout.landings])
    path_joins = _shared_ground_paths(group, layout.tails, context) if shared else {}
    lower_routes = tuple(
        _lower_routes(
            footprint,
            [shapely.Point(tail.coords[0]) for tail in layout.tails],
            layout.tails,
            context,
            rise={"rail": TRACK_RISE, "transit": TRACK_RISE},
            landings=tuple(
                (node, pad.buffer(LANDING_SNAP_MARGIN_M))
                for node, pad in layout.landings
            ),
            ground_joins=path_joins,
        )
    )
    ground = shore_ground(source, footprint, vertices, quads)
    depth = EDGE_GIRDER_SLAB_DEPTH_M
    foot_edges = (
        *_landing_walk_edges(footprint, landing, context),
        *(
            edge
            for axis, strip in path_joins.items()
            for edge in _walk_contact_edges(
                footprint, strip, [route_area(axis, ROAD_WIDTH["path"])]
            )
        ),
    )
    foot_segments = [
        shapely.LineString([a, b])
        for edge in foot_edges
        for a, b in pairwise(edge.coords)
        if a != b
    ]
    walk_landing = None
    try:
        breaks = _anchor_cuts(foot_segments, footprint) if foot_segments else ()
        mesh = patch_mesh(
            footprint,
            ground.height,
            np.zeros(2),
            3.5 if layout.landings else 3.0,
            breaks=breaks,
        )
        pinned = mesh.vertices.copy()
        contact = shapely.dwithin(shapely.points(pinned[:, :2]), seam, 2e-6)
        pinned[contact, 2] = upper.height(pinned[contact, :2])
        joins = (*layout.ties, *foot_edges, seam)
        seed = Mesh(pinned, mesh.triangles)
        axes = (*layout.axes, *(arm.axis for arm in layout.arms), *lane_axes)
        grades = np.array(
            [
                *(feeder.grade for feeder in group),
                *(arm.grade for arm in layout.arms),
                *np.full(len(lane_axes), min(feeder.grade for feeder in group)),
            ]
        )
        corridors = (
            tuple(
                (feeder.axis, feeder.width, feeder.grade, SHORE_PATH_CROSSFALL)
                for feeder in group
            )
            if shared
            else ()
        )

        def solve(seed, support, blend=False):
            def fit(floors=()):
                return fit_bridge_surface(
                    seed,
                    axes,
                    grades,
                    joins,
                    lower_routes,
                    (),
                    support,
                    source,
                    slab_depth=depth,
                    clearance_floors=floors,
                    bounded_corridors=corridors,
                    crossfall_contacts=layout.ties if blend else (),
                )

            top = fit()
            if top is not None and building_volumes:
                floors = tuple(
                    _building_floors(top, footprint, building_volumes, depth)
                )
                if floors:
                    top = fit(floors)
                    if top is not None and any(
                        _building_floors(top, footprint, building_volumes, depth)
                    ):
                        return None
            return (
                top
                if top is not None and _clears_upper_deck(top, upper, seam)
                else None
            )

        top = solve(seed, ground)
        if (
            top is None
            and shared
            and landing_exclusions is not None
            and len(group) == len(layout.ties) == 1
            and not layout.landings
            and not foot_edges
        ):
            apron = fit_walk_landing(
                ground,
                shapely.LineString(group[0].ground.points),
                layout.ties[0],
                group[0].grade,
                landing_exclusions,
                building_volumes,
                context,
            )
            if apron is not None:
                support = ground_with_landing(ground, apron, footprint)
                softened = pinned.copy()
                softened[~contact, 2] = support.height(softened[~contact, :2])
                apron_seed = Mesh(softened, mesh.triangles)
                top = solve(apron_seed, support)
                if top is not None:
                    walk_landing = apron
                    ground = support
                    seed = apron_seed
        if shared and top is None:
            top = solve(seed, ground, blend=True)
        if top is None:
            return None
        solid = close_surface(top, depth)
    except ValueError:
        return None
    earthworks = (
        shapely.union_all(
            [
                route_area(tail, feeder.width)
                for tail, feeder in zip(layout.tails, group, strict=True)
            ]
        )
        .union(landing)
        .intersection(footprint)
        .difference(shapely.union_all([area for area, _, _ in lower_routes]))
    )
    supports = []
    trusses = []
    pier_radius = SHARED_PIER_RADIUS_M if shared else PIER_RADIUS_M
    height = (
        indexed_surface_elevations((top.vertices, top.triangles)) if shared else None
    )
    for axis, route in zip(layout.axes, group, strict=True):
        ground_bearing = (
            axis.project(shapely.Point(route.axis.coords[0])) if shared else None
        )
        bearings = _ramp_supports(
            source,
            axis,
            footprint,
            earthworks,
            lower_routes,
            lower,
            pier_radius=pier_radius,
            bearing_start=ground_bearing,
        )
        if shared:
            fit = fit_footbridge_trusses(
                axis,
                bearings,
                ground_bearing,
                footprint,
                route.width,
                height,
                WALK_BEAM_SPAN_M,
            )
            if fit is None:
                return None
            trusses.extend(fit)
        for point, column in bearings:
            if all(not column.intersects(existing) for _, existing in supports):
                supports.append((point, column))
    return BridgeFeeder(
        footprint,
        shapely.Polygon() if shared else footprint,
        earthworks,
        joins,
        top,
        solid,
        _retaining_wall(top, earthworks, ground, depth),
        source_layer=upper.outline_layer,
        walks=footprint if shared else shapely.Polygon(),
        supports=tuple(supports),
        slab_depth=depth,
        relayered_axes=tuple(
            dict.fromkeys(axis for feeder in group for axis in feeder.owned_axes)
        ),
        replaced_surface=shapely.Polygon(),
        at_grade=landing if layout.landings else None,
        seed=seed,
        axes=axes,
        grades=grades,
        lower_routes=lower_routes,
        trusses=tuple(trusses),
        road_paint=road_paint,
        walk_landing=walk_landing,
    )


def _reaches_water_deck(group, crossing, shared):
    return all(
        all(
            level == crossing.layer or (shared and 0 < level < crossing.layer)
            for level, _ in route.owned_axes
        )
        and route.axis.difference(crossing.footprint).length > route.width
        and route.axis.intersection(crossing.footprint).length < route.width
        for route in group
    )


def _packed_layout(deck, group, strip):
    layout = _feeder_layout(deck, group)
    if layout is None:
        return None
    landing = shapely.union_all(
        [
            *(
                route_area(tail, route.width)
                for tail, route in zip(layout.tails, group, strict=True)
            ),
            *(area for _, area in layout.landings),
        ]
    )
    footprint = shapely.union_all([strip, landing], grid_size=1e-6).difference(
        deck.footprint
    )
    seam = shapely.line_merge(strip.intersection(deck.footprint.boundary))
    if footprint.geom_type != "Polygon" or seam.is_empty:
        return None
    return replace(layout, footprint=footprint, seam=seam)


def _match_ground_carriageway(feeder):
    ground = feeder.ground
    marked = ground.marked_road
    if marked is None:
        return feeder
    points = np.asarray(marked.axis.coords)
    junction = ground.junction if len(points) == len(ground.points) else ()
    return replace(
        feeder,
        ground=replace(ground, points=points, junction=junction),
        width=marked.width,
        grade=min(feeder.grade, marked.grade),
    )


def _fit_packed_carriageways(
    source, crossing, deck, roads, walks, grid, occupied, buildings
):
    if crossing.road_paint is None or crossing.cantilever is None or len(roads) != 2:
        return {}
    walking = tuple(
        layout.footprint
        for group in walks
        if (layout := _feeder_layout(deck, group)) is not None
    )
    packed = pack_ramp_lanes(
        crossing.span, crossing.cantilever.carriageway_m, roads, walking
    )
    if packed is None:
        return {}
    fitted = {}
    reserve = shapely.union_all([occupied, *walking])
    for group, ribbon in zip(roads, packed, strict=True):
        grounded = tuple(_match_ground_carriageway(feeder) for feeder in group)
        layout = _packed_layout(deck, grounded, ribbon.area)
        if layout is None or layout.footprint.intersection(reserve).area > 1e-6:
            return {}
        lane_axes = tuple(
            line
            for axis in ribbon.axes
            for line in shapely.get_parts(axis.intersection(layout.footprint))
            if line.geom_type == "LineString" and line.length > 1e-3
        )
        feeder = _draft_feeder(
            source,
            deck,
            None,
            grounded,
            *grid,
            building_volumes=buildings,
            layout=layout,
            road_paint=ribbon.paint.union(ribbon.ground_paint).intersection(
                layout.footprint
            ),
            lane_axes=lane_axes,
        )
        if feeder is None:
            return {}
        fitted[id(group)] = replace(
            feeder, ground_paint=ribbon.ground_paint.difference(layout.footprint)
        )
        reserve = reserve.union(feeder.footprint)
    return fitted


def fit_water_bridge_feeders(
    source,
    crossings,
    vertices,
    quads,
    occupied,
    *,
    building_volumes=(),
    ground_reservations=None,
):
    discover = getattr(source, "road_bridge_feeders", None)
    shared_feeders = getattr(source, "shared_bridge_feeders", None)
    if discover is None and shared_feeders is None:
        return crossings, ()
    revised = []
    feeders = []
    for crossing in crossings:
        pavement = crossing.pavement
        if crossing.outline_id is None or crossing.steps is not None:
            revised.append(crossing)
            continue
        span = crossing.span
        deck = SimpleNamespace(
            footprint=crossing.footprint,
            outline_layer=crossing.layer,
            height=span.height,
            soffit=lambda xy, span=span, depth=crossing.thickness: (
                span.height(xy) - depth
            ),
        )
        paths = shapely.union_all(crossing.path_areas)
        pedestrian = crossing.pedestrian_paving
        openings = []
        roads = (
            tuple(
                group
                for group in discover(
                    crossing.layer, crossing.footprint, include_single=True
                )
                if _reaches_water_deck(group, crossing, False)
            )
            if discover is not None and not pavement.is_empty
            else ()
        )
        walks = (
            tuple(
                group
                for group in shared_feeders(crossing.layer, crossing.footprint)
                if _reaches_water_deck(group, crossing, True)
            )
            if shared_feeders is not None and not paths.is_empty
            else ()
        )
        if not roads and not walks:
            revised.append(crossing)
            continue
        if isinstance(occupied, tuple):
            occupied = shapely.union_all(occupied)
        packed = _fit_packed_carriageways(
            source,
            crossing,
            deck,
            roads,
            walks,
            (vertices, quads),
            occupied,
            building_volumes,
        )
        for shared, groups, surface, other in (
            (False, roads, pavement, paths),
            (True, walks, paths, pavement),
        ):
            for group in groups:
                feeder = packed.get(id(group)) or _draft_feeder(
                    source,
                    deck,
                    None,
                    group,
                    vertices,
                    quads,
                    building_volumes=building_volumes,
                    shared=shared,
                    landing_exclusions=(
                        occupied.union(ground_reservations)
                        if shared and ground_reservations is not None
                        else None
                    ),
                )
                if (
                    feeder is None
                    or feeder.footprint.intersection(occupied).area > 1e-6
                ):
                    continue
                mouth = feeder.joins[-1]
                if mouth.intersection(surface.buffer(2e-6)).length < 0.8 * mouth.length:
                    continue
                contact = (
                    mouth.buffer(
                        max(route.width for route in group) / 2, cap_style="flat"
                    )
                    .intersection(crossing.footprint)
                    .difference(other)
                )
                if shared:
                    pedestrian = shapely.union_all([pedestrian, contact])
                    openings.append(mouth)
                else:
                    pavement = pavement.union(contact)
                occupied = occupied.union(feeder.footprint)
                if feeder.walk_landing is not None:
                    occupied = occupied.union(feeder.walk_landing.footprint)
                feeders.append(feeder)
        if openings or pavement is not crossing.pavement:
            crossing = replace(
                crossing,
                pavement=pavement,
                pedestrian_paving=pedestrian,
                bank_contact=shapely.union_all([crossing.bank_contact, *openings])
                if openings
                else crossing.bank_contact,
            )
        revised.append(crossing)
    return revised, _separate_feeder_supports(feeders)


def draw_water_bridge_feeder(meshes, feeder, height, extent):
    def add(material, vertices, faces):
        xyz, triangles = crop_triangles(vertices, np.asarray(faces), extent.bounds)
        if len(triangles):
            meshes.add(material, xyz, triangles)

    if not extent.intersects(feeder.footprint):
        return
    local = SimpleNamespace(add=add)
    _draw_shore(local, feeder, feeder.pavement, shapely.Polygon())
    if feeder.road_paint is not None:
        paint = shapely.get_parts(feeder.road_paint.intersection(extent))
        draw_projected_paint(local, paint, feeder.top.vertices, feeder.top.triangles)
    outline = shapely.orient_polygons(feeder.footprint)
    top = SimpleNamespace(height=feeder.heights)
    access = (*feeder.joins, feeder.earthworks)
    if feeder.walks.is_empty:
        if feeder.road_paint is None:
            edge_girders(local, outline, top, access)
        else:
            edge_girders(local, outline, top, access, width=LANE_GIRDER_WIDTH_M)
    else:
        edge_guards(
            local,
            outline,
            top,
            access,
            all_edges=True,
            join_corners=True,
            section_length=1.8,
        )
    for point, column in feeder.supports:
        if extent.intersects(column):
            depth = float((feeder.soffit(point[None]) - height(point[None]))[0])
            if depth > 0:
                slab(local, "bridge deck", column, feeder.soffit, depth + 0.23)
    for truss in feeder.trusses:
        truss.draw(local)


def _rail_heads(feeder, formations):
    lo, hi = np.asarray(feeder.footprint.bounds).reshape(2, 2)
    heads, beds = [], []
    for formation, products in formations:
        if not formation.footprint.intersects(feeder.footprint):
            continue
        beds.append(formation.footprint)
        for material, points, faces in products:
            if material != "rail head":
                continue
            triangles = points[faces]
            xy = triangles[:, :, :2]
            near = ((xy.max(axis=1) >= lo) & (xy.min(axis=1) <= hi)).all(axis=1)
            panels = shapely.polygons(xy[near])
            valid = (shapely.area(panels) > 1e-10) & shapely.intersects(
                panels, feeder.footprint
            )
            heads.append(triangles[near][valid])
    if not any(len(head) for head in heads):
        return None, shapely.union_all(beds)
    xyz = np.concatenate(heads).reshape(-1, 3)
    return Mesh(xyz, np.arange(len(xyz)).reshape(-1, 3)), shapely.union_all(beds)


def _fit_over_rail(source, upper, lower, feeder, formations, vertices, quads):
    heads, beds = _rail_heads(feeder, formations)
    supports = tuple(
        (point, column)
        for point, column in feeder.supports
        if not beds.intersects(column)
    )
    if len(supports) != len(feeder.supports):
        feeder = replace(feeder, supports=supports)
    if heads is None:
        return feeder
    xy, above, below = surface_overlay(feeder.top, heads, feeder.footprint)
    gap = face_height(feeder.top, above, xy) - face_height(heads, below, xy)
    required = LOWER_CLEARANCE["rail"]
    if np.all(gap >= feeder.slab_depth + required - 2e-6):
        return feeder
    ground = shore_ground(source, feeder.footprint, vertices, quads)
    top = fit_bridge_surface(
        feeder.seed,
        feeder.axes,
        feeder.grades,
        feeder.joins,
        feeder.lower_routes,
        (),
        ground,
        source,
        slab_depth=feeder.slab_depth,
        clearance_floors=(
            (heads, feeder.footprint, required + RAIL_CLEARANCE_MARGIN_M),
        ),
    )
    if top is None or not _clears_upper_deck(top, upper, feeder.joins[-1]):
        return None
    revised = replace(
        feeder,
        top=top,
        solid=close_surface(top, feeder.slab_depth),
        retaining=_retaining_wall(top, feeder.earthworks, ground, feeder.slab_depth),
    )
    return (
        revised if _feeder_clearance(revised, lower, plan=False) is not None else None
    )


def fit_feeders_over_rails(source, decks, formations, vertices, quads):
    if not formations:
        return {}, ()
    lower = {
        deck.stack_key: deck
        for deck in decks
        if isinstance(deck, Viaduct) and deck.stack_spacing == 0
    }
    revisions, unresolved = {}, []
    for deck in decks:
        if (
            not isinstance(deck, Viaduct)
            or not deck.stack_spacing
            or deck.stack_key not in lower
        ):
            continue
        approaches = list(deck.shore_approaches)
        for index, feeder in enumerate(approaches):
            if not isinstance(feeder, BridgeFeeder):
                continue
            revised = _fit_over_rail(
                source, deck, lower[deck.stack_key], feeder, formations, vertices, quads
            )
            if revised is feeder:
                continue
            if revised is None or any(
                other is not None
                and other is not feeder
                and not _feeders_clear(revised, other)
                for other in approaches
            ):
                unresolved.extend(feeder.owned_axes)
                approaches[index] = None
            else:
                approaches[index] = revised
        if any(
            a is not b for a, b in zip(approaches, deck.shore_approaches, strict=True)
        ):
            revisions[id(deck)] = replace(
                deck, shore_approaches=tuple(a for a in approaches if a is not None)
            )
    return revisions, tuple(unresolved)


def _feeder_clearance(feeder, lower, *, plan):
    floors = []
    flat = lower.footprint
    for shore in lower.shore_approaches:
        replaced = shore.replaced_surface
        flat = flat.difference(shore.footprint if replaced is None else replaced)
        for area in polygons(shore.footprint.intersection(feeder.footprint)):
            xy, own, below = surface_overlay(feeder.top, shore.top, area)
            if not len(xy):
                continue
            difference = face_height(feeder.top, own, xy) - face_height(
                shore.top, below, xy
            )
            if (
                difference.min()
                >= feeder.slab_depth + carried_clearance(lower.tracks) - 2e-6
            ):
                continue
            if (
                difference.max() <= -shore.slab_depth - VEHICLE_CLEARANCE_M + 2e-6
                or plan
                and difference.max() < 0.0
            ):
                floors.append(
                    (feeder.top, area, VEHICLE_CLEARANCE_M + FIT_CLEARANCE_MARGIN_M)
                )
            else:
                return None
    triangles = feeder.top.vertices[feeder.top.triangles]
    overlap = shapely.intersection(shapely.polygons(triangles[:, :, :2]), flat)
    present = np.flatnonzero(shapely.area(overlap) > 1e-9)
    xy, within = shapely.get_coordinates(overlap[present], return_index=True)
    if len(xy):
        delta = face_height(feeder.top, present[within], xy) - lower.height(xy)
        if (
            delta.min() < feeder.slab_depth + carried_clearance(lower.tracks) - 2e-6
            and delta.max() > -SLAB_DEPTH - VEHICLE_CLEARANCE_M + 2e-6
        ):
            return None
    return floors


def _feeders_clear(first, second):
    overlap = first.footprint.intersection(second.footprint)
    for area in polygons(overlap):
        if area.area <= 1e-7:
            continue
        xy, own, other = surface_overlay(first.top, second.top, area)
        if not len(xy):
            return False
        gap = face_height(first.top, own, xy) - face_height(second.top, other, xy)
        if (
            gap.min() < first.slab_depth + VEHICLE_CLEARANCE_M - 2e-6
            and gap.max() > -second.slab_depth - VEHICLE_CLEARANCE_M + 2e-6
        ):
            return False
    return True


def _separate_feeder_supports(feeders):
    if len(feeders) < 2:
        return tuple(feeders)
    result = []
    for current in feeders:
        other_spans = shapely.union_all(
            [other.footprint for other in feeders if other is not current]
        )
        supports = tuple(
            (point, column)
            for point, column in current.supports
            if not other_spans.intersects(column)
        )
        result.append(replace(current, supports=supports))
    return tuple(result)


def _feeder_groups(group):
    yield group
    if group[0].outbound and len(group) > 1:
        by_reach = tuple(sorted(group, key=lambda branch: branch.axis.length))
        for count in range(len(group) - 1, 0, -1):
            yield by_reach[:count]


def _fit_feeder_group(
    source, upper, original_lower, lower, vertices, quads, group, fitted, floors
):
    feeder = _draft_feeder(source, upper, lower, group, vertices, quads)
    if feeder is None or any(not _feeders_clear(feeder, a) for a in fitted):
        return None
    required = _feeder_clearance(feeder, lower, plan=True)
    if required is None:
        return None
    adjusted = lower
    if required:
        adjusted = fit_stacked_bridge_approaches(
            source,
            original_lower,
            vertices,
            quads,
            clearance_floors=(*floors, *required),
        )
        if {a.footprint for a in adjusted.shore_approaches} != {
            a.footprint for a in lower.shore_approaches
        }:
            return None
    if any(
        _feeder_clearance(item, adjusted, plan=False) is None
        for item in (*fitted, feeder)
    ):
        return None
    return feeder, adjusted, required


def fit_stacked_bridge_feeders(source, upper, original_lower, lower, vertices, quads):
    discover = getattr(source, "road_bridge_feeders", None)
    if discover is None or not any(
        a.replaced_surface is not None for a in lower.shore_approaches
    ):
        return upper, lower
    fitted, floors, sleeves = [], [], []
    args = source, upper, original_lower
    for branches in discover(upper.outline_layer, upper.footprint):
        for group in _feeder_groups(branches):
            result = _fit_feeder_group(
                *args, lower, vertices, quads, group, fitted, floors
            )
            if result is not None:
                break
        else:
            continue
        feeder, lower, required = result
        fitted.append(feeder)
        floors.extend(required)
        for path in group:
            end = path.axis.coords[-1]
            last_link = shapely.LineString(path.axis.coords[-2:])
            sleeves.extend(
                (
                    route_area(last_link, path.width),
                    shapely.Point(end).buffer(path.width / 2),
                )
            )
    if not fitted:
        return upper, lower
    contact = shapely.union_all(sleeves).intersection(upper.footprint)
    return replace(
        upper,
        shore_approaches=_separate_feeder_supports(fitted),
        pavement=upper.pavement.union(contact),
        lane_space=upper.lane_space.union(contact),
    ), lower


def fit_stacked_bridges(source, decks, vertices, quads):
    lower = {
        deck.stack_key: deck
        for deck in decks
        if isinstance(deck, Viaduct) and deck.stack_spacing == 0
    }
    fitted = {
        key: fit_stacked_bridge_approaches(source, deck, vertices, quads)
        for key, deck in lower.items()
    }
    upper = {}
    for deck in decks:
        if (
            not isinstance(deck, Viaduct)
            or not deck.stack_spacing
            or deck.stack_key not in fitted
        ):
            continue
        key = deck.stack_key
        deck, fitted[key] = fit_stacked_bridge_feeders(
            source, deck, lower[key], fitted[key], vertices, quads
        )
        upper[key] = fit_stacked_bridge_ramps(
            source, deck, fitted[key], vertices, quads
        )
    result = []
    for deck in decks:
        if isinstance(deck, Viaduct) and deck.stack_spacing is not None:
            profiles = upper if deck.stack_spacing else fitted
            deck = profiles.get(deck.stack_key, deck)
        result.append(deck)
    return tuple(result)
