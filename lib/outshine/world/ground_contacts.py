"""Fit open ground, station access and structures at their contacts."""

import itertools
from dataclasses import replace
from functools import cache, partial
from types import SimpleNamespace

import numpy as np
import shapely
from shapely.geometry import box

from outshine.architecture.buildings.building_foundations import (
    BuildingStamps,
)
from outshine.architecture.buildings.hall_concourses import HallConcourse
from outshine.architecture.buildings.hall_exits import open_hall_exits
from outshine.architecture.buildings.platform_passages import (
    passage_sites,
    trim_platform_contacts,
)
from outshine.architecture.buildings.plinth_grade_contacts import PlinthGradeContacts
from outshine.architecture.buildings.rail_cross_track_covers import raised_track_covers
from outshine.architecture.buildings.station_earthworks import EarthworkFaces
from outshine.architecture.buildings.station_grade import (
    fit_deck_clearance,
    station_grade,
)
from outshine.architecture.buildings.station_walks import fit_platform_access
from outshine.architecture.buildings.surface_platforms import (
    SurfacePlatform,
    ballast_partition,
    platform_rims,
    station_footprint,
    station_walk_reservations,
)
from outshine.architecture.covered_access import PassagePlan
from outshine.architecture.site_plan import HallRejection
from outshine.architecture.station_access import StationAccess
from outshine.architecture.transport.bank_cycle_passages import (
    bank_continuations,
    draw_bank_returns,
    grade_bank_paths,
    lower_bank_ride,
    share_bank_passage,
)
from outshine.architecture.transport.bank_cycleways import bank_cycleways
from outshine.architecture.transport.bank_fork import continue_bank_forks
from outshine.architecture.transport.bank_head_passages import (
    draw_bank_bore,
    extend_bank_passage,
    reseat_bank_stairs,
)
from outshine.architecture.transport.bank_junction import JunctionPanel
from outshine.architecture.transport.bank_stair_links import (
    TerminalLanding,
    join_bank_stairs,
)
from outshine.architecture.transport.bank_walk import CrossingExit
from outshine.architecture.transport.bridge_approach import earthwork_meshes
from outshine.architecture.transport.bridge_banks import (
    BANK_REACH_M,
    RAIL_BANK_REACH_M,
    BankSlope,
    RoadBankContact,
    approach_banks,
    bank_protection,
    bank_rim,
    bank_slopes,
    refine_bank_surface,
    road_approach_banks,
)
from outshine.architecture.transport.bridge_contacts import bank_cuts
from outshine.architecture.transport.bridge_junctions import (
    bank_ground_cut,
    clip_bank_junctions,
    crossing_features,
    junction_pavement,
    pave_tram_approaches,
)
from outshine.architecture.transport.bridge_seats import (
    fit_bridge_seat,
    seat_ground_mesh,
    seat_joins_ground,
)
from outshine.architecture.transport.bridges import retaining_edge_guards
from outshine.architecture.transport.construction_closures import (
    draw_construction_closures,
)
from outshine.architecture.transport.covered_waterways import (
    draw_covered_waterway,
    plan_covered_waterways,
)
from outshine.architecture.transport.cycleway_approaches import cycleway_approaches
from outshine.architecture.transport.deck_rail_tunnels import (
    DeckPortalSite,
    plan_deck_tunnels,
)
from outshine.architecture.transport.deck_road_forks import (
    draw_deck_road_fork,
    plan_deck_road_forks,
)
from outshine.architecture.transport.deck_road_tunnels import (
    draw_deck_road_tunnel,
    plan_deck_road_tunnels,
)
from outshine.architecture.transport.deck_walk_links import (
    DeckWalkLink,
    deck_walk_links,
)
from outshine.architecture.transport.elevated_rail import (
    canonical_rail_deck_features,
    draw_track_hardware,
    plan_elevated_rail,
)
from outshine.architecture.transport.elevated_rail_forks import (
    connect_elevated_rail_forks,
    preserves_ground_rail_routes,
)
from outshine.architecture.transport.fords import submerged_ford_surfaces
from outshine.architecture.transport.funicular import (
    draw_funicular,
    funicular_owned_way,
)
from outshine.architecture.transport.graded_footways import grade_relative_walks
from outshine.architecture.transport.ground_crosswalks import ground_crosswalks
from outshine.architecture.transport.ground_lane_markings import ground_lane_markings
from outshine.architecture.transport.level_crossings import (
    plan_level_crossings,
    rail_walk_guides,
)
from outshine.architecture.transport.passage_pavement import GroundSections
from outshine.architecture.transport.paved_rail_approaches import (
    plan_paved_rail_approaches,
)
from outshine.architecture.transport.pavement_paint import (
    draw_pavement_finish,
    draw_projected_paint,
)
from outshine.architecture.transport.pedestrian_bridge_clearance import (
    pedestrian_bridge_clearance,
)
from outshine.architecture.transport.pedestrian_tunnels import (
    draw_pedestrian_tunnel,
    plan_pedestrian_tunnels,
)
from outshine.architecture.transport.platform_sources import (
    platform_ground_parts,
    platform_outlines,
)
from outshine.architecture.transport.rail_approaches import (
    ballast_shoulders,
    plan_rail_approaches,
)
from outshine.architecture.transport.rail_bank_contacts import join_bank_rail
from outshine.architecture.transport.rail_bridge_forks import (
    extend_fork_approach,
    retune_fork_to_ground_routes,
)
from outshine.architecture.transport.rail_crossing_approaches import (
    draw_crossing_approach,
    plan_crossing_approaches,
)
from outshine.architecture.transport.rail_cut_bores import plan_rail_cut_bores
from outshine.architecture.transport.rail_deck_splits import deck_splits
from outshine.architecture.transport.rail_design import default_rail_design
from outshine.architecture.transport.rail_finish import EmbeddedRailHeads
from outshine.architecture.transport.rail_gallery import draw_gallery
from outshine.architecture.transport.rail_itineraries import route_street_tram
from outshine.architecture.transport.rail_linked_diamonds import join_linked_diamonds
from outshine.architecture.transport.rail_network import (
    deck_tracks,
    reserved_deck_tracks,
    route_ground_rail,
)
from outshine.architecture.transport.rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH
from outshine.architecture.transport.rail_path_clearance import fit_railside_paths
from outshine.architecture.transport.rail_plaza_tracks import (
    pedestrian_plazas,
    plaza_switch_surfaces,
    plaza_track_layout,
    unclaimed_plaza_tracks,
)
from outshine.architecture.transport.rail_plazas import draw_rail_plaza
from outshine.architecture.transport.rail_tunnels import (
    draw_rail_tunnel,
    plan_rail_tunnels,
)
from outshine.architecture.transport.rail_walk_spans import bridge_walk_gaps
from outshine.architecture.transport.rail_water_spans import (
    bank_rail_covers,
    split_bank_area,
)
from outshine.architecture.transport.relative_walk_approaches import (
    measure_relative_walks,
    relative_walk_approaches,
    relative_walk_crossing_paths,
    relative_walk_layer,
)
from outshine.architecture.transport.river_walks import (
    bank_turns,
    draw_river_landings,
    fit_river_walk,
    river_walks,
)
from outshine.architecture.transport.road_benches import (
    available_road_benches,
    fit_road_benches,
)
from outshine.architecture.transport.road_bridge_networks import (
    RoadBridgeNetwork,
    fit_road_deck_landings,
    plan_road_bridge_networks,
)
from outshine.architecture.transport.road_bridge_rail import RoadBridgeRailClearances
from outshine.architecture.transport.road_bridges import (
    BridgeGround,
    RoadBridge,
)
from outshine.architecture.transport.road_islands import round_road_islands
from outshine.architecture.transport.road_tunnels import (
    draw_terrain_tunnel,
    plan_road_tunnels,
)
from outshine.architecture.transport.route_portals import is_rail_cut
from outshine.architecture.transport.service_walks import service_walk_courses
from outshine.architecture.transport.shared_rail import rail_tunnel_leads
from outshine.architecture.transport.stacked_bridge_feeders import (
    fit_feeders_over_rails,
)
from outshine.architecture.transport.stair_bank_access import bank_stairs
from outshine.architecture.transport.stair_branches import (
    StairApron,
    local_stair_branches,
    receiving_aprons,
)
from outshine.architecture.transport.stair_continuations import stair_continuations
from outshine.architecture.transport.stair_guards import (
    StairGuardSite,
    draw_stair_guards,
)
from outshine.architecture.transport.stair_hall_grades import (
    grade_hall_floors,
    plan_hall_grades,
)
from outshine.architecture.transport.stair_hall_landings import share_hall_landings
from outshine.architecture.transport.stair_landing_grades import (
    fit_landing_grades,
    landing_grade_breaks,
    landing_junctions,
)
from outshine.architecture.transport.stair_landings import LandingPiece, local_landings
from outshine.architecture.transport.stair_street_returns import connect_street_returns
from outshine.architecture.transport.stairs import (
    draw_stair_risers,
    local_stairways,
    station_rail_space,
)
from outshine.architecture.transport.stepped_bridge_landings import (
    stepped_bridge_landings,
)
from outshine.architecture.transport.surface_rail import (
    plan_surface_rail,
    surface_rail_axes,
    surface_rail_blockers,
)
from outshine.architecture.transport.trail_links import trail_links
from outshine.architecture.transport.tram_rails import (
    TRAM_SURFACE_OFFSETS,
    draw_embedded_tram_surface,
    draw_tram_approaches,
    street_tram_surfaces,
)
from outshine.architecture.transport.tram_routes import water_tram_links
from outshine.architecture.transport.tram_tunnels import (
    draw_tram_tunnel,
    plan_tram_tunnels,
)
from outshine.architecture.transport.tram_walks import fit_tram_walks
from outshine.architecture.transport.tunnel_guards import (
    RECESSED_GUARD_REACH_M,
    RETAINING_GUARD_DROP_M,
    draw_recessed_walk_guards,
    exposed_wall_crests,
)
from outshine.architecture.transport.viaduct_excavation import (
    excavation_wall_edges,
    pavement_excavation,
    viaduct_excavation,
)
from outshine.architecture.transport.viaduct_rail_forks import connect_viaduct_forks
from outshine.architecture.transport.viaduct_rail_landings import (
    connect_viaduct_turnouts,
    plan_viaduct_rail_landings,
)
from outshine.architecture.transport.viaduct_ramps import fit_viaduct_ramps
from outshine.architecture.transport.viaduct_road_landings import (
    fit_viaduct_road_landings,
)
from outshine.architecture.transport.viaduct_stairs import (
    draw_viaduct_stair,
    plan_viaduct_stairs,
)
from outshine.architecture.transport.viaducts import (
    Viaduct,
    viaduct_columns,
)
from outshine.architecture.transport.walk_wall_guards import (
    WalkGuardSite,
    bank_walk_edges,
    platform_guard_site,
    stair_walk_edges,
)
from outshine.architecture.transport.water_crossing_sites import fit_water_crossing_site
from outshine.geometry.mesh_buffers import (
    MeshBuffers,
    boundary_edges,
    ordered_rows,
    vertical_faces,
)
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.polygons import polygons
from outshine.materials.aeolian_sand import SAND_TRAIL_SHOULDER_M
from outshine.terrain.bank_cover import draw_bank_cover
from outshine.terrain.contact_surface import compound_ground
from outshine.terrain.cover_plan import plan_ground_cover
from outshine.terrain.forest_roadside import (
    junction_margins,
    pavement_margin_breaks,
    roadside_bands,
    shoulder_breaks,
    woodland_shoulders,
)
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    DIRT_ROAD_CENTRE_M,
    DIRT_ROAD_SHOULDER_M,
    MINERAL_TRAIL_SHOULDER_M,
    PASSAGE_WIDTH_M,
    PAVED_WALK_MATERIALS,
    ROUTE_MATERIALS,
    SOIL_MATERIALS,
    at_grade_routes,
    at_grade_width,
    carriageway_footprint,
    cut_terrain,
    replace_terrain_patch,
    route_area,
    stair_soil_edges,
    terrain_triangles,
    trim_walk_terrain_edges,
    walk_terrain_edges,
)
from outshine.terrain.lattice import overlap_indices, terrain_height
from outshine.terrain.native_tracks import (
    SAND_RUT_WIDTHS,
    native_footpaths,
    native_tracks,
    sandy_tracks,
)
from outshine.terrain.open_trails import paired_trails, trail_shoulders
from outshine.terrain.salt_tracks import salt_road_wear
from outshine.terrain.support_products import DeckFaces, SupportProducts
from outshine.terrain.surface_partition import partition_tile
from outshine.terrain.wall_ground import WallGround
from outshine.water.shore_grade import (
    SHORE_REACH_M,
    bank_walks,
    paved_revetments,
    shore_grade,
)
from outshine.water.shore_mesh import (
    dry_shore_edges,
    shore_walls,
    water_stage_contacts,
    water_stage_walls,
)
from outshine.water.water_surface import (
    clipped_water,
    maximum_water_height,
    unclaimed_channel_approaches,
)
from outshine.world.covered_footways import (
    covered_walk_sources,
    install_covered_footways,
)
from outshine.world.crossing_contacts import (
    install_crossing_fits,
    install_ground_passages,
    install_joint_crossings,
    install_service_walks,
)
from outshine.world.geometry_products import GroundContactFit
from outshine.world.passage_installation import install_passage_approach
from outshine.world.rail_approach_context import (
    contextual_rail_deck_height,
    plan_contextual_plaza_approaches,
    plan_contextual_water_decks,
)
from outshine.world.rail_deck_context import rail_deck_profiles


def _fit_deck_landings(
    architecture,
    source,
    decks,
    extent,
    vertices,
    quads,
    water,
    structures,
    cuts,
    junction_area,
    reservations,
):
    if not any(deck.stack_spacing and deck.prescribed_profile for deck in decks):
        return (), {}
    local = BridgeGround(source, vertices, quads)
    terrain = getattr(source, "road_terrain", None)

    def ground_for(area):
        if local.extent.covers(area):
            return local
        reach = max(abs(value) for value in area.bounds) + 3.0
        wider = None if terrain is None else terrain.grid(reach)
        if wider is None:
            return None
        xy, faces = wider
        overlap = overlap_indices(xy, vertices)
        if overlap is None:
            return None
        xy[overlap, 2] = vertices[:, 2]
        return BridgeGround(source, xy, faces)

    tunnels = (
        *architecture.rail_tunnels,
        *architecture.deck_road_tunnels,
        *(arm for fork in architecture.deck_road_forks for arm in fork.arms),
    )
    occupied = (
        water,
        *structures,
        *(deck.footprint for deck in decks),
        *(
            deck.footprint
            for deck in (*architecture.road_bridges, *architecture.bridge_networks)
        ),
    )
    protected = (
        *occupied,
        cuts,
        junction_area,
        *reservations,
        *(tunnel.bore.footprint for tunnel in tunnels),
        *(fork.footprint for fork in architecture.deck_road_forks),
    )
    result, revisions, fitted = fit_road_deck_landings(
        source,
        decks,
        ground_for,
        extent,
        occupied,
        protected,
        tunnels,
        approach_floors=tuple(
            (fork.floor, fork.footprint, 4.65) for fork in architecture.deck_road_forks
        ),
    )
    if fitted is not None and fitted.patch is not None:
        architecture.landing_ground = fitted
    elif fitted is not None:
        overlap = overlap_indices(fitted.vertices, vertices)
        if overlap is None:
            raise ValueError("Graded landings must share the terrain lattice")
        vertices[:, 2] = fitted.vertices[overlap, 2]
    return result, revisions


def _install_bridge_seats(networks, vertices, faces, extent, protected):
    revised = []
    work = shapely.Polygon()
    for deck in networks:
        seats = []
        for seat in deck.ground_seats:
            area = seat.work_area
            if (
                not extent.covers(area)
                or area.intersection(protected).area > 0
                or area.intersection(work).area > 0
            ):
                continue
            ground = seat_ground_mesh(vertices, faces, area)
            if not seat_joins_ground(seat, ground):
                seat = fit_bridge_seat(deck.top, ground, seat.footprint, area)
                if seat is None:
                    continue
            patch = seat.terrain
            vertices, faces = replace_terrain_patch(
                vertices, faces, patch.vertices, patch.triangles
            )
            seats.append(seat)
            work = work.union(area)
        revised.append(
            replace(deck, ground_seats=tuple(seats)) if deck.ground_seats else deck
        )
    return tuple(revised), vertices, faces


_GROUND_WALK_PARTS = (LandingPiece, StairApron, HallConcourse)


def paved_walk_contacts(walks, extent, footprints, names, graded, barriers):
    landings = {
        label
        for label, (work, material) in graded.items()
        if material in PAVED_WALK_MATERIALS and isinstance(work, _GROUND_WALK_PARTS)
    }
    walk = shapely.union_all(
        [*walks, *(footprints[i] for i in sorted(landings))], grid_size=1e-6
    )
    occupied = {
        label: area for label, area in footprints.items()
        if names[label] not in PAVED_WALK_MATERIALS and label not in landings
    }
    edges = walk_terrain_edges(walk, extent, (*occupied.values(), *barriers))
    obstacles = [area for label, area in occupied.items() if names[label] != "road"]
    return walk, edges, obstacles


def _boarding_partitions(parts, graded):
    """Fit each boarding walk across both intact and clipped ground triangles."""
    pending = {}
    for name, vertices, faces in parts:
        work = graded[name][0] if name in graded else None
        if isinstance(work, SurfacePlatform) and work.stops and work.landings:
            pending.setdefault(name, []).append(vertices[faces])
        else:
            yield name, vertices, faces
    for name, batches in pending.items():
        points = np.concatenate(batches).reshape(-1, 3)
        yield name, points, np.arange(len(points)).reshape(-1, 3)


def _grade_terrain(shore, source, terrain, stamps):
    """Evaluate shared cut corners once without welding the original panels."""
    if stamps is None and not shore.contacts:
        return terrain
    inverse = None
    if len(terrain) >= 1024:
        first, inverse = ordered_rows(terrain)
        terrain = terrain[first]
    if stamps is not None:
        terrain[:, 2] = stamps.heights(terrain)
    terrain = shore.deform(source, terrain)
    return terrain if inverse is None else terrain[inverse]


def fit_ground_contacts(
    meshes,
    source,
    extent,
    bodies,
    vertices,
    quads,
    approaches=(),
    crossings=(),
    *,
    architecture,
    passage_plan=None,
    terrain_lattice=None,
    surface_stations=None,
    **options,
):
    """Commit terrain, openings and station access from the same verified fit."""
    plan = passage_plan if passage_plan is not None else PassagePlan()
    fit = partial(
        _fit_ground_contacts,
        source=source,
        extent=extent,
        bodies=bodies,
        quads=quads,
        approaches=approaches,
        crossings=crossings,
        architecture=architecture,
        **options,
    )
    if not plan.has_paired_walks:
        return fit(
            meshes,
            vertices=vertices,
            terrain_lattice=terrain_lattice,
            surface_stations=surface_stations,
            passage_plan=plan,
        )

    # Deck landings can edit heights and rail clearance can raise sheds.
    # Each trial starts with the original terrain, sheds and mesh indices.
    while True:
        staged = MeshBuffers(
            (name, (points.copy(), faces.copy()))
            for name, (points, faces) in meshes.items()
        )
        staged.surface_blends = meshes.surface_blends.copy()
        terrain = vertices.copy()
        sheds = {} if surface_stations is None else surface_stations.copy()
        result = fit(
            staged,
            vertices=terrain,
            terrain_lattice=terrain if terrain_lattice is vertices else terrain_lattice,
            surface_stations=sheds,
            passage_plan=plan,
        )
        if isinstance(result, HallRejection):
            plan = plan.reject_hall(result)
            continue
        if not np.array_equal(vertices, terrain, equal_nan=True):
            vertices[:] = terrain
        if terrain_lattice is vertices:
            result.support.terrain_lattice = vertices
        if surface_stations is not None:
            surface_stations.update(sheds)
        meshes.clear()
        meshes.update(staged)
        meshes.surface_blends = staged.surface_blends
        return result


def _fit_ground_contacts(
    meshes,
    source,
    extent,
    bodies,
    vertices,
    quads,
    approaches=(),
    crossings=(),
    *,
    architecture,
    planned_ground_roads=(),
    retained_road_benches=(),
    terrain_lattice=None,
    planned_road_tunnels=(),
    water=(),
    water_plan=(),
    pending_approaches=(),
    deck_limits=None,
    foundations=(),
    passage_plan,
    flights=None,
    track_wall_ground=False,
    structures=(),
    surface_stations=None,
    surface_rail_routes=None,
    platform_canopies=(),
    rail_enclosures=None,
    viaducts=(),
    blend_mineral_trails=False,
    blend_open_trails=False,
    blend_dune_trails=False,
    native_dirt=False,
    native_trails=False,
    dryland_tracks=False,
    mineral_roadside=False,
    trail_track_observations=(),
    sand_area=None,
    salt_area=None,
    substrate_breaks=(),
    woodland_prior=None,
    woodland_openings=None,
):
    architecture = replace(architecture)
    building_forms = passage_plan.forms
    bridge_walks = passage_plan.bridges
    covered_walks = passage_plan.walks
    support = SupportProducts(terrain_lattice=terrain_lattice)
    surface_stations = surface_stations or {}
    transport = [(g, p) for layer, g, p in source.features if layer == "transportation"]
    transport.extend(planned_ground_roads)
    ground_transport = (*transport, *getattr(source, "ground_tile_joins", ()))
    paved = [
        *(
            (part, tags)
            for geometry, tags in ground_transport
            for part in (
                platform_ground_parts(geometry)
                if tags.get("subclass") == "platform"
                and at_grade_width(tags) is not None
                else (geometry,)
            )
        ),
        *((p.corridor, p.properties) for p in covered_walks if not p.ground_branches),
        *(
            (walk.course, walk.properties)
            for deck in architecture.bridge_networks
            for walk in deck.relocated_walks
        ),
    ]
    ground_replacements = (
        *architecture.access_omissions,
        *(
            route
            for path in architecture.fitted_paths
            for route in path.replaced_routes
        ),
        *(
            part
            for deck in (*architecture.bridge_networks, *architecture.road_bridges)
            for part in deck.ground_replacements
        ),
    )
    rail_courses = getattr(source, "surface_rail_courses", ())
    omitted_steps = set()
    if rail_courses:
        paved, omitted_steps = fit_railside_paths(paved, rail_courses)
    if surface_stations:
        paved = fit_platform_access(paved, surface_stations.values())
    bridge_widths = {
        axis: width
        for deck in architecture.bridge_networks
        for axis, width in deck.road_widths
    }
    road_widths = bridge_widths
    pending_seats = any(deck.ground_seats for deck in architecture.bridge_networks)
    enclosed_halls = [
        form.polygon
        for form in building_forms
        if form.windows.clerestory
        and form.foundation is not None
        and not form.minimum_height
        and not form.passages
        and form.station is None
    ]
    ground_routes = partial(
        at_grade_routes,
        walk_exclusion=shapely.union_all(enclosed_halls) if enclosed_halls else None,
        sand_area=sand_area,
        carried_routes=ground_replacements,
        road_widths=bridge_widths,
        walk_cuts=None
        if pending_seats
        else pedestrian_bridge_clearance(
            paved, architecture.bridge_networks, vertices, quads, extent
        ),
    )
    height = lambda points: terrain_height(vertices, points)
    elevated_stairs = tuple(
        stair
        for bridge in architecture.pedestrian_overpasses
        for stair in bridge.stairs
    )
    carried_stairs = {
        path for bridge in architecture.pedestrian_overpasses for path in bridge.flights
    }
    carried_stairs.update(omitted_steps)
    roads = ground_routes(paved, extent, replaced_paths=carried_stairs)
    architecture.viaduct_stairs = plan_viaduct_stairs(
        source.features,
        [deck for deck in viaducts if isinstance(deck, Viaduct)],
        extent,
        shapely.union_all([*structures, *(a.footprint for a in approaches)]),
        bodies,
        carriageway_footprint(roads),
        height,
    )
    carried_stairs.update(access.source for access in architecture.viaduct_stairs)
    if architecture.viaduct_stairs:
        roads = ground_routes(paved, extent, replaced_paths=carried_stairs)
    elevated_stairs += tuple(access.flight for access in architecture.viaduct_stairs)
    station_rails = station_rail_space(platform_canopies, surface_stations.values())
    ground_stairs, displaced_steps = local_stairways(
        source.features,
        extent,
        bodies,
        height,
        carried=carried_stairs,
        rail_space=station_rails,
        flights=flights,
    )
    paired_halls = share_hall_landings(
        ground_stairs, covered_walks, source.features, bodies
    )
    stair_obstacles = bodies.union(carriageway_footprint(roads))
    hall_grades = plan_hall_grades(
        ground_stairs,
        paired_halls,
        covered_walks,
        source.features,
        height,
        extent,
        stair_obstacles,
    )
    stairs = [*elevated_stairs, *ground_stairs]
    branches, aprons, replaced_paths = local_stair_branches(
        source.features,
        stairs,
        extent,
        stair_obstacles,
        height,
    )
    stairs.extend(branches)
    replaced_paths.update(carried_stairs, displaced_steps)
    river_plans = (
        tuple(
            river_walks(
                transport,
                bridge_walks,
                extent,
                bodies,
                shapely.union_all(
                    [
                        *(form.polygon for form in building_forms),
                        *(walk.floor.footprint for walk in bridge_walks),
                        *(deck.footprint for deck in crossings),
                    ]
                ),
            )
        )
        if bridge_walks
        else ()
    )
    turns, rides = (), ()
    if river_plans:
        fixed_bank = shapely.union_all(
            [bodies, station_rails, *structures, carriageway_footprint(roads)]
        )
        turns = tuple(
            bank_turns(river_plans, ground_stairs, transport, extent, fixed_bank)
        )
        rides = tuple(bank_cycleways(river_plans, turns, transport, extent, fixed_bank))
    water_site = fit_water_crossing_site(
        source,
        extent,
        vertices,
        quads,
        height,
        water=water,
        water_plan=water_plan,
        bodies=bodies,
        roads=roads,
        crossings=crossings,
        viaducts=viaducts,
        approaches=approaches,
        stairs=stairs,
        transport=transport,
        structures=structures,
        building_volumes=passage_plan.volumes,
        walk_edges=tuple(
            zone for plan in (*river_plans, *turns, *rides) for zone in plan.landings()
        )
        + tuple(
            shapely.LineString(section)
            for walk in bridge_walks
            for section in walk.floor.route.sections[[0, -1]]
        ),
        bridgeheads=architecture.water_bridgeheads,
        bridge_networks=architecture.bridge_networks,
    )
    original = water_site.original
    crossings = list(water_site.crossings)
    joined_spans = water_site.joined_spans
    joined_road_spans = {id(span) for span in joined_spans}
    passages = list(water_site.passages)
    fitted_passages = [path.ground for path in architecture.fitted_paths]
    approaches = list(water_site.approaches)
    junctions = list(water_site.junctions)
    fitted_turns = []
    for turn in turns:
        replacement = turn.fit(junctions)
        if replacement is None:
            continue
        fitted_turns.append((turn, replacement))
        replaced_paths.add(shapely.normalize(turn.source))
        stairs = [replacement if s is turn.original else s for s in stairs]
        ground_stairs = [
            replacement if s is turn.original else s for s in ground_stairs
        ]
    architecture.stair_bank_turns = tuple(fitted_turns)
    architecture.bank_cycleways = tuple(
        ride for ride in rides if any(turn is ride.turn for turn, _ in fitted_turns)
    )
    if architecture.bank_cycleways:
        bank_surface = GroundSections(vertices, quads, height, junctions)
        ride_obstacles = shapely.union_all(
            [
                fixed_bank,
                *(item.footprint for item in (*stairs, *passages, *fitted_passages)),
            ]
        )
        fitted_rides = []
        for ride in architecture.bank_cycleways:
            ramp = lower_bank_ride(
                ride,
                crossings,
                bank_surface,
                junctions,
                source,
                water,
                bodies,
                extent,
                ride_obstacles,
            )
            fitted_rides.append(
                share_bank_passage(ramp, transport, extent, ride_obstacles)
            )
        architecture.bank_cycleways = tuple(fitted_rides)
        ground_replacements += tuple(
            claim for ride in fitted_rides for claim in ride.claims()
        )
        ground_routes = partial(ground_routes, carried_routes=ground_replacements)
    architecture.water_bridge_feeders = water_site.feeders
    architecture.fords = water_site.fords
    support.bank_boundary = water_site.bank_boundary
    openings, junction_area = water_site.openings, water_site.junction_area
    if replaced_paths:
        roads = ground_routes(paved, extent, replaced_paths=replaced_paths)
    formation = getattr(source, "street_tram_formation", None)
    street_axes = (
        formation.axes if formation else getattr(source, "street_tram_lines", ())
    )
    bridge_tracks = list(
        water_tram_links(
            crossing_features(source.features, crossings),
            [c for c in crossings if any(c.span is span for span in joined_spans)],
            street_axes=street_axes,
        )
    )
    routes = [(c, line) for c, line, _ in bridge_tracks]
    track_paving = shapely.union_all(
        [line.buffer(1.05, cap_style="flat") for _, line in routes]
    )
    if routes:
        track_paving = track_paving.intersection(
            shapely.union_all([junction_area, *(c.footprint for c, _ in routes)])
        )
    protected = (
        shapely.union_all(
            [
                bodies,
                carriageway_footprint(roads),
                track_paving,
                openings,
                *(c.footprint for c in crossings),
                *(item.footprint for item in [*aprons, *approaches]),
            ]
        )
        if stairs and joined_spans
        else shapely.Polygon()
    )
    links = deck_walk_links(
        transport,
        stairs,
        [c for c in crossings if any(c.span is span for span in joined_spans)],
        protected,
        vertices,
        quads,
        height,
        junctions,
    )
    if links:
        replaced_paths.update(link.source for link in links)
        roads = ground_routes(paved, extent, replaced_paths=replaced_paths)
    landings, joined_edges = local_landings(
        source.features,
        stairs,
        extent,
        bodies,
        height,
        reserved=shapely.union_all([track_paving, *(link.footprint for link in links)]),
        shared_walk=shapely.union_all(
            [
                f.walk_landing.walkway
                for f in architecture.water_bridge_feeders
                if f.walk_landing is not None
            ]
        ),
    )
    if paired_halls:
        hall_obstacles = (
            bodies,
            station_rails,
            track_paving,
            carriageway_footprint(roads),
            *(p.footprint for p in (*landings, *links, *aprons, *approaches)),
        )
        passage_plan = passage_plan.fit_halls(
            paired_halls, transport, stairs, hall_obstacles, extent
        )
        for floor in passage_plan.halls:
            landings.append(floor)
            joined_edges = joined_edges.union(floor.edge)
        passage_plan, hall_grades = open_hall_exits(
            passage_plan,
            hall_grades,
            transport,
            height,
            extent,
            [
                *hall_obstacles,
                *(s.footprint for s in stairs),
                *(h.footprint for h in passage_plan.halls),
            ],
        )
    if fitted_turns:
        joined_edges = shapely.union_all(
            [
                joined_edges,
                *(
                    shapely.LineString(p.edge)
                    for _, flight in fitted_turns
                    for p in flight.ports
                ),
            ]
        )
    returns = ()
    if ground_stairs:
        apron_blockers = [
            bodies,
            openings,
            track_paving,
            station_rails,
            carriageway_footprint(roads),
            *(item.footprint for item in [*stairs, *landings, *aprons, *links, *approaches]),
        ]
        extensions = tuple(
            stair_continuations(
                source.features,
                ground_stairs,
                extent,
                [*apron_blockers, *structures],
                joined_edges,
                replaced_paths,
                height,
            )
        )
        extensions, returns = connect_street_returns(
            extensions, roads["road"], paved, extent, [*apron_blockers, *structures], height
        )
        architecture.stair_extensions = tuple(axis for _, _, axis in extensions)
        architecture.stair_street_returns = tuple(axis for _, _, axis in returns)
        for flight, exits, _ in (*returns, *extensions):
            stairs.append(flight)
            aprons.extend(exits)
            apron_blockers.extend((flight.footprint, *(a.footprint for a in exits)))
            edge = shapely.LineString(flight.ports[0].edge)
            joined_edges = joined_edges.union(edge, grid_size=1e-6)
        aprons.extend(
            receiving_aprons(
                source.features,
                ground_stairs,
                extent,
                apron_blockers,
                joined_edges,
                replaced_paths,
                height=height,
            )
        )
        ground_stairs.extend(flight for flight, _, _ in (*returns, *extensions))
    stepped_walks = tuple(
        walk for deck in architecture.bridge_networks for walk in deck.stepped_walks
    )
    lower_walk_networks = tuple(
        deck.lower_walk_network
        for deck in architecture.bridge_networks
        if deck.lower_walk_network is not None
    )
    stairs.extend(stair for walk in stepped_walks for stair in walk.stairs)
    if stepped_walks:
        joined_edges = shapely.union_all(
            [
                joined_edges,
                *(
                    shapely.LineString(port.edge)
                    for walk in stepped_walks
                    for stair in walk.stairs
                    for port in stair.ports
                ),
            ]
        )

    @cache
    def bridge_ground():
        patches = junctions
        if architecture.landing_ground is not None:
            patches = (*patches, architecture.landing_ground.patch)
        return GroundSections(vertices, quads, height, patches)

    if bridge_walks and junctions:
        passage_plan = passage_plan.seat_bridges(
            cache(lambda: GroundSections(vertices, quads, height, ())),
            junctions,
            adjustable_roofs={
                polygon for plan in river_plans for polygon, _ in plan.covered.openings
            },
        )
    building_forms = passage_plan.forms
    bridge_walks = passage_plan.bridges
    building_volumes = passage_plan.volumes

    cycleways = list(
        cycleway_approaches(
            source.features,
            crossings,
            bridge_ground,
            extent,
            (
                bodies,
                openings,
                *(roads[name] for name in CARRIAGEWAY_MATERIALS),
                *structures,
                *(item.footprint for item in (*approaches, *links, *landings, *aprons)),
            ),
            stairs,
            water=bodies,
        )
    )
    if cycleways:
        ground_routes = partial(
            ground_routes,
            carried_routes=(
                *ground_replacements,
                *(landing.replacement for landing in cycleways),
            ),
        )
        roads = ground_routes(paved, extent, replaced_paths=replaced_paths)
    stair_recesses = {}
    for landing in cycleways:
        if landing.recess is not None:
            stair_recesses.setdefault(id(landing.span), []).append(landing.recess)
        for index, stair, link in landing.stairs:
            stairs[index] = stair
            links.append(link)
        for footway in landing.footways:
            links.extend(footway.links)
            if footway.stair is not None:
                stairs.append(footway.stair)
    if stair_recesses:
        crossings = [
            replace(c, stair_recess=shapely.union_all(stair_recesses[id(c.span)]))
            if id(c.span) in stair_recesses
            else c
            for c in crossings
        ]
    lower_cycleways = [path for landing in cycleways for path in landing.lower_paths]
    carried, crossings = junction_pavement(
        transport, crossings, junctions, joined_spans, roads
    )
    mapped_platforms = shapely.union_all(
        [
            polygon
            for geometry, tags in ground_transport
            if tags.get("class") == "path"
            and tags.get("subclass") == "platform"
            and at_grade_width(tags) is not None
            for polygon in platform_outlines(geometry)
        ]
        + [canopy.platform for canopy in platform_canopies if canopy.platform_layer > 0]
    )
    if routes:
        tram_reservations = (bodies, openings, mapped_platforms, *structures)
        pave_tram_approaches(
            roads, track_paving, junction_area, routes, tram_reservations
        )
    bank_grades = []
    if passages:
        bank_grades = bank_slopes(
            passages,
            bodies,
            bank_protection(
                source,
                extent,
                bodies,
                openings,
                roads,
                crossings,
                [*stairs, *landings, *aprons, *approaches, *links],
            ),
            extent,
        )
    names = dict(enumerate(("ground", "water", *ROUTE_MATERIALS)))
    first_stair = len(names)
    access_aprons = tuple(
        piece for access in architecture.viaduct_stairs for piece in access.apron
    )
    ramp_landings = stepped_bridge_landings(
        crossings,
        roads,
        extent,
        height,
        itertools.chain(
            (bodies, track_paving, openings),
            (roads[name] for name in CARRIAGEWAY_MATERIALS),
            structures,
            (
                work.footprint
                for work in (
                    *stairs,
                    *links,
                    *landings,
                    *aprons,
                    *approaches,
                    *access_aprons,
                    *junctions,
                )
            ),
        ),
    )
    earthworks = (
        [(passage, passage.route.material) for passage in passages]
        + [(passage, passage.route.material) for passage in fitted_passages]
        + [(walk.floor, walk.floor.route.material) for walk in stepped_walks]
        + [(path, "sidewalk") for path in lower_walk_networks]
        + [(walk.floor, walk.floor.route.material) for walk in bridge_walks]
        + [(landing.path, landing.path.route.material) for landing in cycleways]
        + [(path, path.route.material) for path in lower_cycleways]
        + [(link, link.material) for link in links]
        + [
            (landing, landing.material)
            for landing in [*landings, *aprons, *access_aprons, *ramp_landings]
        ]
        + [(a, "road") for a in approaches if a.footprint.intersects(extent)]
        + [(slope, "ground") for slope in bank_grades]
        + [
            (cut, "ground")
            for cut in bank_cuts(
                vertices,
                quads,
                crossings,
                extent,
                joined_ground=junction_area.buffer(2e-6) if junctions else None,
                approaches=approaches,
                deck_limits=deck_limits,
            )
        ]
    )
    other_deck_reservations = shapely.union_all(
        [
            *(deck.footprint for deck in crossings),
            *(
                pier
                for deck in architecture.pedestrian_overpasses
                for _, pier in deck.supports
            ),
        ]
    )
    reserved_decks = shapely.union_all(
        [
            other_deck_reservations,
            *(
                deck.lower_reservation
                if isinstance(deck, (Viaduct, RoadBridge, RoadBridgeNetwork))
                else deck.footprint
                for deck in viaducts
            ),
        ]
    )
    deck_ground_reservations = [other_deck_reservations]

    def reserve_deck_space(area):
        nonlocal reserved_decks
        deck_ground_reservations.append(area)
        reserved_decks = reserved_decks.union(area)

    planned_road_tunnels = tuple(
        replace(
            tunnel,
            footprint=tunnel.footprint.intersection(extent),
            openings=tunnel.openings.intersection(extent),
        )
        for tunnel in planned_road_tunnels
        if tunnel.footprint.intersects(extent)
    )
    tunnels = plan_road_tunnels(
        source.features,
        extent,
        structures,
        bodies,
        [
            reserved_decks,
            junction_area,
            track_paving,
            *(tunnel.footprint for tunnel in planned_road_tunnels),
            *(item.footprint for item, _ in earthworks),
            *(stair.footprint for stair in stairs),
        ],
        vertices,
        quads,
        height,
        portal_approaches=getattr(source, "road_tunnel_approaches", None),
    )
    if tunnels:
        tunnel_widths = {
            line: width for tunnel in tunnels for line, width in tunnel.road_widths
        }
        if tunnel_widths:
            road_widths = tunnel_widths | bridge_widths
            roads = ground_routes(
                paved, extent, replaced_paths=replaced_paths, road_widths=road_widths
            )
            if routes:
                pave_tram_approaches(
                    roads, track_paving, junction_area, routes, tram_reservations
                )
        for tunnel in tunnels:
            if tunnel.lift is not None:
                vertices[tunnel.lift.vertices, 2] += tunnel.lift.displacement
    claimed_roads = shapely.Polygon()
    graph = getattr(source, "transport_graph", None)
    if graph is not None:
        occupied = shapely.union_all(
            [
                bodies,
                reserved_decks,
                junction_area,
                track_paving,
                openings,
                *(item.footprint for item, _ in earthworks),
                *(stair.footprint for stair in stairs),
                *(tunnel.footprint for tunnel in (*tunnels, *planned_road_tunnels)),
            ]
        )
        architecture.pedestrian_tunnels = plan_pedestrian_tunnels(
            graph,
            source.metric,
            source.features,
            extent,
            structures,
            occupied,
            vertices,
            quads,
            height,
            vaults=getattr(source, "masonry_vaults", None),
        )
    for passage in architecture.pedestrian_tunnels:
        if (bridge := passage.bridge) is not None:
            roads[bridge.material] = roads[bridge.material].union(
                bridge.footprint, grid_size=1e-6
            )
    upper_landings = [
        landing
        for passage in architecture.pedestrian_tunnels
        if passage.vault is not None
        for landing in passage.vault.landings
    ]
    if upper_landings:
        junctions.extend(upper_landings)
        junction_area = shapely.union_all(
            [junction_area, *(landing.footprint for landing in upper_landings)]
        )
        bridge_ground.cache_clear()
    cuts = shapely.union_all(
        [
            *(
                tunnel.openings
                for tunnel in (
                    *tunnels,
                    *planned_road_tunnels,
                    *architecture.pedestrian_tunnels,
                )
            ),
            *(route.cuts for route in architecture.funiculars),
        ]
    )
    if not cuts.is_empty:
        openings = openings.union(cuts)
        reserve_deck_space(cuts)
    rail_features = source.features
    if architecture.funiculars:
        rail_features = tuple(
            (name, geometry, tags)
            for name, geometry, tags in source.features
            if not (
                name == "transportation"
                and tags.get("class") == "rail"
                and tags.get("subclass") == "funicular"
                and funicular_owned_way(geometry, architecture.funiculars)
            )
        )
    deck_reservations = shapely.union_all(
        [cuts, *(deck.footprint for deck in viaducts)]
    )
    deck_features = (
        tuple(canonical_rail_deck_features(rail_features, graph, source.metric))
        if graph is not None
        else rail_features
    )
    deck_profiles = rail_deck_profiles(source)

    def fit_decks(volumes):
        return plan_elevated_rail(
            deck_features,
            extent,
            bodies,
            volumes,
            deck_reservations,
            vertices,
            quads,
            height,
            ground_routes=roads,
            water_crossings=crossings,
            water_height=partial(maximum_water_height, source, water)
            if water
            else None,
            profile_for=deck_profiles,
        )

    rail_decks = fit_decks(building_volumes)
    revised_volumes = fit_deck_clearance(
        surface_stations, rail_decks, building_volumes, rail_courses
    )
    if revised_volumes is not building_volumes:
        building_volumes = revised_volumes
        rail_decks = fit_decks(building_volumes)
    rail_decks.extend(
        plan_contextual_water_decks(
            source,
            extent,
            water_plan,
            rail_decks,
            building_volumes,
            deck_reservations,
            crossings,
        )
    )
    rail_approaches = {}
    paved_rail_approaches = {}
    occupied_ground = shapely.union_all(
        [bodies, *structures, *(stair.footprint for stair in stairs)]
    )
    occupied = occupied_ground.union(
        shapely.union_all([reserved_decks, *(item.footprint for item, _ in earthworks)])
    )
    overhead = tuple(
        deck
        for deck in viaducts
        if isinstance(deck, Viaduct)
        and deck.deck_grade is None
        and not deck.shore_approaches
    )
    overhead_ids = {id(deck) for deck in overhead}
    rail_ground = (
        shapely.union_all(
            [
                occupied_ground,
                other_deck_reservations,
                *(item.footprint for item, _ in earthworks),
                *(column for deck in overhead for _, column in viaduct_columns(deck)),
                *(
                    deck.lower_reservation
                    if isinstance(deck, (Viaduct, RoadBridge))
                    else deck.footprint
                    for deck in viaducts
                    if id(deck) not in overhead_ids
                ),
            ]
        )
        if overhead
        else occupied
    )
    contextual, offscreen_decks = plan_contextual_plaza_approaches(
        source,
        extent,
        paved,
        rail_decks,
        building_volumes,
        deck_reservations,
        occupied,
        overhead=overhead,
        ground_blocked=rail_ground,
    )
    if rail_decks or viaducts or contextual:
        rail_approaches = plan_rail_approaches(
            rail_decks,
            source.features,
            extent,
            occupied,
            vertices,
            quads,
            height,
            BALLAST_WIDTH,
            BALLAST_DEPTH,
            paved=paved,
            road_space=shapely.union_all(tuple(roads.values())),
            outside_height=source.height,
        )
        paved_rail_approaches = plan_paved_rail_approaches(
            source,
            rail_decks,
            rail_approaches,
            paved,
            vertices,
            occupied,
            overhead=overhead,
            ground_blocked=rail_ground,
        )
        paved_rail_approaches.update(contextual)
        rail_approaches.update(
            (key, joined.formation) for key, joined in paved_rail_approaches.items()
        )
        architecture.viaduct_rail_approaches = plan_crossing_approaches(
            source,
            viaducts,
            extent,
            vertices,
            paved,
            shapely.union_all(
                [
                    occupied_ground,
                    other_deck_reservations,
                    cuts,
                    *(item.footprint for item, _ in earthworks),
                    *(deck.footprint for deck in rail_decks),
                    *(item.footprint for item in rail_approaches.values()),
                ]
            ),
        )
        claimed_roads = shapely.union_all(
            [
                approach.replaced_road
                for approach in (
                    *rail_approaches.values(),
                    *(span.formation for span in architecture.viaduct_rail_approaches),
                )
                if approach.replaced_road is not None
            ]
        )
        if not claimed_roads.is_empty:
            roads = {
                material: area.difference(claimed_roads)
                for material, area in roads.items()
            }
        earthworks.extend(
            (
                paved_rail_approaches[key].earthwork
                if key in paved_rail_approaches
                else approach,
                "rail ballast",
            )
            for key, approach in rail_approaches.items()
        )
        earthworks.extend(
            (span.landing, "rail ballast")
            for span in architecture.viaduct_rail_approaches
        )
    rail_plazas = {
        id(span.plaza.pavement): span.plaza
        for span in architecture.viaduct_rail_approaches
        if span.plaza is not None
    }
    earthworks.extend((plaza.pavement, "paving") for plaza in rail_plazas.values())
    rail_bed_obstacles = [
        bodies,
        *(
            surface_stations[structure].solid_below(structure)
            if structure in surface_stations
            else structure
            for structure in structures
        ),
        *(item.footprint for item, _ in earthworks),
        *(stair.footprint for stair in stairs),
        *(pier for deck in rail_decks for pier in deck.supports),
        *(
            pier
            for span in architecture.viaduct_rail_approaches
            for bent in span.supports
            for pier in bent.columns
        ),
    ]
    rail_obstacles = [junction_area, *rail_bed_obstacles]
    rail_reservations = [reserved_decks, *rail_obstacles]
    if architecture.funiculars:
        rail_courses = tuple(
            (chain, line)
            for chain, line in rail_courses
            if chain[0].domain[0] != "funicular"
            or not funicular_owned_way(line, architecture.funiculars)
        )
    rail_design_for = getattr(source, "rail_design_for", default_rail_design)
    platforms = mapped_platforms
    rail_walks = None
    rail_roads = tuple(roads.values())
    if not platforms.is_empty or not station_rails.is_empty:
        walks = shapely.union_all(
            [area for name, area in roads.items() if name not in CARRIAGEWAY_MATERIALS]
        )
        # Touching platform boundaries may survive as lines in the intersection.
        platform_areas = shapely.union_all(
            list(polygons(platforms.intersection(walks)))
        )
        platforms = shapely.union_all(
            list(polygons(platform_areas.difference(station_rails, grid_size=1e-6)))
        )
        rail_walks = walks.difference(platforms.union(station_rails), grid_size=1e-6)
        rail_roads = tuple(roads[name] for name in CARRIAGEWAY_MATERIALS)
        platforms, rail_walks = station_walk_reservations(
            platforms, rail_walks, tuple(axis for _, axis in rail_courses)
        )
    rail_road_reservations = (
        rail_roads if rail_walks is None else (*rail_roads, rail_walks)
    )
    level_crossings = (
        plan_level_crossings(
            graph,
            source.metric,
            rail_courses,
            extent,
            roads,
            [
                *rail_reservations,
                track_paving,
                *(
                    passage.bore.footprint
                    for passage in architecture.pedestrian_tunnels
                ),
            ],
            vertices,
            quads,
            tunnels=tunnels,
            gaps=architecture.level_crossing_gaps,
            station_surfaces=(platforms, rail_walks)
            if rail_walks is not None
            else None,
            design_for=rail_design_for,
        )
        if graph is not None and rail_courses
        else ()
    )
    crossing_cuts = shapely.union_all(
        [crossing.footprint for crossing in level_crossings]
    )
    covered_tunnels = (*tunnels, *(p.bore for p in architecture.pedestrian_tunnels))
    raised_covers = raised_track_covers(building_forms, rail_courses, rail_features)
    bank_covers = bank_rail_covers(crossings, rail_courses, bodies, extent)
    rail_overpasses = (
        *bank_covers.values(),
        *raised_covers.values(),
        *(deck for deck in viaducts if isinstance(deck, (Viaduct, RoadBridgeNetwork))),
        *architecture.pedestrian_overpasses,
        *surface_stations.values(),
    )
    landing_decks = [
        deck
        for deck in viaducts
        if isinstance(deck, Viaduct)
        and deck.tracks
        and (deck.steel_truss or deck.stack_spacing is None)
    ]
    if landing_decks:
        architecture.viaduct_rail_landings = plan_viaduct_rail_landings(
            source,
            landing_decks,
            extent,
            shapely.union_all(
                [*rail_obstacles, cuts, *rail_road_reservations, crossing_cuts]
            ),
        )
    ground_rail_blockers = (
        *rail_bed_obstacles,
        cuts,
        *(deck.footprint for deck in crossings if id(deck) not in bank_covers),
        *(
            deck.lower_reservation if isinstance(deck, RoadBridge) else deck.footprint
            for deck in viaducts
            if not isinstance(deck, (Viaduct, RoadBridgeNetwork))
        ),
        *rail_road_reservations,
        crossing_cuts,
    )
    turnouts = []
    has_forks = bool(
        (landing_decks or rail_decks) and getattr(graph, "rail_bridge_forks", ())
    )
    if architecture.viaduct_rail_landings or has_forks:
        rail_blockers = surface_rail_blockers(
            (junction_area, *ground_rail_blockers, platforms), rail_overpasses
        )
    if architecture.viaduct_rail_landings:
        architecture.viaduct_rail_landings, turnouts = connect_viaduct_turnouts(
            source,
            architecture.viaduct_rail_landings,
            rail_courses,
            graph,
            extent,
            rail_blockers,
            height,
            covered_tunnels,
            rail_overpasses,
        )
    if has_forks and landing_decks:
        architecture.viaduct_rail_landings = connect_viaduct_forks(
            source,
            landing_decks,
            architecture.viaduct_rail_landings,
            turnouts,
            rail_courses,
            graph,
            extent,
            rail_blockers,
            height,
            covered_tunnels,
            rail_overpasses,
        )
    rail_fork_height = height
    if has_forks and rail_decks:
        banks = any(
            deck.turnouts and junction_area.intersects(deck.footprint)
            for deck in rail_decks
        )
        fork_blockers = rail_blockers
        if banks:
            rail_fork_height = bridge_ground().heights
            fork_blockers = surface_rail_blockers(
                (
                    *ground_rail_blockers,
                    platforms,
                    *(head.lower_pavement for head in architecture.water_bridgeheads),
                    *(
                        walk.ground_apron
                        for head in architecture.water_bridgeheads
                        for walk in head.walks
                    ),
                ),
                rail_overpasses,
            )
        architecture.elevated_rail_forks = connect_elevated_rail_forks(
            source,
            rail_decks,
            rail_approaches,
            rail_courses,
            graph,
            extent,
            shapely.union_all(
                [
                    fork_blockers,
                    *(entry.land_bed for entry in architecture.viaduct_rail_landings),
                    *(formation.footprint for formation, _ in turnouts),
                ]
            ),
            rail_fork_height,
            covered_tunnels,
            rail_overpasses,
            check_ground=banks,
        )
    landing_formations = {
        id(entry.formation) for entry in architecture.viaduct_rail_landings
    }
    surface_routes = (
        surface_rail_routes
        if surface_rail_routes is not None
        else getattr(source, "surface_rail_lines", None)
    )
    rail_on_bank = bool(junctions) and (
        any(junction_area.intersects(route) for route in surface_routes)
        if surface_routes is not None
        else any(
            name == "transportation"
            and tags.get("class") == "rail"
            and not (tags.get("layer") or tags.get("brunnel"))
            and junction_area.intersects(geometry)
            for name, geometry, tags in rail_features
        )
    )

    survey = getattr(source, "coarse_height", None)
    station_area = (
        station_footprint(transport, mapped_platforms)
        if survey is not None
        else platforms
    )

    def rail_surfaces(forks):
        retained = tuple(bed for fork in forks for bed in fork.retained_ground)
        obstacles = (
            *(area for area in ground_rail_blockers if id(area) not in raised_covers),
            *(
                entry.formation.footprint
                for entry in architecture.viaduct_rail_landings
            ),
        )
        reserved = (
            *(formation.footprint for formation, _ in turnouts),
            *(fork.land_bed for fork in forks),
            *(formation.footprint for formation, _ in retained),
        )

        def fit(surface_height, blocked, reserved_beds):
            prior = station_grade(surface_height, station_area, extent, survey=survey)
            if deck_profiles is not None and any(
                line.intersects(extent.boundary) for _, line in rail_courses
            ):
                prior = deck_profiles.approach_grade(extent, prior)
            return plan_surface_rail(
                rail_features,
                extent,
                prior,
                blocked=blocked,
                reserved_beds=reserved_beds,
                platforms=platforms,
                tunnels=covered_tunnels,
                decks=rail_decks,
                routes=surface_routes,
                courses=rail_courses,
                graph=graph,
                overpasses=rail_overpasses,
                project=source.metric if graph is not None else None,
                bridge_graph=lambda: getattr(source, "rail_context_graph", graph),
                deck_approaches=rail_approaches,
                reserved_deck_tracks=(
                    *rail_approaches,
                    *(
                        (track, 0)
                        for fork in forks
                        for _, track in fork.formation.deck_hardware
                    ),
                ),
                design_for=rail_design_for,
            )

        if not rail_on_bank:
            return [*fit(height, (junction_area, *obstacles), reserved), *retained]
        bank_obstacles = (
            *obstacles,
            *(head.lower_pavement for head in architecture.water_bridgeheads),
            *(
                walk.ground_apron
                for head in architecture.water_bridgeheads
                for walk in head.walks
            ),
        )
        if bank_covers and surface_routes is not None:
            split = split_bank_area(junction_area, bank_covers.values(), surface_routes)
            fitted = fit(height, (split, *bank_obstacles), reserved)
            if not any(split.intersects(route) for route in surface_routes):
                return [*fitted, *retained]
        else:
            fitted = fit(height, (junction_area, *obstacles), reserved)
        bank_height = bridge_ground().heights
        bank = fit(
            bank_height,
            bank_obstacles,
            (*reserved, *(formation.footprint for formation, _ in fitted)),
        )
        bank = [
            bed
            for bed in bank
            if bed[0].footprint.intersection(junction_area).area > 1e-6
        ]
        if fitted and bank:
            bank_clearance = surface_rail_blockers(
                (*bank_obstacles, *reserved, platforms), rail_overpasses
            )
            fitted = join_bank_rail(
                fitted,
                bank,
                surface_rail_axes(
                    rail_features,
                    extent,
                    rail_decks,
                    surface_routes,
                    overpasses=rail_overpasses,
                    platforms=platforms,
                    tunnel_leads=rail_tunnel_leads(rail_courses, graph),
                ),
                bank_clearance,
                extent,
                bank_height,
                covered_tunnels,
                rail_overpasses,
                rail_design_for,
            )
            if rail_courses and graph is not None:
                fitted = join_linked_diamonds(
                    fitted,
                    rail_courses,
                    graph.rail_paths,
                    extent,
                    bank_height,
                    bank_clearance,
                    covered_tunnels,
                    rail_overpasses,
                    rail_design_for,
                )
        else:
            fitted = [*fitted, *bank]
        return [*fitted, *retained]

    forks = architecture.elevated_rail_forks
    retained = tuple(fork for fork in forks if fork.handoff is None)
    baseline = rail_surfaces(retained) if len(retained) != len(forks) else None
    surface_rails = rail_surfaces(forks)
    while len(retained) != len(forks):
        products = (
            *surface_rails,
            *((fork.formation, fork.products) for fork in forks),
        )
        approved = []
        changed = False
        for fork in forks:
            if fork.handoff is None:
                approved.append(fork)
                continue
            gaps = []
            preserves = preserves_ground_rail_routes(
                fork, baseline, products, gaps=gaps
            )
            retuned = retune_fork_to_ground_routes(fork, gaps, previous=baseline)
            if retuned is not None:
                posed = (
                    (retuned.formation, retuned.products),
                    *(
                        (formation, hardware)
                        for formation, hardware in products
                        if formation is not fork.formation
                    ),
                )
                if preserves_ground_rail_routes(retuned, baseline, posed):
                    approved.append(retuned)
                    changed = True
                    continue
            if preserves:
                approved.append(fork)
                continue
            changed = True
            if fork.retained_ground:
                continue
            extended = extend_fork_approach(
                fork, baseline, rail_fork_height, covered_tunnels, rail_overpasses
            )
            if extended is not None:
                occupied = shapely.union_all(
                    [
                        *(
                            other.land_bed
                            for other in (*forks, *approved)
                            if other is not fork
                        ),
                        *(
                            formation.footprint
                            for other in approved
                            for formation, _ in other.retained_ground
                        ),
                    ]
                )
                region = shapely.union_all(
                    [
                        extended.land_bed,
                        *(
                            formation.footprint
                            for formation, _ in extended.retained_ground
                        ),
                    ]
                )
                if region.intersection(occupied).area <= 1e-6:
                    approved.append(extended)
        if not changed:
            break
        forks = tuple(approved)
        surface_rails = (
            baseline if len(retained) == len(forks) else rail_surfaces(forks)
        )
    architecture.elevated_rail_forks = forks
    if architecture.viaduct_rail_landings or architecture.elevated_rail_forks:
        surface_rails = [
            *surface_rails,
            *turnouts,
            *(
                (entry.formation, entry.products)
                for entry in (
                    *architecture.viaduct_rail_landings,
                    *architecture.elevated_rail_forks,
                )
            ),
        ]
    tunnel_context = (
        (
            getattr(source, "rail_tunnel_graph", None)
            or getattr(source, "rail_context_graph", None)
        )
        if graph is not None
        and any(
            path.attributes.domain[0] == "rail"
            and path.attributes.domain[2] == "tunnel"
            or is_rail_cut(path.attributes.domain)
            for path in graph.paths
        )
        else None
    )
    rail_cover = (*rail_reservations, *rail_road_reservations, crossing_cuts)
    rail_occupied = (
        bodies,
        crossing_cuts,
        *(tunnel.footprint for tunnel in tunnels),
        *(tunnel.bore.footprint for tunnel in architecture.pedestrian_tunnels),
    )
    outside_rail_height = getattr(source, "rail_tunnel_height", None) or getattr(
        source, "covered_height", source.height
    )
    if graph is not None and (
        graph.rail_cut_links
        or (rail_courses and graph.portals)
        or tunnel_context is not None
    ):
        architecture.rail_tunnels, revised_beds = plan_rail_tunnels(
            graph,
            source.metric,
            rail_courses,
            [formation for formation, _ in surface_rails],
            extent,
            (*rail_reservations, *rail_roads, crossing_cuts),
            rail_occupied,
            vertices,
            quads,
            height,
            features=source.features,
            frozen=(*rail_reservations, track_paving, crossing_cuts),
            decks=rail_decks,
            deck_approaches=rail_approaches,
            tunnels=covered_tunnels,
            overpasses=rail_overpasses,
            context_graph=tunnel_context,
            outside_height=outside_rail_height,
            outside_deck=cache(partial(contextual_rail_deck_height, source))
            if hasattr(source, "route_window")
            else None,
            design_for=rail_design_for,
            portal_enclosures=rail_enclosures,
            station_walks=rail_walks,
        )
        for index, bed in revised_beds.items():
            surface_rails[index] = bed
        architecture.rail_tunnels += plan_rail_cut_bores(
            tunnel_context or graph,
            source.metric,
            [formation for formation, _ in surface_rails],
            extent,
            rail_cover,
            rail_occupied,
            vertices,
            outside_rail_height,
            rail_design_for,
            architecture.rail_tunnels,
            rail_enclosures or {},
            decks=rail_decks,
            deck_approaches=rail_approaches,
            road_graph=graph,
            crossing_obstacles=(
                *(footprint for _, footprint in water),
                *structures,
                *(deck.footprint for deck in viaducts),
            ),
        )
    for tunnel in architecture.rail_tunnels:
        if tunnel.bore.lift is not None:
            lift = tunnel.bore.lift
            vertices[lift.vertices, 2] += lift.displacement
    deck_excavations = ()
    if graph is not None and graph.rail_tunnel_joints:
        locked = {
            owner
            for formation, _ in surface_rails
            for owner, _ in formation.deck_hardware
        }
        locked.update(
            id(deck)
            for deck in rail_decks
            if any(
                (line, terminal) in rail_approaches
                for line in deck.tracks
                for terminal in (0, -1)
            )
            or any(
                tunnel.bore.footprint.dwithin(deck.footprint, BALLAST_WIDTH / 8)
                for tunnel in architecture.rail_tunnels
            )
        )
        deck_site = DeckPortalSite(
            terrain_triangles(quads),
            bodies,
            shapely.union_all([bodies, junction_area, *structures, *roads.values()]),
            frozenset(locked),
            rail_enclosures or {},
        )
        deck_tunnels = plan_deck_tunnels(
            graph,
            source.metric,
            tuple(deck for deck in viaducts if isinstance(deck, Viaduct)),
            extent,
            (*rail_cover, *(formation.footprint for formation, _ in surface_rails)),
            (
                *rail_occupied,
                *(tunnel.bore.footprint for tunnel in architecture.rail_tunnels),
            ),
            vertices,
            outside_rail_height,
            elevated_decks=rail_decks,
            site=deck_site,
        )
        architecture.rail_tunnels += deck_tunnels.tunnels
        if deck_tunnels.revisions:
            deck_excavations = tuple(deck_tunnels.revisions.values())
            rail_decks = [
                deck_tunnels.revisions.get(id(deck), (deck, None))[0]
                for deck in rail_decks
            ]
    if architecture.rail_tunnels:
        claimed = set().union(
            *(tunnel.replaced_formations for tunnel in architecture.rail_tunnels)
        )
        retained_ends = {}
        for tunnel in architecture.rail_tunnels:
            for index, section in tunnel.retained_ends:
                retained_ends.setdefault(index, []).append(section)
        for index, sections in retained_ends.items():
            rail_bed, products = surface_rails[index]
            surface_rails[index] = (
                replace(rail_bed, open_ends=(*rail_bed.open_ends, *sections)),
                products,
            )
        surface_rails = [
            track for i, track in enumerate(surface_rails) if i not in claimed
        ]
        rail_cuts = shapely.union_all(
            [
                *(tunnel.bore.openings for tunnel in architecture.rail_tunnels),
                *(
                    tunnel.road_crossing.footprint
                    for tunnel in architecture.rail_tunnels
                    if tunnel.road_crossing is not None
                ),
            ]
        )
        cuts = cuts.union(rail_cuts)
        openings = openings.union(rail_cuts)
        reserve_deck_space(rail_cuts)
        crossings_over_rail = plan_road_bridge_networks(
            source,
            vertices,
            quads,
            (),
            water_plan,
            shapely.union_all(
                [
                    bodies,
                    junction_area,
                    crossing_cuts,
                    *structures,
                    *(deck.footprint for deck in crossings),
                    *(work.footprint for work, _ in earthworks),
                    *(stair.footprint for stair in stairs),
                ]
            ),
            extent=extent,
            rail_clearances=RoadBridgeRailClearances(
                source.features, architecture.rail_tunnels
            ),
            existing_decks=viaducts,
            building_sites=structures,
        )
        if crossings_over_rail:
            options = {"replaced_paths": replaced_paths, "road_widths": road_widths}
            previous = ground_routes(paved, extent, **options)
            ground_replacements += tuple(
                part
                for bridge in crossings_over_rail
                for part in bridge.ground_replacements
            )
            ground_routes = partial(ground_routes, carried_routes=ground_replacements)
            revised = ground_routes(paved, extent, **options)
            for name in ROUTE_MATERIALS:
                removed = previous[name].difference(revised[name])
                added = (
                    revised[name].difference(previous[name]).difference(claimed_roads)
                )
                roads[name] = roads[name].difference(removed).union(added)
            architecture.bridge_networks += crossings_over_rail
            viaducts = (*viaducts, *crossings_over_rail)
            aprons_over_rail = tuple(
                clip_bank_junctions(
                    (apron for deck in crossings_over_rail for apron in deck.aprons),
                    extent,
                )
            )
            junctions.extend(aprons_over_rail)
            junction_area = shapely.union_all(
                [junction_area, *(apron.footprint for apron in aprons_over_rail)]
            )
            reserved_decks = shapely.union_all(
                [reserved_decks, *(bridge.footprint for bridge in crossings_over_rail)]
            )
    road_tunnel_decks = tuple(deck for deck in viaducts if isinstance(deck, Viaduct))
    architecture.deck_road_tunnels = plan_deck_road_tunnels(
        source.features,
        road_tunnel_decks,
        extent,
        structures,
        (
            bodies,
            *(tunnel.footprint for tunnel in tunnels),
            *(item.bore.footprint for item in architecture.pedestrian_tunnels),
        ),
        vertices,
        outside_rail_height,
        roads=(*roads.values(), junction_area),
        rail_tunnels=architecture.rail_tunnels,
    )
    architecture.deck_road_forks = plan_deck_road_forks(
        source.features,
        road_tunnel_decks,
        extent,
        structures,
        (*roads.values(), junction_area),
        bodies,
        vertices,
        quads,
        outside_rail_height,
        architecture.rail_tunnels,
        architecture.deck_road_tunnels,
        obstacles=(
            *(tunnel.footprint for tunnel in tunnels),
            *(item.bore.footprint for item in architecture.pedestrian_tunnels),
        ),
    )
    if architecture.deck_road_tunnels or architecture.deck_road_forks:
        road_cuts = shapely.union_all(
            [
                *(item.bore.openings for item in architecture.deck_road_tunnels),
                *(fork.openings for fork in architecture.deck_road_forks),
            ]
        )
        cuts = cuts.union(road_cuts)
        openings = openings.union(road_cuts)
        reserve_deck_space(road_cuts)
    tram_openings = shapely.Polygon()
    tram_footprint = None
    if graph is not None:
        architecture.tram_tunnels = plan_tram_tunnels(
            graph,
            source.metric,
            source.features,
            extent,
            structures,
            (
                *rail_occupied,
                *(tunnel.bore.footprint for tunnel in architecture.rail_tunnels),
                *(item.bore.footprint for item in architecture.deck_road_tunnels),
                *(fork.footprint for fork in architecture.deck_road_forks),
            ),
            (track_paving, *(formation.footprint for formation, _ in surface_rails)),
            vertices,
            quads,
            height,
        )
        if architecture.tram_tunnels:
            bridge_ground.cache_clear()
            tram_openings = shapely.union_all(
                [item.bore.openings for item in architecture.tram_tunnels]
            )
            tram_footprint = shapely.union_all(
                [item.bore.footprint for item in architecture.tram_tunnels]
            )
            cuts = cuts.union(tram_openings)
            openings = openings.union(tram_openings)
            reserve_deck_space(tram_openings)
    if not cuts.is_empty:
        support.transport_openings = cuts
    architecture.deck_landings = _fit_deck_landings(
        architecture,
        source,
        road_tunnel_decks,
        extent,
        vertices,
        quads,
        bodies,
        (*structures, *(deck.footprint for deck in original)),
        cuts,
        junction_area,
        (
            crossing_cuts,
            *(piece.footprint for piece in stairs),
            *(piece.footprint for piece in aprons),
            *(piece.footprint for piece, _ in earthworks),
            *(piece.footprint for piece in tunnels),
            *(piece.bore.footprint for piece in architecture.pedestrian_tunnels),
            *(formation.footprint for formation, _ in surface_rails),
        ),
    )
    if architecture.landing_ground is not None:
        height = architecture.landing_ground.height
        bridge_ground.cache_clear()
    revised_viaducts, architecture.ramp_rail_conflicts = fit_feeders_over_rails(
        source, viaducts, surface_rails, vertices, quads
    )
    revised_viaducts.update(
        fit_viaduct_road_landings(
            source,
            architecture.viaduct_rail_landings,
            viaducts,
            extent,
            shapely.union_all(
                [
                    bodies,
                    cuts,
                    *structures,
                    *rail_obstacles,
                    *(formation.footprint for formation, _ in turnouts),
                ]
            ),
            vertices,
            quads,
            ground_sections=bridge_ground,
        )
    )
    if revised_viaducts:
        viaducts = tuple(revised_viaducts.get(id(deck), deck) for deck in viaducts)
    ramp_fits = fit_viaduct_ramps(
        source,
        viaducts,
        extent,
        (
            bodies,
            cuts,
            *structures,
            *(track.footprint for track, _ in surface_rails),
            *(road.footprint for road in architecture.road_bridges),
            *(road.footprint for road in architecture.bridge_networks),
        ),
        vertices,
        quads,
        earthworks,
        ground_sections=bridge_ground,
    )
    if ramp_fits:
        revised_viaducts = {
            key: ramp_fits.get(id(deck), deck) for key, deck in revised_viaducts.items()
        } | ramp_fits
        viaducts = tuple(ramp_fits.get(id(deck), deck) for deck in viaducts)
    earthworks.extend((formation, "rail ballast") for formation, _ in surface_rails)
    carriageways = tuple(roads[name] for name in CARRIAGEWAY_MATERIALS)
    station_reservations = (bodies, reserved_decks, crossing_cuts, *carriageways)
    station = StationAccess.plan(
        source.features,
        extent,
        transport,
        mapped_platforms,
        surface_stations,
        tuple(formation for formation, _ in surface_rails),
        structures,
        height,
        occupied=(*rail_obstacles, cuts, crossing_cuts, *carriageways),
        excluded=(bodies, reserved_decks),
        tunnels=architecture.rail_tunnels,
        reservations=station_reservations,
        volumes=building_volumes,
        passages=passage_plan,
        fixed=architecture.pedestrian_overpasses,
    )
    station_decks = station.decks
    for plan in river_plans:
        deck = fit_river_walk(
            plan, junctions, maximum_water_height(source, water, plan.deck)
        )
        if deck is not None:
            station_decks += (deck,)
            apron = shapely.union_all(
                [
                    *(zone.footprint for zone in plan.landings()),
                    *(
                        link.buffer(PASSAGE_WIDTH_M / 2, cap_style="flat")
                        for link in plan.links
                    ),
                ]
            )
            roads["sidewalk"] = roads["sidewalk"].union(apron)
    for ride in architecture.bank_cycleways:
        if ride.passage is not None:
            earthworks.append((ride.passage, ride.material))
        if ride.walk is not None:
            roads["sidewalk"] = roads["sidewalk"].union(
                ride.walk.buffer(ride.width / 2)
            )
        roads[ride.material] = shapely.union_all(
            [
                roads[ride.material],
                *(line.buffer(ride.width / 2) for line in (ride.bypass, ride.through)),
            ]
        )
    for turn, _ in fitted_turns:
        roads["sidewalk"] = shapely.union_all(
            [
                roads["sidewalk"],
                turn.link.buffer(PASSAGE_WIDTH_M / 2, cap_style="flat"),
                *(zone.footprint for zone in turn.landings()),
            ]
        )

    def platform_obstacles():
        yield from station_reservations
        yield from structures
        yield cuts
        yield from (item.footprint for item, _ in earthworks)
        yield from (apron.footprint for apron in station.aprons)
        yield from (deck.footprint for deck in station_decks)
        yield from (stair.footprint for deck in station_decks for stair in deck.stairs)
        yield from (stair.footprint for stair in stairs)

    station, descents, absorbed = station.fit_approaches(
        transport, level_crossings, height, surface_stations, extent,
        ground_stairs, aprons, platform_obstacles(),
    )
    aprons.extend(station.aprons)
    earthworks.extend((apron, apron.material) for apron in station.aprons)
    if descents:
        stairs = [descents.get(id(item), item) for item in stairs]
        ground_stairs = [descents.get(id(item), item) for item in ground_stairs]
        joined_edges = shapely.union_all(
            [joined_edges, *(item.edge for item in aprons if id(item) in absorbed)]
        )
        aprons = [item for item in aprons if id(item) not in absorbed]
        earthworks = [
            (work, name) for work, name in earthworks if id(work) not in absorbed
        ]
    station_stairs = tuple(stair for deck in station_decks for stair in deck.stairs)
    if station_stairs:
        replaced_ends = {
            frozenset((flight.coords[0], flight.coords[-1]))
            for deck in station_decks
            for flight in deck.flights
        }
        ground_stairs = [
            stair
            for stair in stairs[len(elevated_stairs) :]
            if frozenset(tuple(np.round(port.point, 6)) for port in stair.ports)
            not in replaced_ends
        ]
        elevated_stairs += station_stairs
        stairs = [*elevated_stairs, *ground_stairs]
        architecture.pedestrian_overpasses += station_decks
    platform_descents = architecture.platform_descents
    if descents:
        fitted_ids = {id(stair) for stair in descents.values()}
        platform_descents = tuple(
            stair for stair in ground_stairs if id(stair) in fitted_ids
        )
    earthworks.extend(
        (platform, "paving") for platform in station.platforms
    )
    bridge_approaches = tuple(
        approach
        for deck in viaducts
        if isinstance(deck, Viaduct)
        for approach in deck.shore_approaches
    )
    profiled_bridge_cuts = tuple(
        (bridge, bridge.earthworks)
        for bridge in architecture.bridge_networks
        if bridge.ground_pavement is not None
    )
    bridge_cuts = shapely.union_all(
        [
            *(
                bridge.earthworks
                for bridge in architecture.bridge_networks
                if bridge.ground_pavement is None
            ),
            *(approach.earthworks for approach in bridge_approaches),
            *(feeder.earthworks for feeder in architecture.water_bridge_feeders),
        ]
    )
    reserved_bridge_cuts = shapely.union_all(
        [bridge_cuts, *(area for _, area in profiled_bridge_cuts)]
    )
    channel_approaches = ()
    if pending_approaches or any(
        layer == "waterway" and tags.get("brunnel") == "tunnel"
        for layer, _, tags in source.features
    ):
        route_surface = shapely.union_all(list(roads.values()))
        occupied = shapely.union_all(
            [
                bodies,
                reserved_decks,
                reserved_bridge_cuts,
                junction_area,
                track_paving,
                crossing_cuts,
                *structures,
                *(work.footprint for work, _ in earthworks),
                *(stair.footprint for stair in stairs),
            ],
            grid_size=1e-6,
        )
        architecture.covered_waterways = plan_covered_waterways(
            source.features,
            extent,
            route_surface,
            occupied,
            vertices,
            quads,
            bridge_ground(),
        )
        if architecture.covered_waterways:
            channels = shapely.union_all(
                [item.openings for item in architecture.covered_waterways]
            )
            cuts = cuts.union(channels)
            openings = openings.union(channels)
            reserve_deck_space(channels)
        if pending_approaches:
            claims = shapely.union_all(
                [
                    occupied,
                    route_surface,
                    *(item.footprint for item in architecture.covered_waterways),
                ],
                grid_size=1e-6,
            )
            channel_approaches = tuple(
                unclaimed_channel_approaches(pending_approaches, claims)
            )
            restored_water = tuple(clipped_water(channel_approaches, extent))
            water_plan = (*water_plan, *channel_approaches)
            water = (*water, *restored_water)
            bodies = shapely.union_all(
                [bodies, *(footprint for _, footprint in restored_water)]
            )
    shoulders = (
        ballast_shoulders(surface_rails, earthworks, extent) if surface_rails else {}
    )
    if shoulders:
        earthworks = [
            (shoulders.get(id(work), work), material) for work, material in earthworks
        ]
    rail_paths = [
        *rail_approaches.values(),
        *(shoulders.get(id(formation), formation) for formation, _ in surface_rails),
    ]
    vaults = tuple(
        tunnel.vault
        for tunnel in architecture.pedestrian_tunnels
        if tunnel.vault is not None
    )
    vault_paths = [approach for vault in vaults for approach in vault.approaches]
    road_banks = [
        contact
        for road, _ in profiled_bridge_cuts
        if (contact := RoadBankContact.from_network(road)) is not None
    ]
    if cycleways or rail_paths or vault_paths or road_banks:
        paths = (
            [*(landing.path for landing in cycleways), *lower_cycleways]
            if cycleways
            else []
        )
        nearby = shapely.union_all(
            [
                *(path.footprint for path in (*paths, *rail_paths, *vault_paths)),
                *(contact.retaining_edge for contact in road_banks),
            ]
        ).buffer(RAIL_BANK_REACH_M if rail_paths else BANK_REACH_M, quad_segs=2)
        shapely.prepare(nearby)
        protected = shapely.union_all(
            [
                shape
                for shape in (
                    bodies,
                    reserved_decks,
                    track_paving,
                    crossing_cuts,
                    reserved_bridge_cuts,
                    *structures,
                    *roads.values(),
                    *(item.footprint for item, _ in earthworks),
                    *(stair.footprint for stair in stairs),
                    *(deck.footprint for deck in rail_decks),
                    *(
                        column
                        for approach in bridge_approaches
                        for _, column in approach.supports
                    ),
                    *(tunnel.footprint for tunnel in tunnels),
                    *(item.bore.footprint for item in architecture.pedestrian_tunnels),
                    *(item.bore.footprint for item in architecture.rail_tunnels),
                )
                if nearby.intersects(shape)
            ],
            grid_size=1e-6,
        )
        dry_banks = list(approach_banks(paths, bridge_ground(), protected, extent))
        if vault_paths:
            available = shapely.union_all(
                [protected, *(bank.footprint for bank in dry_banks)], grid_size=1e-6
            )
            dry_banks.extend(
                approach_banks(
                    vault_paths,
                    bridge_ground(),
                    available,
                    extent,
                    allow_fill=True,
                    abutments=shapely.union_all(
                        [edge for vault in vaults for edge in vault.abutments]
                    ),
                )
            )
        if rail_paths:
            occupied = shapely.union_all(
                [protected, *(bank.footprint for bank in dry_banks)], grid_size=1e-6
            )
            dry_banks.extend(
                approach_banks(rail_paths, bridge_ground(), occupied, extent, rail=True)
            )
        if road_banks:
            occupied = shapely.union_all(
                [
                    protected,
                    *(bank.footprint for bank in dry_banks),
                    *(road.footprint for road in architecture.bridge_networks),
                ],
                grid_size=1e-6,
            )
            dry_banks.extend(
                road_approach_banks(road_banks, bridge_ground(), occupied, extent)
            )
        bank_grades.extend(dry_banks)
        earthworks.extend((bank, "ground") for bank in dry_banks)
    bank_cut = bank_ground_cut(
        junction_area,
        [c.footprint for c in crossings if id(c.span) in joined_road_spans],
    )
    surface, indices = compound_ground(vertices, quads, junctions, bank_cut)
    if architecture.bank_cycleways:
        protected_bank = shapely.union_all(
            [ride_obstacles, *(walk.floor.footprint for walk in bridge_walks)]
        )
        architecture.bank_cycleways = tuple(
            bank_continuations(ride, transport, extent, protected_bank)
            for ride in architecture.bank_cycleways
        )
        for ride in architecture.bank_cycleways:
            surface, indices = grade_bank_paths(surface, indices, ride, protected_bank)
    for joined in paved_rail_approaches.values():
        patch = joined.terrain_patch
        clipped = crop_triangles(patch.vertices, patch.triangles, extent.bounds)
        surface, indices = replace_terrain_patch(surface, indices, *clipped)
    if architecture.landing_ground is not None:
        patch = architecture.landing_ground.patch.mesh
        vertices_in_crop, faces_in_crop = crop_triangles(
            patch.vertices, patch.triangles, (*vertices[0, :2], *vertices[-1, :2])
        )
        surface, indices = replace_terrain_patch(
            surface, indices, vertices_in_crop, faces_in_crop
        )
    if terrain_lattice is not None:
        grading_cuts = (bodies, cuts, crossing_cuts, junction_area)
        walk_surfaces = tuple(roads[name] for name in PAVED_WALK_MATERIALS)
        grading_obstacles = (
            track_paving,
            *(
                roads[name]
                for name in roads
                if name != "road" and name not in PAVED_WALK_MATERIALS
            ),
            *structures,
            *(work.footprint for work, _ in earthworks),
            *(stair.footprint for stair in stairs),
            *(patch.footprint for patch in paved_rail_approaches.values()),
            *(
                (architecture.landing_ground.patch.footprint,)
                if architecture.landing_ground
                else ()
            ),
        )
        architecture.road_benches = fit_road_benches(
            BridgeGround(source, vertices, quads),
            paved,
            roads["road"],
            (*grading_cuts, reserved_decks, *grading_obstacles),
            window=extent,
            walk_surfaces=walk_surfaces,
            street_landings=tuple(exits[-1] for _, exits, _ in returns),
            retained=available_road_benches(
                retained_road_benches,
                roads["road"],
                (*grading_cuts, *grading_obstacles, *walk_surfaces),
            ),
        )
        for bench in architecture.road_benches:
            surface, indices = replace_terrain_patch(
                surface, indices, bench.mesh.vertices, bench.mesh.triangles
            )
    bank_panels = set()
    terminal_landings = {}
    first_bank = first_stair + sum(
        len(f.treads) for f in stairs[len(elevated_stairs) :]
    )
    if returns and architecture.road_benches:
        bank_blockers = [
            bodies,
            openings,
            cuts,
            crossing_cuts,
            junction_area,
            reserved_decks,
            track_paving,
            *structures,
            *(work.footprint for work, _ in earthworks),
            *(stair.footprint for stair in stairs),
            *(patch.footprint for patch in paved_rail_approaches.values()),
        ]
        accesses = tuple(
            bank_stairs(
                [exits[-1] for _, exits, _ in returns],
                architecture.road_benches,
                paved,
                roads["road"],
                extent,
                bank_blockers,
                height,
            )
        )
        accesses, consumed = join_bank_stairs(
            accesses,
            aprons,
            paved,
            roads["road"],
            extent,
            bank_blockers,
            height,
            ground_stairs,
        )
        if consumed:
            aprons = [p for p in aprons if id(p) not in consumed]
            earthworks = [(p, m) for p, m in earthworks if id(p) not in consumed]
        accesses = continue_bank_forks(
            accesses, paved, roads["road"], extent, bank_blockers, height
        )
        architecture.stair_bank_access = tuple(axis for _, _, axis in accesses)
        for flight, panels, _ in accesses:
            stairs.append(flight)
            ground_stairs.append(flight)
            aprons.extend(panels)
            earthworks.extend((panel, panel.material) for panel in panels)
            bank_panels.update(map(id, panels))
            for panel in panels:
                if isinstance(panel, TerminalLanding):
                    terminal_landings[id(panel)] = (panel, [])
        architecture.stair_bank_landings = tuple(terminal_landings.values())
    bank_bores = []
    if architecture.bank_cycleways:
        bank_cover = shapely.union_all(
            [protected_bank, *(link.footprint for link in links)]
        )
        unavailable = shapely.union_all(
            [cuts, *(form.polygon for form in building_forms)]
        )
        fitted_rides = []
        for ride in architecture.bank_cycleways:
            ride = extend_bank_passage(
                ride,
                transport,
                crossings,
                source,
                water,
                bodies,
                extent,
                bank_cover,
                unavailable,
                (surface, indices),
            )
            if ride.bore is not None:
                bore = ride.bore
                bank_bores.append(bore)
                unavailable = unavailable.union(bore.footprint)
            fitted_rides.append(ride)
    if bank_bores:
        staged = reseat_bank_stairs(
            bank_bores,
            stairs,
            ground_stairs,
            landings,
            earthworks,
            (surface, indices),
            bank_cover,
        )
        if staged is None:
            bank_bores = []
    if bank_bores:
        architecture.bank_head_stairs = tuple(
            new
            for old, new in zip(ground_stairs, staged[1], strict=True)
            if new is not old
        )
        stairs, ground_stairs, landings, earthworks, (surface, indices) = staged
        architecture.bank_cycleways = tuple(fitted_rides)
        ramps_open = shapely.union_all([b.openings for b in bank_bores])
        cuts = cuts.union(ramps_open)
        openings = openings.union(ramps_open)
        # Remove only the displaced source pavement. Shared paths retain
        # their original surface even where they overlap a retired strip.
        claims = tuple(
            ride.bore_claim for ride in fitted_rides if ride.bore_claim is not None
        )
        previous = ground_routes(paved, extent, replaced_paths=replaced_paths)
        revised = ground_routes(
            paved,
            extent,
            replaced_paths=replaced_paths,
            carried_routes=(*ground_routes.keywords["carried_routes"], *claims),
        )
        for material in {ride.material for ride in fitted_rides if ride.bore}:
            removed = previous[material].difference(revised[material])
            roads[material] = roads[material].difference(removed)
        bore_height = WallGround.from_triangles(surface[indices]).heights
    pieces = [
        (foot, z, stair.material)
        for stair in stairs[len(elevated_stairs) :]
        for foot, z in zip(stair.treads, stair.heights, strict=True)
    ]
    stair_tops = {
        i: (z, name) for i, (_, z, name) in enumerate(pieces, start=first_stair)
    }
    graded = {
        i: item for i, item in enumerate(earthworks, start=first_stair + len(pieces))
    }
    bridge_floors = {id(walk.floor) for walk in bridge_walks}
    passage_ports = [path.joined_edge for path in lower_cycleways] + [
        contact.opening
        for passage in passages
        for contact in passage.route.stair_contacts
    ]
    deck_stair_edges = [
        *(link.stair_edge for link in links),
        *(
            edge
            for bridge in architecture.pedestrian_overpasses
            for edge in bridge.contacts
        ),
        *(
            shapely.LineString(access.flight.ports[-1].edge)
            for access in architecture.viaduct_stairs
        ),
    ]
    stair_limit = shapely.LineString()
    if stairs:
        perimeter = shapely.union_all([stair.footprint for stair in stairs]).boundary
        contacts = shapely.union_all(
            [joined_edges, *(apron.edge for apron in aprons), *deck_stair_edges]
        )
        stair_limit = perimeter.difference(contacts, grid_size=1e-6)
        if passage_ports:
            stair_limit = stair_limit.difference(
                shapely.union_all(passage_ports), grid_size=1e-6
            )
    names.update({i: i for i in stair_tops.keys() | graded.keys()})
    seated = shapely.Polygon()
    if pending_seats:
        protected = shapely.union_all(
            [
                bodies,
                cuts,
                crossing_cuts,
                junction_area,
                track_paving,
                *structures,
                *(work.footprint for work, _ in earthworks),
                *(stair.footprint for stair in stairs),
            ]
        )
        architecture.bridge_networks, surface, indices = _install_bridge_seats(
            architecture.bridge_networks, surface, indices, extent, protected
        )
        seated = shapely.union_all(
            [
                seat.footprint
                for deck in architecture.bridge_networks
                for seat in deck.ground_seats
            ]
        )
        walk_cuts = pedestrian_bridge_clearance(
            paved,
            architecture.bridge_networks,
            surface,
            quads,
            extent,
            faces=indices,
        )
        if walk_cuts:
            options = {"replaced_paths": replaced_paths, "road_widths": road_widths}
            before = ground_routes(paved, extent, **options)
            after = ground_routes(paved, extent, walk_cuts=walk_cuts, **options)
            for name in ROUTE_MATERIALS:
                retained = roads[name].difference(before[name].difference(after[name]))
                added = after[name].difference(before[name]).difference(claimed_roads)
                roads[name] = retained.union(added)
    cut_banks = [
        pavement_excavation(
            deck.top,
            surface,
            indices,
            area.intersection(extent).difference(bodies),
            contact_margin_m=0.002,
        )
        for deck, area in profiled_bridge_cuts
    ]
    for deck, cut in (
        *deck_excavations,
        *(
            (deck, viaduct_excavation(deck, surface, indices, extent, bodies))
            for deck in viaducts
            if isinstance(deck, Viaduct)
            and deck.stack_spacing == 0
            and deck.prescribed_profile
        ),
    ):
        if cut.is_empty:
            continue
        cut_banks.append(cut)
        edges = np.asarray(tuple(excavation_wall_edges(deck, cut, extent)))
        if len(edges):
            floor = deck.height(edges)
            natural = height(edges.reshape(-1, 2)).reshape(floor.shape)
            vertical_faces(
                meshes,
                "retaining wall",
                np.dstack((edges, floor)),
                np.maximum(floor, natural),
            )
    road_cut = shapely.Polygon()
    if road_links := architecture.deck_landings[0]:
        road_cut = shapely.union_all(
            [
                pavement_excavation(
                    link.top,
                    surface,
                    indices,
                    link.footprint.intersection(extent).difference(bodies),
                )
                for link in road_links
            ]
        )
        cut_banks.append(road_cut)
    if cut_banks:
        bridge_cuts = shapely.union_all([bridge_cuts, *cut_banks], grid_size=1e-7)
    if not seated.is_empty:
        bridge_cuts = bridge_cuts.union(seated)
        road_cut = road_cut.union(seated)
    footprints = {}
    if architecture.water_bridgeheads:
        names[-5] = "fitted lower pavement"
        footprints[-5] = shapely.union_all(
            [head.lower_pavement for head in architecture.water_bridgeheads]
        ).intersection(extent)
        names[-6] = "fitted bridge landing"
        footprints[-6] = shapely.union_all(
            [
                walk.ground_apron
                for head in architecture.water_bridgeheads
                for walk in head.walks
            ]
        ).intersection(extent)
    if support.terrain_lattice is not None:
        outside = box(*vertices[0, :2], *vertices[-1, :2]).difference(extent)
        if not outside.is_empty:
            names[-2] = "outside local terrain"
            footprints[-2] = outside
    if not bridge_cuts.is_empty:
        names[-3] = "bridge approach cut"
        footprints[-3] = bridge_cuts.intersection(extent)
    if not crossing_cuts.is_empty:
        names[-4] = "rail crossing cut"
        footprints[-4] = crossing_cuts
    footprints[1] = bodies
    if not cuts.is_empty:
        names[-1] = "tunnel opening"
        footprints[-1] = cuts
    footprints.update(
        {i: foot for i, (foot, _, _) in enumerate(pieces, start=first_stair)}
    )
    footprints.update(
        {i: work.footprint.intersection(extent) for i, (work, _) in graded.items()}
    )
    if any(relative_walk_layer(tags) is not None for _, tags in paved):
        relative_walk_reservations = shapely.union_all(
            [
                bodies,
                cuts,
                track_paving,
                crossing_cuts,
                road_cut,
                reserved_decks,
                junction_area,
                *structures,
                *(stair.footprint for stair in stairs),
                *(work.footprint for work, _ in earthworks),
                *(formation.footprint for formation, _ in surface_rails),
                *(item.bore.footprint for item in architecture.pedestrian_tunnels),
            ]
        )
        architecture.relative_walk_approaches = relative_walk_approaches(
            paved,
            roads,
            extent,
            shapely.union_all(
                [
                    relative_walk_reservations,
                    *(roads[name] for name in CARRIAGEWAY_MATERIALS),
                ]
            ),
        )
    indoor = [
        side.indoor_floor for _, *sides in hall_grades for side in sides
        if side.indoor_floor is not None
    ]
    if indoor:
        roads["sidewalk"] = shapely.union_all([roads["sidewalk"], *indoor])
    connections = ramps = ramp_approaches = ()
    ramp_cut = shapely.Polygon()
    if architecture.relative_walk_approaches:
        retained_pavement = shapely.union_all(tuple(roads.values()))
        retained_walks = shapely.union_all(
            [roads[name] for name in PAVED_WALK_MATERIALS]
        )
        connections = tuple(
            relative_walk_crossing_paths(
                paved, architecture.relative_walk_approaches, roads["road"]
            )
        )
        crossing_approaches = shapely.union_all(
            [route_area(course, width) for course, _, width, _ in connections]
        )
        protected = shapely.union_all(
            [
                relative_walk_reservations,
                retained_pavement,
                crossing_approaches,
            ]
        )
        fitted = dict(
            grade_relative_walks(
                architecture.relative_walk_approaches,
                surface,
                indices,
                protected,
                crossing_approaches,
                retained_walks,
            )
        )
        architecture.relative_walk_approaches = tuple(
            fitted[approach][0] if approach in fitted else approach
            for approach in architecture.relative_walk_approaches
        )
        ramps = tuple((floor, walls) for _, floor, walls in fitted.values())
        ramp_approaches = tuple(approach for approach, _, _ in fitted.values())
        paved_areas = retained_pavement
        for material in (*PAVED_WALK_MATERIALS, "unpaved path"):
            added = shapely.union_all(
                [
                    a.footprint
                    for a in architecture.relative_walk_approaches
                    if a.material == material
                ]
            ).difference(paved_areas)
            roads[material] = roads[material].union(added)
            paved_areas = paved_areas.union(added)
        ramp_cut = shapely.union_all([floor.footprint for floor, _ in ramps])
    trail_additions = trail_links(
        paved, extent, roads,
        [
            *footprints.values(), *structures, track_paving, reserved_decks, junction_area, ramp_cut,
            *(pad.footprint for pad in foundations), *(form.polygon for form in building_forms),
            *(g for layer, g, _ in source.features if layer in ("barrier", "waterway")),
        ],
        surface, indices,
    )
    if trail_additions is not None:
        roads["unpaved path"] = roads["unpaved path"].union(trail_additions)
    roads["road"] = round_road_islands(
        roads["road"],
        [
            *footprints.values(),
            *structures,
            track_paving,
            reserved_decks,
            junction_area,
            ramp_cut,
            *(pad.footprint for pad in foundations),
            *(area for name, area in roads.items() if name != "road"),
        ],
    )
    footprints.update({i: roads[name] for i, name in enumerate(ROUTE_MATERIALS, 2)})
    embedded_rail_blockers = (
        bodies,
        openings if tram_footprint is None else openings.difference(tram_openings),
        cuts if tram_footprint is None else cuts.difference(tram_openings),
        crossing_cuts,
        *structures,
        *(crossing.footprint for crossing in crossings),
        *(pier for deck in rail_decks for pier in deck.supports),
        *(
            pier
            for deck in architecture.pedestrian_overpasses
            for _, pier in deck.supports
        ),
        *(stair.footprint for stair in stairs),
        *(work.footprint for work, _ in earthworks),
    )
    if formation is not None and bridge_tracks:
        tram_links = tuple(link for _, _, link in bridge_tracks)
        formation = replace(formation, ordinary=formation.ordinary + tram_links)
    tram_route = getattr(source, "street_tram_route", None)
    tram = street_tram_surfaces(
        formation or street_axes,
        extent,
        shapely.Polygon(),
        embedded_rail_blockers,
        viaducts,
        surface,
        indices,
        water_tracks=routes,
        tunnel_footprint=tram_footprint,
        apron_exclusions=tuple(area for name, area in roads.items() if name != "road"),
        journey=route_street_tram(formation, *tram_route)
        if tram_route is not None
        else None,
    )
    if tram:
        # The carriageway owns the grade and access. Only its finish is concrete.
        bed = tram["tram slab"]
        support.tram_road_panels = tuple(
            polygons(bed.intersection(roads["road"], grid_size=1e-6))
        )
        tram["tram slab"] = bed.difference(roads["road"], grid_size=1e-6)
    head_cuts = {}
    if graph is not None:
        plazas = pedestrian_plazas(paved)
        claimed_tracks = shapely.union_all(
            [
                *(
                    entry.formation.footprint
                    for entry in paved_rail_approaches.values()
                ),
                *(
                    span.formation.footprint
                    for span in architecture.viaduct_rail_approaches
                ),
            ]
        )
        plaza_layout = plaza_track_layout(graph, source.metric, plazas)
        plaza_rails = street_tram_surfaces(
            unclaimed_plaza_tracks(plaza_layout, claimed_tracks),
            extent,
            plazas,
            (*embedded_rail_blockers, track_paving, claimed_tracks),
            viaducts,
            surface,
            indices,
            centre_space=plazas,
        )
        switches, head_cuts = plaza_switch_surfaces(
            plaza_layout,
            paved,
            plazas,
            paved_rail_approaches,
            extent,
            embedded_rail_blockers,
            viaducts,
            surface,
            indices,
        )
        if switches:
            for name, other in (
                ("tram rail", "tram flangeway"),
                ("tram flangeway", "tram rail"),
            ):
                old = plaza_rails.get(name, shapely.Polygon())
                plaza_rails[name] = old.difference(
                    switches[other], grid_size=1e-6
                ).union(switches[name], grid_size=1e-6)
            plaza_rails["tram slab"] = plaza_rails.get(
                "tram slab", shapely.Polygon()
            ).union(switches["tram slab"], grid_size=1e-6)
        for name, area in plaza_rails.items():
            material = tram.get(name, shapely.Polygon())
            tram[name] = shapely.union_all(
                [*polygons(material), *polygons(area)], grid_size=1e-6
            )
    rail_grooves = shapely.union_all(
        [
            joined.grooves.difference(head_cuts[key])
            if key in head_cuts
            else joined.grooves
            for key, joined in paved_rail_approaches.items()
        ]
    ).intersection(extent)
    rail_head_replacements = {}
    for (track, _), cut in head_cuts.items():
        rail_head_replacements[track] = rail_head_replacements.get(
            track, shapely.Polygon()
        ).union(cut)
    if not rail_grooves.is_empty:
        tram["tram flangeway"] = rail_grooves.union(
            tram.get("tram flangeway", shapely.Polygon())
        )
    first_tram = first_stair + len(pieces) + len(earthworks)
    tram_footprints = {}
    for label, (name, area) in enumerate(tram.items(), first_tram):
        names[label] = name
        tram_footprints[label] = area
    footprints = tram_footprints | footprints
    protected = shapely.Polygon()
    if water_plan:
        margin = bodies.buffer(SHORE_REACH_M, quad_segs=2)
        shapely.prepare(margin)
        protected = shapely.union_all(
            [
                track_paving,
                *(c.footprint for c in crossings),
                *(patch.footprint for patch in water_site.bridgehead_patches),
                *(
                    geom
                    for key, geom in footprints.items()
                    if key != 1 and margin.intersects(geom)
                ),
                *(geom for geom in structures if margin.intersects(geom)),
            ],
            grid_size=1e-6,
        )
    shore = shore_grade(water_plan, extent, protected)
    if shore.contacts:
        revetments = paved_revetments(
            shore, source, crossings, roads, bridge_ground().heights if crossings else height
        )
        shore = replace(shore, revetments=revetments)
    support.shore = shore
    dry_banks = []
    building_stamps = None
    breaks = [
        *shore.breaks(bodies, extent),
        *(
            edge
            for shape in [
                *passages,
                *fitted_passages,
                *lower_walk_networks,
                *(
                    work
                    for work, _ in earthworks
                    if isinstance(work, (CrossingExit, JunctionPanel))
                ),
                *(landing.path for landing in cycleways),
                *lower_cycleways,
                *bank_grades,
                *rail_approaches.values(),
                *(formation for formation, _ in surface_rails),
                *station.platforms,
            ]
            for edge in shape.breaks
        ),
    ]
    if foundations:
        reserved = shapely.union_all(
            [
                *footprints.values(),
                junction_area,
                extent.boundary,
                ramp_cut,
                *(hall.openings for hall in surface_stations.values()),
            ]
        )
        building_stamps = BuildingStamps(foundations, reserved)
        breaks.extend(building_stamps.breaks())
    support.road_footprint = roads["road"]
    dirt = roads["unpaved road"]
    if not dirt.is_empty:
        if salt_area is not None and salt_area.intersects(dirt):
            support.salt_tracks = salt_road_wear(
                paved, dirt.difference(bodies), salt_area
            )
            if support.salt_tracks is not None:
                breaks.extend(support.salt_tracks.breaks())
        support.sandy_tracks = sandy_tracks(
            paved, dirt, source.features, sand_area=sand_area
        )
        if support.sandy_tracks is not None:
            breaks.extend(support.sandy_tracks.breaks(SAND_RUT_WIDTHS))
        if native_dirt or dryland_tracks:
            mineral = dirt
            if support.sandy_tracks is not None:
                mineral = dirt.difference(support.sandy_tracks.footprint)
            support.native_tracks = native_tracks(
                paved, mineral, allow_generic_roads=native_dirt
            )
            if support.native_tracks is not None:
                breaks.extend(support.native_tracks.breaks())
        occupied = shapely.union_all(
            [
                extent.boundary,
                *(
                    area
                    for label, area in footprints.items()
                    if names[label] != "unpaved road"
                ),
            ]
        )
        edges = dirt.boundary.difference(occupied.buffer(1e-4))
        if not edges.is_empty:
            support.dirt_road_edges = edges
            for width in (DIRT_ROAD_SHOULDER_M, *DIRT_ROAD_CENTRE_M):
                breaks.append(
                    edges.buffer(width, quad_segs=4).boundary.intersection(dirt)
                )
    road = roads["road"]
    walks, edges, obstacles = paved_walk_contacts(
        [roads[name] for name in PAVED_WALK_MATERIALS],
        extent, footprints, names, graded, (track_paving, bodies),
    )
    barriers = (extent.boundary, track_paving, bodies, junction_area, reserved_decks, *structures)
    corners, corner_shoulders = junction_margins(road, walks, (*barriers, *obstacles))
    if not corners.is_empty:
        edges = edges.union(corners)
    if not edges.is_empty:
        support.walk_terrain_edges = edges
    landing_sites = list(landing_junctions(ground_stairs, paved, roads["road"]))
    breaks.extend(landing_grade_breaks(landing_sites, walks, edges))
    for entry in hall_grades:
        for profile in entry:
            breaks.extend(profile.breaks())
    cover_start = first_tram + len(tram)
    ground_cover = plan_ground_cover(
        source.features,
        extent,
        footprints,
        names,
        roads["unpaved path"],
        woodland_prior=woodland_prior,
        woodland_openings=woodland_openings,
    )
    vegetation = ground_cover.materials
    breaks.extend(ground_cover.breaks)
    support.trail_litter_edges = ground_cover.trail_litter_edges
    support.meadow_woodland_edges = ground_cover.meadow_woodland_edges
    forest = vegetation["forest floor"]
    if not road.is_empty:
        reserved = shapely.union_all(
            [*barriers, *(area for label, area in footprints.items() if names[label] != "road")]
        )
        edges, shoulder = roadside_bands(road, extent, reserved)
        if not corners.is_empty:
            edges = edges.union(corners)
        if not corner_shoulders.is_empty:
            shoulder = shoulder.union(corner_shoulders)
        if not edges.is_empty:
            support.natural_pavement_edges = edges
            breaks.extend(pavement_margin_breaks(edges, road))
            if not shoulder.is_empty:
                support.open_shoulder_edges = shoulder
                if mineral_roadside:
                    breaks.extend(shoulder_breaks(shoulder, extent.difference(reserved), road))
        if not forest.is_empty:
            grassland = vegetation["grass"].union(vegetation["meadow"])
            contacts = woodland_shoulders(shoulder, forest, grassland)
            if not contacts.is_empty:
                support.forest_road_contacts = contacts
                breaks.extend(
                    shoulder_breaks(
                        contacts, forest.difference(reserved.union(grassland)), road
                    )
                )
    if sand_area is not None:
        boundary = sand_area.boundary.intersection(extent)
        if not boundary.is_empty:
            breaks.append(boundary)
    for edge in substrate_breaks:
        clipped = edge.intersection(extent)
        if not clipped.is_empty:
            breaks.append(clipped)
    trail = roads["unpaved path"]
    if (blend_open_trails or trail_track_observations) and not trail.is_empty:
        reserved = shapely.union_all(
            [
                extent.boundary,
                *(
                    area
                    for label, area in footprints.items()
                    if names[label] != "unpaved path"
                ),
                bodies,
                *(() if sand_area is None or blend_dune_trails else (sand_area,)),
            ]
        )
        if blend_open_trails:
            support.trail_shoulders = trail_shoulders(
                trail,
                paved,
                reserved,
                vegetation,
                sand=sand_area if blend_dune_trails else None,
                links=trail_additions,
            )
            if support.trail_shoulders:
                support.trail_footprint = trail.difference(reserved)
            for shoulder in support.trail_shoulders.values():
                breaks.extend(shoulder.breaks(trail))
        if trail_track_observations:
            support.paired_trails = paired_trails(
                source, transport, trail, trail_track_observations, reserved
            )
            for tracked in support.paired_trails:
                breaks.extend(tracked.breaks())
    if blend_mineral_trails or sand_area is not None:
        occupied = shapely.union_all(
            [
                extent.boundary,
                *(
                    area
                    for label, area in footprints.items()
                    if names[label] != "unpaved path"
                ),
                vegetation["forest floor"],
                vegetation["meadow"],
                bodies,
            ]
        )
        edges = trail.boundary.difference(occupied.buffer(1e-4))
        width = MINERAL_TRAIL_SHOULDER_M
        if sand_area is not None:
            edges = edges.intersection(sand_area)
            width = SAND_TRAIL_SHOULDER_M
        if not edges.is_empty:
            support.mineral_trail_edges = edges
            breaks.append(edges.buffer(width, quad_segs=4).boundary.intersection(trail))
        if native_dirt or native_trails:
            support.native_footpaths = native_footpaths(paved, trail)
            if not support.native_footpaths.is_empty:
                breaks.append(support.native_footpaths.boundary)
    for label, (material, cover) in enumerate(vegetation.items(), cover_start):
        if not cover.is_empty:
            names[label] = material
            footprints[label] = cover
    approach_paint = shapely.union_all(
        [
            crossing.road_paint.difference(crossing.footprint)
            for crossing in crossings
            if id(crossing.span) in joined_road_spans
            and crossing.road_paint is not None
        ]
    )
    if not approach_paint.is_empty and not junction_area.is_empty:
        approach_paint = approach_paint.intersection(junction_area)
    else:
        approach_paint = shapely.Polygon()
    approach_markings = shapely.get_parts(
        shapely.union_all(
            [
                approach_paint,
                *(f.ground_paint for f in architecture.water_bridge_feeders),
                *(link.ground_paint for link in architecture.deck_landings[0]),
            ]
        ).intersection(extent)
    )
    paint_obstacles = (
        bodies,
        junction_area,
        reserved_decks,
        track_paving,
        *approach_markings,
    )
    reserved_paint = shapely.union_all([*paint_obstacles, crossing_cuts])
    if bank_bores:
        architecture.bank_cycleways = tuple(
            draw_bank_bore(meshes, ride, bore_height, bank_cover)
            for ride in architecture.bank_cycleways
        )
    ground_pavement = {}
    station_earthworks = []
    fitted_path_cut = shapely.union_all(
        [passage.footprint for passage in fitted_passages]
    )
    ride_floors = [
        ride.passage for ride in architecture.bank_cycleways if ride.passage is not None
    ]
    separately_drawn = bridge_floors | {
        id(passage) for passage in (*fitted_passages, *ride_floors)
    }
    whole_walk_networks = {id(path) for path in lower_walk_networks}
    walk_guard_sites = []
    recessed_wall_sections = []
    station_rims = platform_rims(
        station.platforms,
        [work for work, material in earthworks if material == "rail ballast"],
    )

    station_rims.update(station.passages.hall_rims())
    if station_rims:
        for label, (work, material) in graded.items():
            if material == "rail ballast" and (rims := station_rims.get(id(work))):
                footprints[label] = ballast_partition(footprints[label], rims)

    def add_ground_surface(material, points, faces):
        if material in ROUTE_MATERIALS and len(faces):
            start = len(meshes.get(material, ((), ()))[1])
            ground_pavement.setdefault(material, []).append(
                slice(start, start + len(faces))
            )
        meshes.add(material, points, faces)

    # Preserve the solved ramp triangles through the inside of each bend.
    # The terrain partition still supplies the cut and its retaining walls.
    if ride_floors:
        draw_bank_returns(
            meshes,
            junctions,
            crossings,
            GroundSections(vertices, quads, height, ()),
            ride_floors,
            bodies,
        )
    for passage in ride_floors:
        floor = passage.surface.mesh
        add_ground_surface(passage.route.material, floor.vertices, floor.triangles)

    surface, indices, tram_walks = fit_tram_walks(
        surface, indices, street_axes, tram.get("tram slab"), paved, roads,
        obstacles=embedded_rail_blockers,
    )
    partitions = partition_tile(
        surface,
        indices,
        np.zeros(len(indices), dtype=int),
        names,
        footprints,
        breaks=breaks,
        cache=getattr(source, "partition_cache", None),
    )
    partitions = fit_landing_grades(
        partitions, landing_sites, stair_tops, graded=graded
    )
    partitions = grade_hall_floors(partitions, hall_grades, stair_tops, graded)
    stair_walls = []
    hall_paving = {}
    for name, points, faces in _boarding_partitions(partitions, graded):
        if name in {
            "bridge approach cut",
            "fitted bridge landing",
            "fitted lower pavement",
            "rail crossing cut",
            "tunnel opening",
            "outside local terrain",
        }:
            continue
        # Boundary noding can leave a terrain face across a pavement cut.
        points, faces = cut_terrain(points, faces, road_cut)
        if name in SOIL_MATERIALS:
            points, faces = cut_terrain(points, faces, fitted_path_cut)
        if (
            name in SOIL_MATERIALS
            or name in PAVED_WALK_MATERIALS
            or name == "unpaved path"
        ):
            points, faces = cut_terrain(points, faces, ramp_cut)
        if name == "sidewalk" and platform_descents:
            contacts = passage_sites(
                platform_descents, station.platforms, transport
            )
            faces = trim_platform_contacts(points, faces, contacts)
        if name in TRAM_SURFACE_OFFSETS:
            open_edges = None
            if routes and name == "tram flangeway":
                open_edges = shapely.union_all(
                    [c.footprint.boundary for c, _ in routes]
                )
            draw_embedded_tram_surface(
                meshes, name, points, faces, tram[name], open_edges=open_edges
            )
            if name == "tram rail" and len(faces):
                end = len(meshes["rail head"][1])
                support.embedded_rails = EmbeddedRailHeads(
                    slice(end - len(faces), end), tram[name]
                )
            continue
        if name in graded:
            earthwork, ground_material = graded[name]
            recessed = id(earthwork) in whole_walk_networks
            if (plaza := rail_plazas.get(id(earthwork))) is not None:
                draw_rail_plaza(meshes, points, faces, plaza)
                continue
            if isinstance(earthwork, DeckWalkLink) or (
                isinstance(earthwork, BankSlope) and earthwork.surface is not None
            ):
                continue
            if isinstance(earthwork, BankSlope):
                if not len(faces):
                    continue
                bank = refine_bank_surface(earthwork, points, faces)
                surfaces = [(ground_material, bank.vertices, bank.triangles)]
                wall_sections = None
            else:
                slopes = [slope for slope in bank_grades if slope.borders(earthwork)]
                rim = partial(bank_rim, slopes=slopes) if slopes else None
                collect_walls = (
                    recessed
                    or id(earthwork) in bank_panels
                    or isinstance(earthwork, SurfacePlatform)
                )
                wall_sections = [] if collect_walls else None
                surfaces = earthwork_meshes(
                    points,
                    faces,
                    earthwork,
                    ground_material,
                    rim,
                    wall_material="retaining wall"
                    if recessed or id(earthwork) in bank_panels or (
                        ground_material == "rail ballast"
                        and (earthwork.deck_hardware or id(earthwork) in landing_formations)
                    )
                    else "bridge deck",
                    wall_sections=wall_sections,
                    shared_rims=station_rims.get(id(earthwork), ()),
                )
            for material, graded_vertices, indices in surfaces:
                if (
                    isinstance(earthwork, SurfacePlatform)
                    and material == ground_material
                ):
                    station, (graded_vertices, indices) = station.fit_boarding(
                        earthwork, graded_vertices, indices
                    )
                if (
                    station.passages.halls
                    and len(indices)
                    and isinstance(earthwork, (HallConcourse, SurfacePlatform))
                    and material != ground_material
                ):
                    station_earthworks.append(
                        EarthworkFaces.record(
                            material, graded_vertices, indices, rim=earthwork.footprint
                        )
                    )
                if id(earthwork) in separately_drawn and material == ground_material:
                    continue
                if isinstance(earthwork, HallConcourse) and material == ground_material:
                    hall_paving.setdefault(id(earthwork), []).append(graded_vertices[indices])
                if material == ground_material and (
                    recessed
                    or isinstance(earthwork, _GROUND_WALK_PARTS)
                    or id(earthwork) in bank_panels
                ):
                    if isinstance(earthwork, LandingPiece) and earthwork.panel_stations is not None:
                        support.concrete_panels.append(earthwork)
                    add_ground_surface(material, graded_vertices, indices)
                else:
                    meshes.add(material, graded_vertices, indices)
                if shore.contacts:
                    dry_banks.append(dry_shore_edges(shore, graded_vertices, indices))
            if wall_sections and isinstance(earthwork, SurfacePlatform):
                if guard_site := platform_guard_site(earthwork, wall_sections):
                    walk_guard_sites.append(guard_site)
            elif wall_sections and id(earthwork) in bank_panels:
                for tread, ground in wall_sections:
                    runs = exposed_wall_crests(ground, tread, earthwork.footprint)
                    if id(earthwork) in terminal_landings:
                        terminal_landings[id(earthwork)][1].extend(runs)
                    else:
                        retaining_edge_guards(
                            meshes, earthwork.footprint, runs, infill=True
                        )
            elif wall_sections:
                recessed_wall_sections.append((earthwork, wall_sections))
            continue
        if name == "water":
            continue
        if name in stair_tops:
            edges = points[faces][:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2, 3)
            wall = "retaining wall" if name >= first_bank else "sidewalk"
            step_height, name = stair_tops[name]
            rim = boundary_edges(edges, stair_limit)
            vertical_faces(meshes, wall, rim, step_height)
            if wall == "sidewalk" and len(rim):
                stair_walls.append((rim, step_height))
            points = points.copy()
            points[:, 2] = step_height
        if len(faces):
            used, inverse = np.unique(faces, return_inverse=True)
            terrain = points[used]
            if name in SOIL_MATERIALS:
                terrain = _grade_terrain(shore, source, terrain, building_stamps)
            if name == "unpaved path" and support.paired_trails:
                terrain[:, 2] += np.minimum.reduce(
                    [
                        track.fields(source, terrain[:, :2])[0]
                        for track in support.paired_trails
                    ]
                )
            triangles = inverse.reshape(-1, 3)
            if station.passages.halls and name in SOIL_MATERIALS:
                station_earthworks.append(
                    EarthworkFaces.record(name, terrain, triangles)
                )
            # Soil partitions already own compact arrays. Keep them packed through
            # grade fitting instead of expanding each vertex and face into a list.
            if name in SOIL_MATERIALS and name not in meshes:
                meshes[name] = terrain, triangles
            else:
                add_ground_surface(name, terrain, triangles)
            if shore.contacts:
                dry_banks.append(dry_shore_edges(shore, terrain, triangles))

    architecture = architecture.with_access(station.access_plan(platform_descents))
    for floor, _ in ramps:
        ramp = floor.surface.mesh
        material = floor.route.material
        add_ground_surface(material, ramp.vertices, ramp.triangles)
        roads[material] = roads[material].union(floor.footprint)

    # Crossing pavement is fixed before the train chooses its switch positions.
    for crossing in level_crossings:
        for name, points, triangles in crossing.fixed_products:
            if name in ROUTE_MATERIALS:
                add_ground_surface(name, points, triangles)

    # The main pavement batches are complete. Share the buffers across access,
    # crossing and foundation queries. MeshBuffers.add handles later additions.
    for material in ground_pavement:
        meshes[material] = tuple(map(np.asarray, meshes[material]))

    def ground_mesh(material):
        if material not in ground_pavement:
            return np.empty((0, 3)), np.empty((0, 3), dtype=int)
        points, faces = map(np.asarray, meshes[material])
        return points, np.concatenate(
            [faces[part] for part in ground_pavement[material]]
        )

    walk_areas = shapely.union_all([roads[name] for name in PAVED_WALK_MATERIALS])
    road_mesh = ground_mesh("road")
    walk_meshes = tuple(ground_mesh(name) for name in PAVED_WALK_MATERIALS)
    stair_walk_edge = stair_walk_edges(stair_walls, walk_meshes)
    soil_meshes = {
        name: tuple(map(np.asarray, meshes[name]))
        for name in SOIL_MATERIALS
        if connections and name in meshes and len(meshes[name][1])
    }
    observed_crossings = ground_crosswalks(
        paved,
        roads["road"],
        walk_areas,
        shapely.union_all(
            [
                *paint_obstacles,
                road_cut,
                fitted_path_cut,
                *structures,
                *(crossing.train_clearance() for crossing in level_crossings),
            ]
        ),
        road_mesh,
        walk_meshes,
        connections=connections,
        connection_reserved=relative_walk_reservations.union(roads["unpaved road"])
        if connections
        else None,
        soil_meshes=tuple(soil_meshes.values()),
        plan_steep=True,
        include_joint=True,
    )
    joint_crossings = tuple(item for item in observed_crossings if item.additional_roads)
    architecture.ground_crosswalks = tuple(
        item for item in observed_crossings if not item.additional_roads
    )
    landing_parts = [
        part
        for crossing in architecture.ground_crosswalks
        if not crossing.requires_grade_fit
        for part in crossing.landings
    ]
    if landing_parts:
        landing_footprint = shapely.union_all(landing_parts)
        areas = shapely.get_parts(landing_footprint)
        surface_sink = SimpleNamespace(add=add_ground_surface)
        for name, (points, faces) in soil_meshes.items():
            draw_pavement_finish(
                surface_sink,
                areas,
                points,
                faces,
                material="sidewalk",
                offset_m=0,
            )
            meshes[name] = cut_terrain(points, faces, landing_footprint)
    service_walks = tuple(service_walk_courses(paved, extent))
    passages = [
        (passage, form.polygon)
        for form in building_forms
        for passage in form.passages
        if passage.ground_axis is not None
    ]
    if observed_crossings or rail_decks or service_walks or passages:
        plinths = PlinthGradeContacts(
            building_forms, structures, source.features, bodies,
            cache=getattr(source, "partition_cache", None),
        )
        crossing_reservations = shapely.union_all(
            [
                reserved_paint,
                bridge_cuts,
                road_cut,
                fitted_path_cut,
                cuts,
                *(footprint for footprint, _, _ in pieces),
                *(work.footprint for work, _ in earthworks),
                *(formation.footprint for formation, _ in surface_rails),
            ]
        )
    if architecture.ground_crosswalks:
        (
            architecture.ground_crosswalks,
            ramps,
            architecture.relative_walk_approaches,
        ) = install_crossing_fits(
            architecture.ground_crosswalks,
            paved,
            roads["road"],
            meshes,
            ground_pavement,
            extent,
            crossing_reservations,
            cache=getattr(source, "partition_cache", None),
            approaches=architecture.relative_walk_approaches,
            ramps=ramps,
            ramp_approaches=ramp_approaches,
            service_walks=service_walks,
            covered_sources=covered_walk_sources(paved, rail_decks),
            plinths=plinths,
        )
    first_walk_wall = len(meshes.get("retaining wall", ((), ()))[1])
    if service_walks:
        protected = shapely.union_all(
            [
                crossing_reservations,
                *(floor.footprint for floor, _ in ramps),
                *(walk.footprint for walk in architecture.relative_walk_approaches),
                *(item.walk_reservation for item in architecture.ground_crosswalks),
            ]
        )
        architecture.return_walk_options = install_service_walks(
            service_walks,
            meshes,
            ground_pavement,
            protected,
            plinths,
            routes=paved,
            extent=extent,
        )
    if passages:
        reserved = shapely.union_all(
            [
                track_paving,
                *(formation.footprint for formation, _ in surface_rails),
                *(floor.footprint for floor, _ in ramps),
                *(walk.footprint for walk in architecture.relative_walk_approaches),
                *(item.grade_reservation for item in architecture.ground_crosswalks),
            ]
        )
        architecture.passage_approach_options = install_ground_passages(
            passages,
            meshes,
            ground_pavement,
            reserved,
            plinths,
            paved,
            architecture.return_walk_options,
        )
        installed = []
        for plan in architecture.passage_approach_options:
            if install_passage_approach(
                plan, meshes, ground_pavement, plinths, reserved, first_walk_wall
            ):
                installed.append(plan)
                reserved = shapely.union_all(
                    [
                        reserved,
                        plan.footprint,
                        *(side.footprint for side in plan.side_returns),
                    ]
                )
        architecture.passage_walks = tuple(installed)
    if rail_decks or joint_crossings:
        occupied = shapely.union_all(
            [
                cuts,
                track_paving,
                bridge_cuts,
                road_cut,
                fitted_path_cut,
                roads["unpaved road"],
                *(footprint for footprint, _, _ in pieces),
                *(work.footprint for work, _ in earthworks),
                *(formation.footprint for formation, _ in surface_rails),
                *(floor.footprint for floor, _ in ramps),
                *(walk.footprint for walk in architecture.relative_walk_approaches),
            ]
        )
    if rail_decks:
        (architecture.covered_footways, architecture.ground_crosswalks) = (
            install_covered_footways(
                paved,
                rail_decks,
                meshes,
                ground_pavement,
                extent,
                occupied,
                plinths,
                architecture.ground_crosswalks,
                roads["road"],
                joint_crossings=joint_crossings,
            )
        )
    if joint_crossings:
        protected = shapely.union_all(
            [
                occupied,
                crossing_reservations,
                *(pier for deck in rail_decks for pier in deck.supports),
                *(walk.footprint for walk in architecture.covered_footways),
                *(walk.footprint for walk in architecture.return_walk_options),
                *(walk.footprint for walk in architecture.passage_approach_options),
            ]
        )
        architecture.ground_crosswalks = install_joint_crossings(
            joint_crossings,
            architecture.ground_crosswalks,
            roads["road"],
            paved,
            meshes,
            ground_pavement,
            extent,
            protected,
            plinths,
        )
    if architecture.ground_crosswalks or architecture.covered_footways or passages:
        road_mesh = ground_mesh("road")
        walk_meshes = tuple(ground_mesh(name) for name in PAVED_WALK_MATERIALS)
    architecture.relative_walk_ramps = tuple(floor for floor, _ in ramps)
    for _, walls in ramps:
        for edges, heights in walls:
            vertical_faces(meshes, "retaining wall", edges, heights)
    architecture.relative_walk_approaches = tuple(
        measure_relative_walks(architecture.relative_walk_approaches, ground_mesh)
    )
    warnings = shapely.get_parts(
        shapely.union_all(
            [
                band
                for crossing in architecture.ground_crosswalks
                for band in crossing.warning_pavers
            ]
        )
    )
    for walk_mesh in walk_meshes:
        draw_pavement_finish(
            meshes, warnings, *walk_mesh, material="crossing tactile", offset_m=0.002
        )
    crosswalk_paint = shapely.get_parts(
        shapely.union_all(
            [
                stripe
                for crossing in architecture.ground_crosswalks
                for stripe in crossing.stripes()
            ]
        )
    )
    marked_crossings = shapely.union_all(
        [
            crossing.footprint
            for crossing in architecture.ground_crosswalks
            if crossing.marked
        ]
    )
    architecture.ground_road_markings = (
        *crosswalk_paint,
        *ground_lane_markings(
            paved,
            roads["road"],
            reserved_paint,
            road_widths,
            ground_replacements,
            traffic=support.traffic_courses,
            crosswalks=marked_crossings,
        ),
    )
    draw_projected_paint(meshes, approach_markings, *road_mesh)
    for tunnel in tunnels:
        draw_terrain_tunnel(meshes, tunnel, height)
    if planned_road_tunnels:

        def add_in_window(material, points, faces):
            points, faces = crop_triangles(points, faces, extent.bounds)
            if len(faces):
                meshes.add(material, points, faces)

        clipped = SimpleNamespace(add=add_in_window)
        for tunnel in planned_road_tunnels:
            draw_terrain_tunnel(clipped, tunnel, height)
    for tunnel in architecture.deck_road_tunnels:
        draw_deck_road_tunnel(meshes, tunnel, height, extent)
    for fork in architecture.deck_road_forks:
        draw_deck_road_fork(meshes, fork, height, extent)

    def vault_bank(xy):
        return bank_rim(np.c_[xy, height(xy)], bank_grades)

    for tunnel in architecture.pedestrian_tunnels:
        draw_pedestrian_tunnel(meshes, tunnel, height, bank_height=vault_bank)
    for tunnel in architecture.tram_tunnels:
        draw_tram_tunnel(meshes, tunnel, height)
    for waterway in architecture.covered_waterways:
        draw_covered_waterway(meshes, waterway, bridge_ground())
    for ford in architecture.fords:
        for name, points, faces in submerged_ford_surfaces(ford):
            meshes.add(name, points, faces)
    bridge_walk_gaps(
        meshes,
        rail_decks,
        rail_approaches,
        surface_routes,
        rail_courses,
        surface_rails,
        walk_meshes,
        (
            *rail_bed_obstacles,
            cuts,
            crossing_cuts,
            junction_area,
            *(roads[name] for name in CARRIAGEWAY_MATERIALS),
        ),
    )
    rail_deck_switches = deck_splits(
        rail_decks,
        rail_courses,
        surface_rails,
        {
            *(axis for axis, _ in rail_approaches),
            *reserved_deck_tracks(
                surface_rails,
                architecture.elevated_rail_forks,
                architecture.viaduct_rail_landings,
            ),
            *rail_head_replacements,
        },
    )
    replaced_tracks = {
        (owner, axis)
        for owner, (bed, _) in rail_deck_switches.items()
        for axis in bed.replaced_tracks
    }
    # Select switches only after every fitted span is in the routing graph.
    journey = getattr(source, "rail_route", None)
    if journey is not None:
        spans = deck_tracks(
            (deck for deck in viaducts if isinstance(deck, Viaduct)),
            rail_decks,
            extent,
            approaches=rail_approaches,
            formations=surface_rails,
            replaced=replaced_tracks,
            forks=architecture.elevated_rail_forks,
            landings=architecture.viaduct_rail_landings,
        )
        _, selected, architecture.rail_tunnels, level_crossings = route_ground_rail(
            [*surface_rails, *rail_deck_switches.values()],
            architecture.rail_tunnels,
            level_crossings,
            spans,
            journey,
        )
        split = len(surface_rails)
        surface_rails = selected[:split]
        rail_deck_switches = dict(
            zip(rail_deck_switches, selected[split:], strict=True)
        )
    crossing_openings = (
        shapely.union_all(
            [tunnel.bore.openings for tunnel in architecture.rail_tunnels]
        )
        if any(tunnel.road_crossing is not None for tunnel in architecture.rail_tunnels)
        else None
    )
    for tunnel in architecture.rail_tunnels:
        if tunnel.gallery_base_m is None:
            draw_rail_tunnel(meshes, tunnel, height, crossing_openings)
        else:
            draw_gallery(meshes, tunnel)
    for span in architecture.viaduct_rail_approaches:
        draw_crossing_approach(meshes, span, extent)
    for deck in offscreen_decks:
        for track in deck.tracks:
            approach = tuple(rail_approaches.get((track, end)) for end in (0, -1))
            if any(approach):
                draw_track_hardware(
                    meshes,
                    track,
                    deck.elevation + BALLAST_DEPTH,
                    approach,
                    (None, None),
                    deck.track_recipe(track),
                    extent,
                    head_replacement=rail_head_replacements.get(track),
                )
    for route in architecture.funiculars:
        draw_funicular(meshes, route, height)
    for access in architecture.viaduct_stairs:
        draw_viaduct_stair(meshes, access, height)
    architecture.rail_deck_hardware = frozenset(
        track for formation, _ in surface_rails for track in formation.deck_hardware
    ).union(replaced_tracks)
    for _, products in surface_rails:
        for name, points, triangles in products:
            meshes.add(name, points, triangles)
    support.rail_walk_contacts = tuple(
        crossing.walk_contact
        for crossing in level_crossings
        if crossing.walk_contact is not None
    ) + tuple(contact for contact, _ in tram_walks)
    if support.rail_walk_contacts:
        support.rail_walk_guides = tuple(
            rail_walk_guides(ground_transport, level_crossings)
        ) + tuple(guide for _, guide in tram_walks)
    for crossing in level_crossings:
        for name, points, triangles in crossing.products:
            if name not in ROUTE_MATERIALS:
                meshes.add(name, points, triangles)
    support.ground_pavement_faces = {
        name: tuple(parts) for name, parts in ground_pavement.items()
    }
    if stair_walls:
        soils = (
            tuple(map(np.asarray, meshes[name]))
            for name in SOIL_MATERIALS
            if name in meshes and len(meshes[name][1])
        )
        walks = (ground_mesh(name) for name in PAVED_WALK_MATERIALS)
        contacts = stair_soil_edges(stair_walls, walks, soils)
        if contacts is not None:
            support.walk_terrain_edges = shapely.union_all(
                [support.walk_terrain_edges, contacts], grid_size=1e-6
            )
    support.grass_bank = draw_bank_cover(meshes, bank_grades, vegetation)
    wall_ground = WallGround(meshes) if track_wall_ground else None
    if support.walk_terrain_edges is not None:
        # The verified walking strip can be narrower than the marked crossing.
        # Where it joins old paving the former soil margin is now an interior seam.
        joined = [floor.footprint for floor, _ in ramps]
        joined.extend(
            item.connected_course.buffer(PASSAGE_WIDTH_M / 2)
            for item in architecture.ground_crosswalks
            if item.connected_course is not None
        )
        if joined:
            support.walk_terrain_edges = trim_walk_terrain_edges(
                support.walk_terrain_edges, joined
            )
    if ramps:
        street_reservations = (
            bodies,
            track_paving,
            reserved_decks,
            extent.boundary,
            openings,
            *structures,
            *(roads[name] for name in CARRIAGEWAY_MATERIALS),
            *(stair.footprint for stair in stairs),
            *(span.footprint for span, _ in surface_rails),
            *(
                area
                for crossing in architecture.ground_crosswalks
                for area in (crossing.footprint, *crossing.landings)
            ),
        )
        walkway_reservations = tuple(
            roads[name] for name in (*PAVED_WALK_MATERIALS, "unpaved path")
        )
        for floor, walls in ramps:
            if not any(
                (abs(edges[..., 2] - levels) >= RETAINING_GUARD_DROP_M).any()
                for edges, levels in walls
            ):
                continue
            guard_window = floor.footprint.buffer(RECESSED_GUARD_REACH_M)
            occupied = shapely.union_all(
                [
                    *(
                        area.intersection(guard_window)
                        for area in street_reservations
                        if area.intersects(guard_window)
                    ),
                    *(
                        area.intersection(guard_window).difference(floor.footprint)
                        for area in walkway_reservations
                        if area.intersects(guard_window)
                    ),
                    *(
                        other.footprint.intersection(guard_window)
                        for other, _ in ramps
                        if other is not floor and other.footprint.intersects(guard_window)
                    ),
                ]
            )
            ports = shapely.union_all((floor.joined_edge, *floor.side_openings))
            walk_guard_sites.append(WalkGuardSite(floor.footprint, ports, occupied, walls))
    walk_decks = {
        id(deck.lower_walk_network): deck
        for deck in architecture.bridge_networks
        if deck.lower_walk_network is not None
    }
    for walk, sections in recessed_wall_sections:
        margin = walk.footprint.buffer(RECESSED_GUARD_REACH_M)
        owner = walk_decks[id(walk)]
        adjacent = [
            deck for deck in viaducts
            if getattr(deck, "lower_walk_network", None) is not walk
        ]
        blocked = shapely.union_all(
            [
                margin.intersection(area)
                for area in (
                    bodies,
                    track_paving,
                    extent.boundary,
                    *deck_ground_reservations,
                    *structures,
                    *roads.values(),
                    *(deck.footprint for deck in adjacent),
                    *(deck.lower_reservation for deck in adjacent
                      if isinstance(deck, (Viaduct, RoadBridge, RoadBridgeNetwork))),
                    *(pier for _, pier in owner.supports),
                    *(part.footprint for part in (
                        *owner.bents, *owner.through_trusses, *owner.ground_seats
                    )),
                )
                if margin.intersects(area)
            ]
        )
        rim_ground = wall_ground or WallGround.cropped(meshes, margin.bounds)
        soffit = owner.soffit_triangles
        lo, hi = np.asarray(margin.bounds).reshape(2, 2)
        xy = soffit[:, :, :2]
        nearby = (xy.max(axis=1) >= lo).all(axis=1) & (xy.min(axis=1) <= hi).all(axis=1)
        ceiling = WallGround.from_triangles(soffit[nearby])
        for tread, crest in sections:
            draw_recessed_walk_guards(
                meshes, tread, crest, walk.footprint, walk.ports, blocked, rim_ground.heights,
                soffit=ceiling.minimum,
            )
    for link in links:
        meshes.add(link.material, link.mesh.vertices, link.mesh.triangles)
        edges, ground_z = link.retaining_sections()
        vertical_faces(meshes, "bridge deck", edges, ground_z)
    for walk in bridge_walks:
        pavement = walk.floor.surface.mesh
        starts = DeckFaces.starts(meshes)
        meshes.add(walk.floor.route.material, pavement.vertices, pavement.triangles)
        DeckFaces.record(
            support.deck_faces, meshes, starts, walk.layer, walk.floor.footprint
        )
    draw_river_landings(meshes, station_decks, ground_stairs)
    draw_stair_risers(meshes, stairs)
    station_stair_ids = {id(stair) for stair in station_stairs}
    stair_guard_site = StairGuardSite(
        tuple(stair for stair in stairs if id(stair) not in station_stair_ids),
        (
            *landings,
            *(apron for apron in aprons if apron.material != "ground"),
            *access_aprons,
            *architecture.surface_platforms,
        ),
        (*passage_ports, *deck_stair_edges),
    )
    draw_stair_guards(
        meshes,
        station_stairs,
        (),
        [
            *deck_stair_edges,
            *(shapely.LineString(stair.ports[0].edge) for stair in station_stairs),
        ],
    )
    banks = np.concatenate(dry_banks) if dry_banks else np.empty((0, 2, 3))
    stations = (
        shapely.MultiPoint(np.unique(banks[..., :2].reshape(-1, 2), axis=0))
        if len(banks)
        else None
    )
    stages = water_stage_contacts(water_plan)
    for body, footprint in water:
        contacts = stages.get(id(body), ())
        rim_stations = stations
        if contacts:
            nodes = shapely.MultiPoint(
                shapely.get_coordinates([rim for _, rim in contacts])
            )
            rim_stations = nodes if stations is None else stations.union(nodes)
        cap = body.mesh(source, footprint, bank_stations=rim_stations)
        meshes.add("water", *cap)
        water_stage_walls(meshes, source, cap, contacts)
    bank_walk_edge = None
    if len(banks):
        crests = shore_walls(meshes, "ground", source, shore, dry_banks=banks)
        if crests:
            walks = bank_walks(roads, crests)
            bank_walk_edge = bank_walk_edges(
                crests, walks, extent.difference(bodies), crossings
            )
    if routes:
        draw_tram_approaches(meshes, routes, junctions, tram)
        tracks = {}
        for crossing, line in routes:
            tracks.setdefault(id(crossing.span), []).append(line)
        crossings = [
            replace(c, tram_courses=tuple(tracks[id(c.span)]))
            if id(c.span) in tracks
            else c
            for c in crossings
        ]
    if graph is not None:
        draw_construction_closures(meshes, graph, source.metric, extent, transport)
    walk_edges = {}
    for link in links:
        if link.span_id is not None:
            walk_edges.setdefault(link.span_id, []).append(link.deck_edge)
    for landing in cycleways:
        walk_edges.setdefault(id(landing.span), []).append(landing.path.joined_edge)
    architecture.surface_rail_corridors = tuple(rail.footprint for rail, _ in surface_rails)
    failure = station.check_halls(hall_paving, stairs[len(elevated_stairs):], meshes)
    if failure is not None:
        return failure
    return GroundContactFit(
        station_earthworks=tuple(station_earthworks),
        ground_stairs=tuple(ground_stairs),
        bridge_walks=bridge_walks,
        building_forms=building_forms,
        architecture=architecture,
        support=support,
        approaches=approaches,
        carried=carried,
        track_paving=track_paving,
        crossings=crossings,
        openings=openings,
        walk_edges=walk_edges,
        wall_ground=wall_ground,
        retained_walk_edges=tuple(
            edge for edge in (stair_walk_edge, bank_walk_edge) if edge is not None
        ),
        walk_guard_sites=tuple(walk_guard_sites),
        stair_guard_site=stair_guard_site,
        rail_decks=rail_decks,
        rail_deck_switches=rail_deck_switches,
        rail_approaches=rail_approaches,
        rail_head_replacements=rail_head_replacements,
        junctions=junctions,
        revised_viaducts=revised_viaducts,
        channel_approaches=channel_approaches,
        water_footprint=bodies,
    )
