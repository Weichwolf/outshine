"""Assemble source geometry in local east/north/up metres for Blender."""

import itertools
from collections import defaultdict
from dataclasses import replace
from functools import cache, partial
from types import SimpleNamespace

import numpy as np
import shapely
from shapely.geometry import box

from outshine.architecture.building_clearances import select_dry_building_lots
from outshine.architecture.building_sites import fit_building_sites, survey_buildings
from outshine.architecture.buildings.attic_rooflights import draw_pitched_surface
from outshine.architecture.buildings.bridge_towers import (
    draw_bridge_tower,
)
from outshine.architecture.buildings.building_envelope import (
    building_neighbours,
)
from outshine.architecture.buildings.building_form import (
    draw_building,
)
from outshine.architecture.buildings.building_foundations import (
    SINK_M,
)
from outshine.architecture.buildings.building_roofs import plan_roofs
from outshine.architecture.buildings.entrance_canopies import (
    draw_entrance_canopy,
    plan_entrance_canopies,
)
from outshine.architecture.buildings.entrances import pave_entrances
from outshine.architecture.buildings.facade_layout import FacadeView
from outshine.architecture.buildings.facade_site import facade_site
from outshine.architecture.buildings.frontage_cache import fitted_frontages
from outshine.architecture.buildings.gable_windows import draw_gable_window
from outshine.architecture.buildings.garage import fit_garage
from outshine.architecture.buildings.hillside import fit_hillside_storeys
from outshine.architecture.buildings.interiors.dining import DiningPendant
from outshine.architecture.buildings.interiors.entrance_lighting import (
    EntranceLightSeat,
    concourse_light_seats,
    install_entrance_luminaires,
)
from outshine.architecture.buildings.interiors.workspaces import TaskLight
from outshine.architecture.buildings.parking_stair_access import (
    draw_parking_stair_access,
    plan_parking_stair_access,
)
from outshine.architecture.buildings.platform_canopies import (
    draw_side_platform_shelters,
)
from outshine.architecture.buildings.platform_passages import draw_platform_passages
from outshine.architecture.buildings.platform_side_stairs import (
    plan_platform_side_stairs,
)
from outshine.architecture.buildings.platform_underpass import (
    CUT_MATERIALS as UNDERPASS_MATERIALS,
)
from outshine.architecture.buildings.platform_underpass import (
    access_track_clearance,
    draw_platform_underpass,
    fit_platform_underpass,
    obstructed_access_heads,
)
from outshine.architecture.buildings.rail_station import (
    MINIMUM_LINTEL,
    plan_station_halls,
)
from outshine.architecture.buildings.roof_edges import draw_gable_overhang
from outshine.architecture.buildings.roof_finish import pitched_finish
from outshine.architecture.buildings.stair_entries import connect_stair_entries
from outshine.architecture.buildings.station_rail_links import (
    draw_station_rail_link,
    plan_station_rail_links,
    station_aisles,
    through_station_hall,
)
from outshine.architecture.buildings.station_tunnel import support_station_tunnels
from outshine.architecture.buildings.stoop_lighting import StoopLuminaire
from outshine.architecture.buildings.structures import suppressed
from outshine.architecture.buildings.walk_shelters import draw_walk_shelters
from outshine.architecture.covered_access import PassagePlan
from outshine.architecture.mounted_indoor_routes import (
    WALK_MATERIALS as INDOOR_WALK_MATERIALS,
)
from outshine.architecture.mounted_indoor_routes import (
    draw_mounted_indoor_routes,
    plan_mounted_indoor_routes,
)
from outshine.architecture.service_access import (
    draw_service_access,
    plan_service_access,
    service_opening_bands,
)
from outshine.architecture.site_plan import ArchitecturePlan
from outshine.architecture.station_access import (
    finish_station_access,
    prepare_station_access,
)
from outshine.architecture.station_enclosures import station_enclosure_aliases
from outshine.architecture.transport.access_selection import select_site_access
from outshine.architecture.transport.bank_drains import drain_bank_bore
from outshine.architecture.transport.boarding_lift_geometry import draw_boarding_lifts
from outshine.architecture.transport.boarding_lifts import plan_boarding_lifts
from outshine.architecture.transport.bridge_caps import (
    LayeredRoadCaps,
    RoadCapJoints,
    road_cut_walls,
)
from outshine.architecture.transport.bridge_passages import CLEARANCE_M
from outshine.architecture.transport.bridgehead_fit import (
    bridgehead_deck_limit,
    draw_bridgehead,
    plan_water_bridgeheads,
)
from outshine.architecture.transport.bridges import (
    draw_water_crossings,
    plan_water_crossings,
    unclaimed_bridge_outline,
)
from outshine.architecture.transport.buried_rail import plan_buried_rails
from outshine.architecture.transport.bus_platforms import plan_bus_platforms
from outshine.architecture.transport.bus_station_access import (
    draw_bus_concourse,
    plan_bus_concourses,
)
from outshine.architecture.transport.bus_station_entry import (
    draw_bus_station_entry,
    plan_bus_station_entry,
)
from outshine.architecture.transport.cable_stayed_bridges import draw_cable_stayed
from outshine.architecture.transport.elevated_rail import (
    draw_elevated_rail,
    rail_guard_openings,
)
from outshine.architecture.transport.fitted_paths import draw_fitted_paths
from outshine.architecture.transport.funicular import (
    funicular_bridge_outline,
    funicular_clearance,
    plan_funiculars,
)
from outshine.architecture.transport.guard_walls import site_wall_probes
from outshine.architecture.transport.lift_footbridge_geometry import (
    draw_station_footbridge,
)
from outshine.architecture.transport.passage_guards import (
    draw_passage_guards,
    draw_platform_opening_guards,
)
from outshine.architecture.transport.passage_pavement import GroundSections
from outshine.architecture.transport.pedestrian_overpasses import (
    DECK_DEPTH_M,
    draw_pedestrian_overpass,
    plan_pedestrian_overpasses,
)
from outshine.architecture.transport.rail_parameters import BALLAST_WIDTH
from outshine.architecture.transport.rail_routes import rail_layer_footprints
from outshine.architecture.transport.rail_tunnels import (
    rail_tunnel_clearance,
)
from outshine.architecture.transport.relative_walk_approaches import relative_walk_layer
from outshine.architecture.transport.road_bridge_networks import (
    draw_road_bridge_network,
    fit_remaining_road_crossings,
    plan_road_bridge_networks,
)
from outshine.architecture.transport.road_bridges import (
    DECK_END_SNAP_M,
    BridgeGround,
    draw_road_bridge,
    plan_road_bridges,
    unjoined_road_deck_ends,
    unresolved_road_crossings,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.route_class import route_class, route_storey
from outshine.architecture.transport.stacked_bridge_approaches import (
    stacked_approach_clearances,
)
from outshine.architecture.transport.stacked_bridge_feeders import (
    draw_water_bridge_feeder,
    fit_stacked_bridges,
)
from outshine.architecture.transport.stair_guards import draw_stair_guards
from outshine.architecture.transport.stairs import ground_flights
from outshine.architecture.transport.station_footbridges import plan_station_footbridges
from outshine.architecture.transport.station_lighting import (
    draw_station_luminaires,
    station_luminaires,
)
from outshine.architecture.transport.subway_corridors import (
    plan_subway_corridors,
    subway_obstructions,
)
from outshine.architecture.transport.suspension_bridges import draw_suspension
from outshine.architecture.transport.tram_tunnels import tram_tunnel_clearance
from outshine.architecture.transport.tunnel_guards import RECESSED_GUARD_REACH_M
from outshine.architecture.transport.viaducts import (
    Viaduct,
    carried_clearance,
    draw_viaduct,
    source_road_decks,
)
from outshine.architecture.transport.walk_wall_guards import (
    draw_retained_walk_guards,
    draw_walk_wall_guards,
)
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import (
    GrowingMeshBuffers,
    MeshBuffers,
    add_polygon_cap,
)
from outshine.geometry.polygons import polygonal_area, polygons
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.forest_roadside import clear_paved_approaches
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    ROAD_WIDTH,
    SOIL_MATERIALS,
    WALK_MATERIALS,
    at_grade_width,
    excavate_soil,
    terrain_triangles,
)
from outshine.terrain.lattice import terrain_grid, terrain_height
from outshine.terrain.support_products import DeckFaces, SuspendedRouteDeck
from outshine.terrain.wall_ground import WallGround
from outshine.vegetation.trough_plants import trough_plants
from outshine.water.water_bed import bed_contact_height
from outshine.water.water_surface import (
    clipped_water,
    water_bodies,
)
from outshine.world.coupled_forks import CoupledForkRepair
from outshine.world.entrance_connections import connect_entrances
from outshine.world.geometry_products import (
    LocalGeometry,
    RejectedBridgeCap,
    RoadBridgeSurface,
    UnfittedRouteSurface,
    ViaductSurface,
)
from outshine.world.ground_contacts import fit_ground_contacts
from outshine.world.ground_deck_repairs import (
    accepts_ground_deck_ramp,
    ground_deck_repairs,
    rejoin_ground_deck_ramps,
)
from outshine.world.layered_path_repairs import (
    accepts_layered_path,
    layered_path_repairs,
)
from outshine.world.parking_drive_repairs import (
    accepts_parking_drive,
    mount_parking_bays,
    parking_drive_repairs,
)
from outshine.world.pavement_grade_surfaces import cut_access_surfaces
from outshine.world.returning_road_repairs import (
    coupled_road_fork_repairs,
    retained_lower_road_benches,
)
from outshine.world.returning_terminal_repairs import returning_terminal_repairs
from outshine.world.road_connection_repairs import (
    accepts_road_connection,
    replaced_bridge_outlines,
)
from outshine.world.road_deck_repairs import (
    accepts_deck_transition,
    motorway_deck_repair,
    publish_deck_transition,
)
from outshine.world.road_fork_repairs import road_fork_repairs
from outshine.world.road_overpass_replacements import road_overpass_replacements
from outshine.world.road_terminal_repairs import (
    road_ground_fork_repairs,
    road_terminal_repairs,
)
from outshine.world.stair_turns import grade_paved_aprons, grade_stair_turns
from outshine.world.station_exits import install_station_exit, install_station_sidewalks
from outshine.world.viaduct_headroom import viaduct_headroom_repairs


def assemble(
    source, radius, viaducts=(), approaches=(), *, road_approach=None, **options
):
    coupled_fork = None
    if road_approach is not None:
        road_approach = road_approach.ready_to_mount()

    def build(arguments, decks=viaducts, ends=approaches):
        if road_approach is not None:
            arguments = road_approach.mount_options(arguments)
        scene = _build_scene(arguments, source, radius, decks, ends)
        if road_approach is not None and not road_approach.accepts(scene, radius):
            return None
        return scene

    def keeps_road_repairs(before, candidate, overpass, transition):
        return (
            (overpass is None or overpass.accepts(candidate))
            and (coupled_fork is None or coupled_fork.keeps_clearance(candidate))
            and (
                transition is None
                or accepts_deck_transition(transition, before, candidate)
            )
            and all(
                accepts_ground_deck_ramp(ramp, before, candidate)
                for ramp in before.architecture.ground_deck_ramps
            )
        )

    def preserve_access_context(before, candidate, overpass, transition):
        architecture = before.architecture
        if not (
            keeps_road_repairs(before, candidate, overpass, transition)
            and all(
                accepts_road_connection(candidate, repair)
                for repair in (
                    *architecture.road_forks,
                    *architecture.road_terminal_connections,
                )
            )
        ):
            return False
        if transition is not None:
            publish_deck_transition(candidate, transition)
        candidate.architecture.ground_deck_ramps = architecture.ground_deck_ramps
        candidate.architecture.road_forks = architecture.road_forks
        candidate.architecture.road_terminal_connections = (
            architecture.road_terminal_connections
        )
        return True

    def fit_access(scene, decks, ends, arguments, *, overpass=None, transition=None):
        if scene is None or "planned_paths" in arguments:
            return scene
        paths = tuple(layered_path_repairs(source, scene, radius))
        if not paths:
            return scene
        candidate = build(arguments | {"planned_paths": paths}, decks, ends)
        if (
            candidate is None
            or not all(accepts_layered_path(candidate, path) for path in paths)
            or not preserve_access_context(scene, candidate, overpass, transition)
        ):
            return scene
        return candidate

    def finish_access(scene, decks, ends, arguments, *, overpass=None, transition=None):
        scene = fit_access(
            scene, decks, ends, arguments, overpass=overpass, transition=transition
        )
        if source is None or scene is None or "planned_parking_drives" in arguments:
            return scene
        paths = scene.architecture.fitted_paths
        repairs = parking_drive_repairs(source, scene, radius)
        for drive in itertools.islice(repairs, 3):
            proposed = arguments | {
                "planned_parking_drives": (drive,),
                "planned_paths": paths,
            }
            candidate = build(proposed, decks, ends)
            if (
                candidate is None
                or not accepts_parking_drive(candidate, drive)
                or not all(accepts_layered_path(candidate, path) for path in paths)
                or not preserve_access_context(scene, candidate, overpass, transition)
            ):
                continue
            mount_parking_bays(candidate, drive)
            return candidate
        return scene

    def finish(scene, decks, ends, arguments):
        nonlocal coupled_fork

        def build_fork(fork):
            revised_decks, revised_ends = decks, ends
            if isinstance(fork, CoupledForkRepair):
                revised_decks = fork.replace_decks(decks)
                if revised_decks is None:
                    return None
                changed = {
                    id(old): new
                    for old, new in zip(decks, revised_decks, strict=True)
                    if old is not new
                }
                revised_ends = tuple(
                    replace(end, span=changed[id(end.span)])
                    if id(end.span) in changed
                    else end
                    for end in ends
                )
                mounted, connections = fork.forks, fork.connections
            else:
                mounted, connections = (
                    (*scene.architecture.road_forks, fork),
                    (*planned, fork.connection),
                )
            proposed = arguments | {"planned_road_connections": connections}
            candidate = build(proposed, revised_decks, revised_ends)
            if (
                candidate is None
                or not all(accepts_road_connection(candidate, item) for item in mounted)
                or not keeps_road_repairs(scene, candidate, accepted, transition)
                or (
                    isinstance(fork, CoupledForkRepair)
                    and not fork.keeps_clearance(candidate)
                )
            ):
                return None
            if transition is not None:
                publish_deck_transition(candidate, transition)
            candidate.architecture.ground_deck_ramps = (
                scene.architecture.ground_deck_ramps
            )
            candidate.architecture.road_forks = mounted
            return candidate, proposed, revised_decks, revised_ends

        planned = arguments["planned_road_connections"]
        repairs = road_fork_repairs(
            source, scene, radius, retained=planned, planning_decks=decks
        )
        for _ in range(2):
            fork = next(repairs, None)
            if fork is None:
                break
            built = build_fork(fork)
            if built is None and isinstance(fork, CoupledForkRepair) and fork.fallback:
                fork = fork.fallback
                built = build_fork(fork)
            if built is None:
                continue
            scene, arguments, decks, ends = built
            planned = arguments["planned_road_connections"]
            if isinstance(fork, CoupledForkRepair):
                coupled_fork = fork
            repairs = road_fork_repairs(
                source,
                scene,
                radius,
                retained=planned,
                allow_coupled=coupled_fork is None,
                planning_decks=decks,
            )
        independent = tuple(road_terminal_repairs(source, scene, radius))
        crossings = tuple(
            road_terminal_repairs(
                source, scene, radius, reserved=independent, crossings_only=True
            )
        )
        terminals = (*independent, *crossings)
        for _ in range(2):
            if not terminals:
                break
            proposed = arguments | {
                "planned_road_connections": (
                    *arguments["planned_road_connections"],
                    *(item.connection for item in terminals),
                )
            }
            candidate = build(proposed, decks, ends)
            if candidate is None:
                break
            valid = tuple(
                item for item in terminals if accepts_road_connection(candidate, item)
            )
            if len(valid) != len(terminals):
                terminals = valid
                continue
            replaced_ground = shapely.union_all(
                [
                    item.cuts
                    for item in valid
                    if item.connection.road.ground_replacements
                ]
            )
            forks = tuple(
                item.with_ground_replaced(replaced_ground)
                for item in scene.architecture.road_forks
            )
            preserves_routes = all(
                accepts_road_connection(candidate, item) for item in forks
            ) and keeps_road_repairs(scene, candidate, accepted, transition)
            if not preserves_routes:
                if not crossings:
                    break
                terminals = independent
                crossings = ()
                continue
            if transition is not None:
                publish_deck_transition(candidate, transition)
            candidate.architecture.ground_deck_ramps = (
                scene.architecture.ground_deck_ramps
            )
            candidate.architecture.road_forks = forks
            candidate.architecture.road_terminal_connections = terminals
            scene, arguments = candidate, proposed
            break
        repairs = returning_terminal_repairs(source, scene, radius)
        for group in itertools.islice(repairs, 2):
            forks = group.revise_repairs(scene.architecture.road_forks)
            mounted = (
                *group.revise_repairs(scene.architecture.road_terminal_connections),
                *group.spans,
            )
            proposed = arguments | {
                "planned_road_connections": (
                    *(
                        group.revise_connection(item)
                        for item in arguments["planned_road_connections"]
                    ),
                    *(item.connection for item in group.spans),
                )
            }
            candidate = build(proposed, decks, ends)
            if (
                candidate is not None
                and all(
                    accepts_road_connection(candidate, item)
                    for item in (*forks, *mounted)
                )
                and keeps_road_repairs(scene, candidate, accepted, transition)
            ):
                if transition is not None:
                    publish_deck_transition(candidate, transition)
                candidate.architecture.ground_deck_ramps = (
                    scene.architecture.ground_deck_ramps
                )
                candidate.architecture.road_forks = forks
                candidate.architecture.road_terminal_connections = mounted
                scene, arguments = candidate, proposed
                break
        for fork in itertools.islice(
            road_ground_fork_repairs(source, scene, radius), 2
        ):
            proposed = arguments | {
                "planned_road_connections": (
                    *arguments["planned_road_connections"],
                    fork.connection,
                )
            }
            candidate = build(proposed, decks, ends)
            forks = tuple(
                item.with_ground_replaced(fork.cuts)
                for item in scene.architecture.road_forks
            )
            terminals = tuple(
                item.with_ground_replaced(fork.cuts)
                for item in scene.architecture.road_terminal_connections
            )
            if (
                candidate is not None
                and all(
                    accepts_road_connection(candidate, item)
                    for item in (*forks, *terminals, fork)
                )
                and keeps_road_repairs(scene, candidate, accepted, transition)
            ):
                if transition is not None:
                    publish_deck_transition(candidate, transition)
                candidate.architecture.ground_deck_ramps = (
                    scene.architecture.ground_deck_ramps
                )
                candidate.architecture.road_forks = (*forks, fork)
                candidate.architecture.road_terminal_connections = terminals
                scene, arguments = candidate, proposed
                break
        if source is not None and decks:
            repairs = viaduct_headroom_repairs(
                source, scene, decks, ends, arguments["planned_road_connections"]
            )
            for repair in itertools.islice(repairs, 2):
                revised_decks, revised_ends = repair.apply(decks, ends)
                candidate = build(arguments, revised_decks, revised_ends)
                if (
                    candidate is not None
                    and repair.accepts(candidate)
                    and preserve_access_context(scene, candidate, accepted, transition)
                ):
                    scene, decks, ends = candidate, revised_decks, revised_ends
                    break
        scene = finish_access(
            scene, decks, ends, arguments, overpass=accepted, transition=transition
        )
        if scene is not None and accepted is not None:
            scene.architecture.overpass_lower_routes = accepted.lower_roads
        return scene

    baseline = build(options)
    if baseline is None and road_approach is not None:
        return assemble(source, radius, viaducts, approaches, **options)
    if baseline is None or "planned_road_connections" in options:
        return finish_access(baseline, viaducts, approaches, options)
    current = baseline
    decks, ends = viaducts, approaches
    prior, coupled = (), ()
    group = next(coupled_road_fork_repairs(source, baseline, radius), None)
    if group is not None:
        updated = group.replace_decks(decks)
        changes = {
            id(old): new
            for old, new in zip(decks, updated, strict=True)
            if old is not new
        }
        updated_ends = tuple(
            replace(end, span=changes[id(end.span)]) if id(end.span) in changes else end
            for end in ends
        )
        connections = tuple(item.connection for item in group.spans)
        grading = retained_lower_road_benches(baseline, group.spans)
        grading_options = {"retained_road_benches": grading} if grading else {}
        candidate = build(
            options | grading_options | {"planned_road_connections": connections},
            updated,
            updated_ends,
        )
        if candidate is not None and all(
            accepts_road_connection(candidate, item) for item in group.spans
        ):
            current, decks, ends = candidate, updated, updated_ends
            prior, coupled = connections, group.spans
            options |= grading_options
            current.architecture.road_forks = coupled

    def retains_coupled(scene):
        if not all(accepts_road_connection(scene, item) for item in coupled):
            return False
        if coupled:
            scene.architecture.road_forks = coupled
        return True

    accepted = None
    replacement = next(road_overpass_replacements(source, current, decks, radius), None)
    if replacement is not None:
        draft = build(
            options | {"planned_road_connections": (*prior, replacement.connection)},
            decks,
            ends,
        )
        if (
            draft is not None
            and (replacement := replacement.rejoin(current, draft)) is not None
        ):
            connections = (*prior, replacement.connection)
            fitted = build(
                options | {"planned_road_connections": connections}, decks, ends
            )
            if (
                fitted is not None
                and replacement.accepts(fitted)
                and retains_coupled(fitted)
            ):
                current = fitted
                accepted = replacement
                prior = connections

    transition = None
    repair = motorway_deck_repair(source, current, decks, ends, radius)
    if repair is not None:
        candidate, revised_approaches = repair
        revised_decks = candidate.replace_decks(decks)
        connections = (*prior, candidate.connection)
        fitted = build(
            options | {"planned_road_connections": connections},
            revised_decks,
            revised_approaches,
        )
        if (
            fitted is not None
            and accepts_deck_transition(candidate, current, fitted)
            and (accepted is None or accepted.accepts(fitted))
            and retains_coupled(fitted)
        ):
            current, transition = fitted, candidate
            decks, ends, prior = revised_decks, revised_approaches, connections
            publish_deck_transition(current, transition)
    drafts, revised_decks = ground_deck_repairs(source, current, decks, ends, radius)
    road_options = options | {"planned_road_connections": prior}
    if not drafts:
        return finish(current, decks, ends, road_options)
    revised = {id(old): new for old, new in zip(decks, revised_decks, strict=True)}
    revised_approaches = tuple(
        replace(end, span=revised[id(end.span)]) if id(end.span) in revised else end
        for end in ends
    )

    def ramp_options(ramps):
        return options | {
            "planned_road_connections": (
                *prior,
                *(ramp.connection for ramp in ramps),
            ),
            "planned_ground_roads": tuple(
                (ramp.starter, ramp.ground_tags) for ramp in ramps
            ),
        }

    draft = build(
        ramp_options(tuple(item.ramp for item in drafts)),
        revised_decks,
        revised_approaches,
    )
    if draft is None or not (ramps := rejoin_ground_deck_ramps(drafts, draft)):
        return finish(current, decks, ends, road_options)
    selected = ramp_options(ramps)
    fitted = build(selected, revised_decks, revised_approaches)
    if (
        fitted is not None
        and all(accepts_ground_deck_ramp(ramp, current, fitted) for ramp in ramps)
        and (accepted is None or accepted.accepts(fitted))
        and (transition is None or accepts_deck_transition(transition, current, fitted))
        and retains_coupled(fitted)
    ):
        if transition is not None:
            publish_deck_transition(fitted, transition)
        fitted.architecture.ground_deck_ramps = ramps
        return finish(fitted, revised_decks, revised_approaches, selected)
    return finish(current, decks, ends, road_options)


def rehearse_hall(source, radius, viaducts=(), approaches=(), *, select, **options):
    """Draw a private station alternative through packing, before live repairs."""
    if not callable(select):
        raise TypeError("A hall route selector is required")
    return _build_scene(options, source, radius, viaducts, approaches, select)


def _build_scene(options, *inputs):
    scene = _assemble(*inputs, **options)
    if scene is None and options.get("try_platform_access", True):
        scene = _assemble(*inputs, **(options | {"try_platform_access": False}))
    return scene


def _assemble(
    source,
    radius,
    viaducts=(),
    approaches=(),
    select_hall=None,
    /,
    *,
    crossings=None,
    water_plan=None,
    planned_road_tunnels=(),
    planned_road_connections=(),
    retained_road_benches=(),
    planned_parking_drives=(),
    planned_ground_roads=(),
    planned_paths=(),
    facade_view=None,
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
    try_platform_access=True,
):
    facade_view = facade_view or FacadeView()
    meshes = GrowingMeshBuffers()
    architecture = ArchitecturePlan(
        fitted_paths=tuple(planned_paths), parking_drives=tuple(planned_parking_drives)
    )
    extent = box(-radius, -radius, radius, radius)
    surface = getattr(source, "road_terrain", None)
    ground = surface.grid(radius) if surface is not None else None
    vertices, quads = ground if ground is not None else terrain_grid(source, radius)
    if water_plan is None:
        water_plan = water_bodies(
            source.features,
            extent,
            vertices[:, :2],
            source.height,
            getattr(source, "covered_height", None),
            source=source,
            coarse_height=getattr(source, "coarse_height", None),
        )
    water_plan = tuple(water_plan)
    pending_approaches = tuple(body for body in water_plan if body.pending_culvert)
    water_plan = tuple(body for body in water_plan if not body.pending_culvert)
    water = tuple(clipped_water(water_plan, extent))
    bodies = shapely.union_all([footprint for _, footprint in water])
    bridge_height = getattr(source, "covered_height", source.height)
    building_observations = getattr(source, "building_observations", None)
    transport = [(g, p) for layer, g, p in source.features if layer == "transportation"]
    transport.extend(planned_ground_roads)
    building_survey = survey_buildings(
        source.features,
        getattr(source, "surface_rail_lines", None),
        transport=transport,
        extent=extent,
        observations=building_observations(extent) if building_observations else None,
    )

    lots, shore_adjustments = select_dry_building_lots(
        source,
        building_survey.footprints,
        water_plan,
        bridge_height,
        [deck.footprint for deck in viaducts],
    )
    building_survey = replace(building_survey, footprints=lots)
    built_sites = tuple(
        area
        for area, tags in lots
        if tags.get("render_height", 0) > 0 and not suppressed(tags)
    )
    architecture.access_omissions = select_site_access(
        transport,
        [
            *built_sites,
            *(area for layer, area, _ in source.features if layer == "poi"),
            *(deck.footprint for deck in viaducts),
        ],
        shapely.Point(0, 0).buffer(radius),
    )
    architecture.funiculars = plan_funiculars(source, extent, vertices, quads)
    funicular_outlines = set()
    if architecture.funiculars:
        funicular_outlines = {
            (deck.outline_layer, deck.footprint)
            for deck in viaducts
            if isinstance(deck, Viaduct)
            and not (deck.carriageways or deck.walks)
            and funicular_bridge_outline(deck, architecture.funiculars)
        }
        viaducts = tuple(
            deck
            for deck in viaducts
            if (deck.outline_layer, deck.footprint) not in funicular_outlines
        )
    if crossings is None:
        span_water = shapely.union_all([body.footprint for body, _ in water])
        crossings = list(
            plan_water_crossings(
                source.features,
                extent,
                span_water,
                bridge_height,
                profiles=getattr(source, "water_bridge_profiles", None),
                bank_context=lambda: getattr(source, "viaduct_context", ()),
                tram_context=lambda: getattr(source, "tram_bridge_context", ()),
            )
        )
    stacked = [
        deck
        for deck in viaducts
        if isinstance(deck, Viaduct) and deck.stack_spacing is not None
    ]
    if stacked:
        viaducts = fit_stacked_bridges(source, viaducts, vertices, quads)
        crossings = [
            crossing
            for crossing in crossings
            if not any(
                crossing.layer == deck.outline_layer
                and crossing.footprint.intersection(deck.footprint).area
                >= 0.8 * crossing.footprint.area
                for deck in stacked
            )
        ]
    crossing_space = shapely.union_all(
        [deck.footprint for deck in (*crossings, *stacked)]
    )
    deck_limits = {}
    deck_contacts = {}
    cantilever_banks = {}
    bridgehead_claims = {}
    bridgeheads = []
    occupied_heads = shapely.Polygon()
    for crossing in crossings:
        heads = plan_water_bridgeheads(source, vertices, quads, crossing)
        if not heads:
            continue
        area = shapely.union_all([head.cut.footprint for head in heads])
        if (
            sum(head.cut.footprint.area for head in heads) - area.area > 1e-6
            or occupied_heads.intersection(area).area > 1e-6
        ):
            continue
        occupied_heads = occupied_heads.union(area)
        deck_limits[crossing.outline_id] = bridgehead_deck_limit(crossing)
        deck_contacts[crossing.outline_id] = (
            *(head.roads[0].anchors[-1] for head in heads),
            *(walk.deck_edge for head in heads for walk in head.walks),
        )
        cantilever_banks[crossing.outline_id] = tuple(
            head.cantilever_bank for head in heads if head.cantilever_bank is not None
        )
        bridgehead_claims.setdefault(crossing.layer, []).extend(
            (crossing.footprint, *(head.upper_pavement for head in heads))
        )
        bridgeheads.extend(heads)
    architecture.water_bridgeheads = tuple(bridgeheads)
    planned_decks = []
    planned_pavement = defaultdict(shapely.Polygon)
    planned_openings = defaultdict(list)
    replaced_source_sections = defaultdict(list)
    connections = (
        *planned_road_connections,
        *(drive.connection for drive in planned_parking_drives),
    )
    for connection in connections:
        parents = []
        for contact in connection.contacts:
            matches = [deck for deck in viaducts if contact.matches_deck(deck)]
            if len(matches) != 1:
                break
            parents.append((matches[0], contact))
        else:
            planned_decks.append(connection.road)
            for way, layer, section in connection.replaced_source_sections:
                replaced_source_sections[way, layer].append(section)
            for deck, contact in parents:
                key = id(deck)
                planned_pavement[key] = planned_pavement[key].union(contact.pavement)
                planned_openings[key].append(contact.edge)
    planned_space = shapely.union_all([deck.footprint for deck in planned_decks])
    replaced_source_sections = {
        key: shapely.union_all(parts).buffer(DECK_END_SNAP_M)
        for key, parts in replaced_source_sections.items()
    }
    planned_path_limits = {
        id(deck.footprint): polygonal_area(deck.lower_reservation)
        for deck in planned_decks
    }
    planned_path_exclusions = shapely.union_all(list(planned_path_limits.values()))
    architecture.bridge_networks = (
        *planned_decks,
        *plan_road_bridge_networks(
            source,
            vertices,
            quads,
            viaducts,
            water_plan,
            crossing_space.union(planned_space),
            extent=extent,
            building_sites=built_sites,
        ),
    )
    replaced = {
        (deck.outline_layer, deck.outline)
        for deck in architecture.bridge_networks
        if deck.outline is not None
    }
    elevated = (*viaducts, *architecture.bridge_networks)
    viaducts = tuple(
        deck
        for deck in viaducts
        if (deck.outline_layer, deck.footprint) not in replaced
    )
    planar_decks = tuple(deck for deck in viaducts if isinstance(deck, Viaduct))
    bridge_obstacles = bodies.union(crossing_space)
    architecture.road_bridges = plan_road_bridges(
        source,
        vertices,
        quads,
        bridge_obstacles,
        {way for deck in elevated for way in deck.carriageways},
        decks=(*planar_decks, *architecture.bridge_networks),
    )
    bridges_fitted = (*elevated, *architecture.road_bridges)
    architecture.bridge_networks += fit_remaining_road_crossings(
        source,
        vertices,
        quads,
        extent,
        shapely.union_all(
            [
                bodies,
                crossing_space,
                *built_sites,
                *(deck.footprint for deck in bridges_fitted),
            ]
        ),
        {way for deck in bridges_fitted for way in deck.carriageways},
    )
    retained_bridges = (
        *viaducts,
        *architecture.bridge_networks,
        *architecture.road_bridges,
    )
    architecture.road_bridges += plan_road_bridges(
        source,
        vertices,
        quads,
        bridge_obstacles,
        {way for deck in retained_bridges for way in deck.carriageways},
        decks=retained_bridges,
        extended_approaches=True,
    )
    access_heads = ()
    if try_platform_access and not getattr(source, "buried_rails", ()):
        access_heads = obstructed_access_heads(
            source.features,
            building_survey.footprints,
            getattr(source, "surface_rail_lines", None),
            extent,
        )
    if access_heads:
        proposed_footprints = {head.footprint for head in access_heads}
        building_survey = replace(
            building_survey,
            footprints=tuple(
                (area, tags)
                for area, tags in building_survey.footprints
                if area not in proposed_footprints
            ),
        )
    architecture.pedestrian_overpasses = plan_pedestrian_overpasses(
        source,
        extent,
        vertices,
        quads,
        [
            bodies,
            crossing_space,
            *building_survey.geometries,
            *(
                deck.footprint
                for deck in (
                    *viaducts,
                    *architecture.road_bridges,
                    *architecture.bridge_networks,
                )
            ),
        ],
    )
    grade = partial(terrain_height, vertices)

    @cache
    def station_ground():
        return BridgeGround(source, vertices, quads)

    carried_stairs = {
        axis for deck in architecture.pedestrian_overpasses for axis in deck.flights
    }
    flights = tuple(ground_flights(source.features, extent, grade, carried_stairs))
    sites = fit_building_sites(
        building_survey,
        source,
        extent,
        planar_decks,
        transport,
        bridge_height,
        grade,
        lambda: GroundSections(vertices, quads, grade, ()),
        lambda area: station_ground().maximum(area),
        water=water_plan,
        foundation_height=getattr(surface, "ground_height", None),
        ground_bounds=lambda area: station_ground().elevation_range(area),
        road_decks=(
            *planar_decks,
            *architecture.road_bridges,
            *architecture.bridge_networks,
        ),
        bridgeheads=architecture.water_bridgeheads,
        wet_footprint=bodies,
        flights=flights,
    )
    architecture.building_adjustments = (*shore_adjustments, *sites.adjustments)
    architecture.building_footprints = sites.structures
    architecture.building_footprint_aliases = sites.footprint_aliases
    architecture.building_footprint_omissions = building_survey.omissions
    form_tags = sites.form_tags
    foundations = sites.foundations
    towers = sites.towers
    replaced_walks = sites.replaced_walks
    surface_stations = sites.surface_stations
    fitted = fit_ground_contacts(
        meshes,
        source,
        extent,
        bodies,
        vertices,
        quads,
        approaches,
        crossings,
        architecture=architecture,
        planned_ground_roads=(*planned_ground_roads, *sites.vehicle_aprons),
        retained_road_benches=retained_road_benches,
        terrain_lattice=vertices if ground is not None else None,
        planned_road_tunnels=planned_road_tunnels,
        water=water,
        water_plan=water_plan,
        pending_approaches=pending_approaches,
        deck_limits=deck_limits,
        foundations=foundations,
        passage_plan=PassagePlan.from_sites(sites),
        flights=flights,
        track_wall_ground=sites.has_buildings,
        structures=sites.structures,
        surface_stations=surface_stations,
        surface_rail_routes=sites.surface_rail_routes,
        platform_canopies=building_survey.canopies,
        rail_enclosures={
            form.polygon: form.top
            for form, tags in zip(sites.forms, form_tags, strict=True)
            if form.foundation is not None
            and form.station is None
            and all(p.at_ground for p in form.passages)
            and tags.get("roof:shape", tags.get("roof_shape")) in (None, "flat")
        },
        viaducts=(*viaducts, *architecture.road_bridges, *architecture.bridge_networks),
        blend_mineral_trails=blend_mineral_trails,
        blend_open_trails=blend_open_trails,
        blend_dune_trails=blend_dune_trails,
        native_dirt=native_dirt,
        native_trails=native_trails,
        dryland_tracks=dryland_tracks,
        mineral_roadside=mineral_roadside,
        trail_track_observations=trail_track_observations,
        sand_area=sand_area,
        salt_area=salt_area,
        substrate_breaks=substrate_breaks,
        woodland_prior=woodland_prior,
        woodland_openings=woodland_openings,
    )
    bridge_walks, forms = fitted.bridge_walks, list(fitted.building_forms)
    architecture, support = fitted.architecture, fitted.support
    water_plan += fitted.channel_approaches
    bodies = fitted.water_footprint
    crossings = fitted.crossings
    original_viaducts = viaducts
    viaducts = tuple(
        fitted.revised_viaducts.get(id(deck), deck) for deck in original_viaducts
    )
    architecture.viaducts = viaducts

    road_links, link_pavement = architecture.deck_landings
    for parent, added in planned_pavement.items():
        link_pavement[parent] = link_pavement.get(parent, shapely.Polygon()).union(
            added
        )
    architecture.bridge_networks += road_links
    if surface_stations:
        forms = [
            replace(
                form,
                station=hall,
                top=max(
                    form.top, (hall.upper_ceiling or hall.ceiling) + MINIMUM_LINTEL
                ),
            )
            if (hall := surface_stations.get(form.polygon)) is not None
            else form
            for form in forms
        ]
    if not fitted.track_paving.is_empty:
        crossings = [
            replace(
                c,
                pavement=c.pavement.union(
                    fitted.track_paving.intersection(c.footprint)
                ),
            )
            for c in crossings
        ]
    shapely.prepare(crossing_space)
    crossing_water = shapely.union_all(
        [
            body.footprint
            for body in water_plan
            if crossing_space.intersects(body.footprint)
        ]
    )
    raised_road_start = {
        material: len(meshes.get(material, ((), ()))[1])
        for material in ("road", "unpaved road")
    }
    bridges = draw_water_crossings(
        meshes,
        crossings,
        crossing_water,
        bridge_height,
        fitted.approaches,
        deck_faces=support.deck_faces,
        walk_edges=fitted.walk_edges,
        deck_limits=deck_limits,
        deck_contacts=deck_contacts,
        cantilever_banks=cantilever_banks,
        footing_height=bed_contact_height(
            source, water_plan, crossing_space, bridge_height
        ),
    )
    for head in architecture.water_bridgeheads:
        draw_bridgehead(meshes, head, extent)
    for feeder in architecture.water_bridge_feeders:
        deck_start = DeckFaces.starts(meshes)
        draw_water_bridge_feeder(meshes, feeder, grade, extent)
        DeckFaces.record(
            support.deck_faces, meshes, deck_start, feeder.source_layer, feeder.footprint
        )
        previous = bridges.get(feeder.source_layer, shapely.Polygon())
        bridges[feeder.source_layer] = previous.union(feeder.footprint)
    lower_decks = {
        deck.stack_key: deck
        for deck in viaducts
        if isinstance(deck, Viaduct) and deck.stack_spacing == 0
    }
    bearing_space = shapely.union_all(
        [
            *(deck.footprint for deck in viaducts if deck.steel_truss),
            *(span for deck in viaducts for _, span in deck.stayed_spans),
        ]
    )
    truss_water = shapely.union_all(
        [
            body.footprint
            for body in water_plan
            if bearing_space.intersects(body.footprint)
        ]
    )
    bridge_footing = bed_contact_height(
        source, water_plan, bearing_space, bridge_height
    )
    rail_portals = defaultdict(list)
    for tunnel in architecture.rail_tunnels:
        for deck, opening in tunnel.gallery_portals:
            rail_portals[deck].append(opening)
    for span in architecture.viaduct_rail_approaches:
        rail_portals[span.owner].append(span.deck_opening)
    station_halls, station_tracks = plan_station_halls(
        source.features, fitted.rail_decks, forms, fitted.rail_approaches
    )
    station_links = plan_station_rail_links(
        source,
        extent,
        viaducts,
        fitted.rail_decks,
        [form for form in forms if form.polygon not in station_halls],
        vertices,
        quads,
        bodies,
        {
            *(axis for axis, _ in fitted.rail_approaches),
            *(axis for axis, _ in station_tracks),
            *(axis for _, axis in architecture.rail_deck_hardware),
            *(fork.track for fork in architecture.elevated_rail_forks),
            *(landing.track for landing in architecture.viaduct_rail_landings),
        },
    )
    link_platforms = [
        platform for link in station_links for platform in link.hall.fitted_platforms
    ]
    if link_platforms:
        halls = tuple(
            link.building for link in station_links for _ in link.hall.fitted_platforms
        )
        ground_mesh = LocalGeometry(geometry=meshes, support=support)
        roads = ground_mesh.ground_pavement_mesh(CARRIAGEWAY_MATERIALS)
        blocked = shapely.union_all(
            [
                bodies,
                fitted.track_paving,
                *shapely.polygons(roads.vertices[roads.triangles, :2]),
                *(form.polygon for form in forms if form.polygon not in halls),
                *(
                    deck.footprint
                    for deck in (
                        *station_links,
                        *viaducts,
                        *fitted.rail_decks,
                        *architecture.road_bridges,
                        *architecture.bridge_networks,
                        *architecture.pedestrian_overpasses,
                    )
                ),
                *(access.flight.footprint for access in architecture.viaduct_stairs),
            ]
        )
        architecture.platform_side_stairs = plan_platform_side_stairs(
            link_platforms,
            extent,
            blocked,
            grade,
            ground_mesh.ground_pavement_mesh(WALK_MATERIALS),
            halls=halls,
        )
        if not architecture.platform_side_stairs:
            architecture.unresolved_platform_stairs = tuple(link_platforms)
    platform_stairs = iter(architecture.platform_side_stairs)
    lit_halls = {}
    shared_station_tracks = defaultdict(set)
    for link in station_links:
        openings = link.footprint.buffer(2e-6).union(
            link.rail_space.intersection(link.footprint.buffer(BALLAST_WIDTH))
        )
        for owner, lines in zip(
            (link.approach, link.bridge), zip(*link.tracks), strict=True
        ):
            shared_station_tracks[id(owner)].update(lines)
            rail_portals[id(owner)].append(
                owner.footprint.boundary.intersection(openings)
            )
        starts = DeckFaces.starts(meshes)
        rail_start = {name: starts[name] for name in ("rail ballast", "rail head")}
        stairs = ()
        if architecture.platform_side_stairs:
            stairs = tuple(next(platform_stairs) for _ in link.hall.fitted_platforms)
        if link.building is not None:
            station_halls[link.building] = (
                through_station_hall(link, stairs) if stairs else link.hall
            )
        seats = None
        if link.building is not None and stairs:
            seats = []
            lit_halls[link.building] = (tuple(station_aisles(link.hall, stairs)), seats)
        draw_station_rail_link(meshes, link, grade, stairs=stairs, post_seats=seats)
        for layer, footprint in link.layer_footprints:
            DeckFaces.record(support.deck_faces, meshes, rail_start, layer, footprint)
    if architecture.platform_descents:
        passages = draw_platform_passages(
            meshes,
            architecture.platform_descents,
            architecture.surface_platforms,
            transport,
            extent,
            fit_exit=partial(
                install_station_exit,
                support,
                architecture,
                forms,
                sites.structures,
                source.features,
                bodies,
            ),
        )
        architecture = architecture.with_access(
            replace(architecture.access, platform_passages=passages)
        )
    install_station_sidewalks(
        support,
        architecture,
        forms,
        sites.structures,
        source.features,
        bodies,
        transport,
        meshes,
        extent,
    )
    viaduct_surfaces = []
    boarding = plan_bus_platforms(
        tuple(deck for deck in viaducts if isinstance(deck, Viaduct)),
        source.features,
        lambda: tuple(volume for form in forms for volume in form.volumes(form.top)),
        reserved={
            id(deck): (
                link_pavement.get(id(original)),
                *(
                    path.carrier.pavement
                    for path in architecture.fitted_paths
                    if path.carrier is not None and path.carrier.matches(deck)
                ),
            )
            for original, deck in zip(original_viaducts, viaducts, strict=True)
        },
    )
    architecture.bus_platforms = tuple(
        platform for rows in boarding.values() for platform in rows
    )
    concourses = {
        id(deck): plan_bus_concourses(
            deck,
            boarding[id(deck)],
            source.features,
            source.height,
            support.road_footprint,
            added_pavement=link_pavement.get(id(original)),
        )
        for original, deck in zip(original_viaducts, viaducts, strict=True)
        if len(boarding.get(id(deck), ())) >= 2
    }
    architecture.bus_concourses = tuple(
        item for access in concourses.values() for item in access
    )
    entries, stations = {}, []
    if architecture.bus_concourses:
        ground_mesh = LocalGeometry(geometry=meshes, support=support)
        sidewalk = ground_mesh.ground_pavement_mesh(WALK_MATERIALS)
        road_mesh = ground_mesh.ground_pavement_mesh(CARRIAGEWAY_MATERIALS)
        road = shapely.union_all(
            shapely.polygons(road_mesh.vertices[road_mesh.triangles, :2])
        )
        if len(sidewalk.triangles):
            for deck in viaducts:
                for access in concourses.get(id(deck), ()):
                    entry = plan_bus_station_entry(
                        source.features,
                        deck,
                        access,
                        source.height,
                        sidewalk,
                        road,
                    )
                    if entry is not None:
                        entries[id(access)] = entry
                        stations.append((deck, access, entry))
    architecture.bus_station_entries = tuple(entries.values())
    enclosures = station_enclosure_aliases(forms, form_tags, stations, source.features)
    if enclosures:
        retained = [
            (form, tags)
            for form, tags in zip(forms, form_tags, strict=True)
            if form.polygon not in enclosures
        ]
        forms = [form for form, _ in retained]
        form_tags = tuple(tags for _, tags in retained)
        architecture.building_footprints = tuple(
            footprint
            for footprint in architecture.building_footprints
            if footprint not in enclosures
        )
        architecture.building_footprint_aliases += tuple(enclosures.values())
    bus_lights, boarding_lifts = [], []
    station_buildings = (
        shapely.STRtree([form.polygon for form in forms]) if stations else None
    )
    for original, viaduct in zip(original_viaducts, viaducts, strict=True):
        bus_platforms = boarding.get(id(viaduct), ())
        bus_access = concourses.get(id(viaduct), ())
        station_entries = tuple(
            entries[id(access)] for access in bus_access if id(access) in entries
        )
        station = MeshBuffers() if station_entries else meshes
        lower = lower_decks.get(viaduct.stack_key) if viaduct.stack_spacing else None
        if (
            merge := planned_pavement.get(id(original))
        ) is not None and viaduct.road_paint is not None:
            viaduct = replace(viaduct, road_paint=viaduct.road_paint.difference(merge))
        road_tunnels = tuple(
            item
            for item in (*architecture.deck_road_tunnels, *architecture.deck_road_forks)
            if item.parent == id(original)
        )
        walk_connections = [
            (path.suspended.route.material, path.carrier)
            for path in architecture.fitted_paths
            if path.carrier is not None and path.carrier.matches(viaduct)
        ]
        surface_start = {
            name: len(meshes.get(name, ((), ()))[1])
            for name in ("bridge deck", *raised_road_start)
        }
        deck_start = DeckFaces.starts(meshes)
        draw_viaduct(
            station,
            viaduct,
            source.height,
            fitted.approaches,
            extent=extent,
            lower=lower,
            water=truss_water,
            footing=bridge_footing,
            joined_pavement=link_pavement.get(id(original)),
            joined_walks=(
                *((material, seat.pavement) for material, seat in walk_connections),
                *(
                    ("station terrazzo", path)
                    for access in bus_access
                    for path in access.upper_walks
                ),
            ),
            road_tunnels=road_tunnels,
            guard_openings=(
                *rail_portals.get(id(original), ()),
                *(rail_portals.get(id(viaduct), ()) if viaduct is not original else ()),
                *planned_openings.get(id(original), ()),
                *(seat.opening for _, seat in walk_connections),
                *(mouth for access in bus_access for mouth in access.mouths),
            ),
            shared_rail_tracks=shared_station_tracks.get(id(viaduct), ()),
            ground_minimum=lambda area: (
                architecture.landing_ground or station_ground()
            ).minimum(area),
            rail_landings=(
                entry
                for entry in architecture.viaduct_rail_landings
                if entry.deck is original
            ),
            stairs=(a for a in architecture.viaduct_stairs if a.deck is original),
            bus_platforms=bus_platforms,
            access_openings=shapely.union_all(
                [access.openings for access in bus_access]
            )
            if bus_access
            else None,
            towers=(
                tuple(
                    tower
                    for footprint, tower in towers.items()
                    if viaduct.footprint.covers(footprint)
                )
                if viaduct.stack_spacing
                else ()
            ),
        )
        lit_floors, stair_post_seats = [], []
        for access in bus_access:
            entry = entries.get(id(access))
            draw_bus_concourse(
                station,
                access,
                connections=entry.upper_contacts if entry is not None else (),
                post_seats=stair_post_seats,
            )
            lit_floors.append(access)
            if entry is not None:
                draw_bus_station_entry(station, entry)
                lit_floors.append(entry.floor)
        if station_entries:
            zone = viaduct.footprint.buffer(2.0)
            occupied = shapely.union_all(
                [
                    bodies.intersection(zone),
                    fitted.track_paving.intersection(zone),
                    *station_buildings.geometries[
                        station_buildings.query(zone, "intersects")
                    ],
                ]
            )
            for entry in station_entries:
                lifts = plan_boarding_lifts(
                    viaduct,
                    entry,
                    bus_platforms,
                    source.height,
                    occupied,
                    road,
                    station,
                )
                if lifts and draw_boarding_lifts(station, viaduct, entry, lifts):
                    boarding_lifts.extend(lifts)
                    break
            for material, (vertices, faces) in station.items():
                meshes.add(material, vertices, faces)
        if lit_floors:
            vertices, faces = meshes["bridge deck"]
            structure = np.asarray(vertices)[
                np.asarray(faces[surface_start["bridge deck"] :])
            ]
            lights = station_luminaires(lit_floors, structure, stair_post_seats)
            draw_station_luminaires(meshes, lights)
            bus_lights.extend(lights)
        if viaduct.tracks and any(track.source_parts for track in viaduct.tracks):
            rail_start = {
                name: deck_start.pop(name) for name in ("rail ballast", "rail head")
            }
            parts = (
                part
                for track in viaduct.tracks
                for part in track.source_parts or ((track.axis, viaduct.outline_layer),)
            )
            for layer, bed in rail_layer_footprints(parts):
                DeckFaces.record(
                    support.deck_faces,
                    meshes,
                    rail_start,
                    layer,
                    viaduct.footprint.intersection(bed),
                )
        if viaduct.carriageway_layer != viaduct.outline_layer:
            DeckFaces.record(
                support.deck_faces,
                meshes,
                {name: deck_start.pop(name) for name in raised_road_start},
                viaduct.carriageway_layer,
                viaduct.footprint,
            )
        DeckFaces.record(
            support.deck_faces, meshes, deck_start, viaduct.outline_layer, viaduct.footprint
        )
        viaduct_surfaces.append(
            ViaductSurface(
                viaduct,
                {
                    name: slice(start, len(meshes.get(name, ((), ()))[1]))
                    for name, start in surface_start.items()
                },
            )
        )
        draw_suspension(
            meshes, viaduct, source, extent, carried_clearance(viaduct.tracks)
        )
        if lower is not None and viaduct.stayed_spans:
            draw_cable_stayed(meshes, viaduct, lower, extent, source, bridge_footing)
    architecture.bus_station_luminaires = tuple(bus_lights)
    architecture.boarding_lifts = tuple(boarding_lifts)
    for deck in architecture.road_bridges:
        deck_start = DeckFaces.starts(meshes)
        draw_road_bridge(meshes, deck, grade, extent)
        DeckFaces.record(
            support.deck_faces, meshes, deck_start, deck.outline_layer, deck.footprint
        )
    road_bridge_surfaces = []
    if architecture.bridge_networks:
        network_space = shapely.union_all(
            [deck.footprint for deck in architecture.bridge_networks]
        )
        network_bodies = [
            body for body in water_plan if network_space.intersects(body.footprint)
        ]
        network_water = shapely.union_all([body.footprint for body in network_bodies])
        network_bed = bed_contact_height(
            source, water_plan, network_space, bridge_height
        )
        for deck in architecture.bridge_networks:
            starts = {
                name: len(meshes.get(name, ((), ()))[1])
                for name in ("bridge deck", *raised_road_start)
            }
            deck_start = DeckFaces.starts(meshes)
            piers = draw_road_bridge_network(
                meshes,
                deck,
                grade,
                source.height,
                extent,
                water=network_water,
                footing_height=network_bed,
            )
            DeckFaces.record(
                support.deck_faces, meshes, deck_start, deck.outline_layer, deck.footprint
            )
            road_bridge_surfaces.append(
                RoadBridgeSurface(
                    deck,
                    {
                        name: slice(start, len(meshes.get(name, ((), ()))[1]))
                        for name, start in starts.items()
                    },
                    piers,
                )
            )
    support.suspended_route_decks = tuple(
        SuspendedRouteDeck(
            deck.material,
            draw_pedestrian_overpass(
                meshes,
                deck,
                grade
                if deck.river_outline is None
                else bed_contact_height(source, water_plan, deck.footprint, grade),
            ),
            deck.footprint,
            deck.elevation - DECK_DEPTH_M,
            (
                deck.lower_routes.intersection(deck.footprint),
                *(pier for _, pier in deck.supports),
            ),
        )
        for deck in architecture.pedestrian_overpasses
    )
    for deck, surface in zip(
        architecture.pedestrian_overpasses, support.suspended_route_decks, strict=True
    ):
        support.deck_faces.append(
            DeckFaces(deck.layer, surface.footprint, {surface.material: surface.faces})
        )
    support.raised_pavement_faces = {
        material: slice(start, stop)
        for material, start in raised_road_start.items()
        if (stop := len(meshes.get(material, ((), ()))[1])) > start
    }
    bank_ground = (
        WallGround.from_triangles(
            np.concatenate(
                [j.mesh.vertices[j.mesh.triangles] for j in fitted.junctions]
            )
        )
        if fitted.junctions and foundations
        else None
    )
    if bank_ground is not None:
        for i, form in enumerate(forms):
            foundation = form.foundation
            if foundation is not None:
                bed = bank_ground.minimum(form.polygon.boundary)
                if bed < foundation.sole_m:
                    forms[i] = replace(
                        form, foundation=replace(foundation, sole_m=bed - SINK_M)
                    )
    if station_halls:
        forms = [
            replace(form, station=station_halls[form.polygon])
            if form.station is None and form.polygon in station_halls
            else form
            for form in forms
        ]
    rail_corridors = shapely.STRtree(architecture.surface_rail_corridors)
    rail_tracks_by_layer = defaultdict(list)
    for deck in fitted.rail_decks:
        deck_start = DeckFaces.starts(meshes)
        draw_elevated_rail(
            meshes,
            deck,
            grade,
            fitted.rail_approaches,
            station_tracks,
            architecture.rail_deck_hardware.union(
                (id(deck), axis) for axis in shared_station_tracks.get(id(deck), ())
            ),
            deck_switch=fitted.rail_deck_switches.get(id(deck)),
            guard_openings=(
                *rail_portals.get(id(deck), ()),
                *rail_guard_openings(deck, rail_corridors),
            ),
            extent=extent,
            head_replacements=fitted.rail_head_replacements,
            shared_station_tracks=shared_station_tracks.get(id(deck), ()),
            forks=tuple(
                fork for fork in architecture.elevated_rail_forks if fork.deck is deck
            ),
        )
        for layer, footprint in deck.layer_footprints:
            DeckFaces.record(
                support.deck_faces, meshes, deck_start, layer, footprint
            )
            bridges[layer] = footprint.union(bridges.get(layer, shapely.Polygon()))
            rail_tracks_by_layer[layer].extend(shapely.intersection(deck.tracks, footprint))
    built_rail_tracks = {
        layer: shapely.STRtree(tracks) for layer, tracks in rail_tracks_by_layer.items()
    }
    footprints = [form.polygon for form in forms]
    if architecture.bus_station_entries and len(road_mesh.triangles):
        solids = tuple(
            Mesh(np.asarray(v), np.asarray(f))
            for material in (
                "bridge deck",
                "bridge metal",
                "painted iron",
                "painted bridge steel",
            )
            for v, f in (meshes.get(material, ((), ())),)
            if len(f)
        )
        architecture.station_footbridges = plan_station_footbridges(
            architecture.bus_station_entries,
            source.features,
            road_mesh,
            sidewalk,
            extent,
            shapely.union_all([bodies, fitted.track_paving, *footprints, *enclosures]),
            solids,
            source.height,
        )
    if architecture.station_footbridges:
        earthworks = shapely.union_all(
            [bridge.earthworks for bridge in architecture.station_footbridges]
        )
        excavate_soil(meshes, earthworks)
        support.transport_openings = shapely.union_all(
            [support.transport_openings, earthworks]
        )
        for bridge in architecture.station_footbridges:
            deck_start = DeckFaces.starts(meshes)
            draw_station_footbridge(meshes, bridge)
            DeckFaces.record(
                support.deck_faces, meshes, deck_start, bridge.source_layer, bridge.footprint
            )
    rail_enclosures = dict.fromkeys(
        (
            footprint
            for tunnel in architecture.rail_tunnels
            for footprint in tunnel.enclosures
        ),
        "crossing",
    ) | dict.fromkeys(
        (
            footprint
            for tunnel in architecture.rail_tunnels
            for footprint in tunnel.portal_enclosures
        ),
        "portal",
    )
    eaves, roofs = plan_roofs(
        footprints,
        [form.bottom for form in forms],
        [form.top for form in forms],
        form_tags,
        np.array(
            [
                form.foundation is not None
                and not form.passages
                and form.station is None
                and form.polygon not in rail_enclosures
                for form in forms
            ]
        ),
    )
    building_meshes = meshes
    clearances = list(stacked_approach_clearances(viaducts)) if forms else []
    clearances.extend(access.clearances() for access in architecture.bus_concourses)
    clearances.extend(
        cut for entry in architecture.bus_station_entries for cut in entry.clearances()
    )
    architecture.service_access = plan_service_access(
        source,
        extent,
        transport,
        forms,
        rail_enclosures,
        {
            way
            for deck in (
                *viaducts,
                *architecture.road_bridges,
                *architecture.bridge_networks,
            )
            for way in deck.carriageways
        },
        meshes,
        support.road_footprint,
        [
            bodies,
            fitted.track_paving,
            fitted.openings,
            *bridges.values(),
            *building_survey.geometries,
            *(bridge.earthworks for bridge in architecture.station_footbridges),
        ],
    )
    wall_ground = fitted.wall_ground
    relocated = {id(plan.original) for plan in architecture.service_access}
    building_service = defaultdict(list)
    if relocated:
        draw_service_access(meshes, architecture.service_access)
        support.road_footprint = shapely.union_all(
            [
                support.road_footprint,
                *(plan.approach for plan in architecture.service_access),
            ]
        )
        wall_ground = WallGround(meshes)
        clearances.extend(plan.opening() for plan in architecture.service_access)
        for plan in architecture.service_access:
            building_service[plan.building].append(plan)
    architecture.indoor_routes = plan_mounted_indoor_routes(
        meshes, source, extent, forms
    )
    mounted_clearances = tuple(
        cut for route in architecture.indoor_routes for cut in route.clearances()
    )
    ground_geometry = LocalGeometry(geometry=meshes, support=fitted.support)
    architecture.parking_stair_access = plan_parking_stair_access(
        source.features,
        extent,
        forms,
        ground_geometry,
        wall_ground,
        bodies,
        (
            *architecture.surface_rail_corridors,
            *(area for cut in mounted_clearances for area in cut.index.geometries),
        ),
    )
    parking_levels = []
    for plan in architecture.parking_stair_access:
        drives = tuple(drive for drive in planned_parking_drives if drive.serves(plan))
        circulation = next(
            (drive.circulation for drive in drives if drive.circulation is not None),
            None,
        )
        if drives:
            plan = plan.light_drive_entries(
                (drive.opening for drive in drives),
                circuit=circulation.circuit if circulation is not None else None,
            )
        parking_levels.append((plan, drives, circulation))
    architecture.parking_stair_access = tuple(plan for plan, _, _ in parking_levels)
    indoor_clearances = (
        *mounted_clearances,
        *(cut for passage in architecture.platform_passages for cut in passage.cuts),
        *(plan.clearance() for plan in architecture.parking_stair_access),
        *(drive.clearance() for drive in planned_parking_drives),
    )
    clearances.extend(indoor_clearances)
    if forms and (
        architecture.rail_tunnels
        or architecture.tram_tunnels
        or architecture.funiculars
        or clearances
    ):
        if architecture.rail_tunnels:
            clearances.append(rail_tunnel_clearance(architecture.rail_tunnels))
        if architecture.tram_tunnels:
            clearances.append(tram_tunnel_clearance(architecture.tram_tunnels))
        if architecture.funiculars:
            clearances.append(funicular_clearance(architecture.funiculars))

        def add(material, vertices, faces):
            for clearance in clearances:
                vertices, faces = clearance.subtract(vertices, faces)
            if len(faces):
                meshes.add(material, vertices, faces)

        building_meshes = SimpleNamespace(add=add)
    for index, roof in roofs:
        outline = roof.overhang.footprint if roof.overhang else forms[index].polygon
        finish = pitched_finish(form_tags[index], outline, source)
        skirts = (
            draw_gable_overhang(
                building_meshes, roof.overhang, facade_view, finish.field
            )
            if roof.overhang is not None
            else ()
        )
        draw_pitched_surface(
            building_meshes, roof, form_tags[index], facade_view, skirts, finish=finish
        )
        if len(roof.ends):
            building_meshes.add(
                forms[index].wall, roof.ends, np.arange(len(roof.ends)).reshape(-1, 3)
            )
        for window in roof.windows:
            draw_gable_window(building_meshes, window, roof.eave, facade_view)
    pavement = {
        material: ground_geometry.ground_pavement(material)
        for material in (*WALK_MATERIALS, *CARRIAGEWAY_MATERIALS)
    }
    envelope_forms = [
        replace(
            form,
            garage=fit_garage(
                form, pavement["road"], (pavement[k] for k in WALK_MATERIALS)
            ),
        )
        if form.drive and form.polygon not in rail_enclosures
        else form
        for form in forms
    ]
    forms = [
        fit_hillside_storeys(form, wall_ground)
        if form.polygon not in rail_enclosures and form.polygon not in building_service
        else form
        for form in envelope_forms
    ]
    station_trials = prepare_station_access(
        architecture.access, forms, transport, extent, rail_corridors,
        earthworks=fitted.station_earthworks,
        pavement=tuple(pavement[name] for name in WALK_MATERIALS),
    )
    draft = None
    if select_hall is not None:
        draft = station_trials.draft(select_hall(station_trials.plans))
        envelope_forms = forms = draft.forms
    neighbours = building_neighbours(
        footprints,
        [form.volumes(eave) for form, eave in zip(envelope_forms, eaves, strict=True)],
    )
    fronts = fitted_frontages(
        forms, neighbours, source.features, bodies, meshes, pavement, wall_ground,
        cache=getattr(source, "partition_cache", None),
    )
    for index, footprint in enumerate(footprints):
        front = fronts.get(index)
        if footprint in rail_enclosures or (
            front is not None
            and any(
                front.approach.intersects(plan.approach)
                for plan in building_service.get(footprint, ())
            )
        ):
            fronts.pop(index, None)
    connect_stair_entries(
        meshes,
        architecture.stair_bank_landings,
        forms,
        eaves,
        neighbours,
        form_tags,
        fronts,
        set(rail_enclosures) | set(building_service),
        wall_ground,
    )
    grade_stair_turns(meshes, support, fronts, wall_ground, architecture)
    architecture.building_entrances = {
        footprints[index]: front for index, front in fronts.items()
    }
    architecture.entrance_canopies = plan_entrance_canopies(
        forms,
        fronts,
        eaves,
        neighbours,
        form_tags,
        itertools.chain(
            bridges.values(),
            (deck.footprint for deck in support.suspended_route_decks),
            (canopy.footprint for canopy in building_survey.canopies),
            (s.footprint for s in building_survey.walk_shelters),
        ),
        clearances,
        wall_ground,
    )
    for canopy in architecture.entrance_canopies.values():
        draw_entrance_canopy(meshes, canopy)
    connect_entrances(meshes, support, architecture, bodies)
    approach_start = len(meshes.get("paving", ((), ()))[1])
    excavation, paving = pave_entrances(
        meshes,
        architecture.building_entrances,
        connections=(
            plan.lower.footprint.difference(plan.lower_floor)
            for plan in architecture.parking_stair_access
        ),
    )
    approach_stop = len(meshes.get("paving", ((), ()))[1])
    if approach_start < approach_stop:
        support.ground_pavement_faces["paving"] = (
            *support.ground_pavement_faces.get("paving", ()),
            slice(approach_start, approach_stop),
        )
        # New paving replaces the soil that used to meet the walk here.
        if support.walk_terrain_edges is not None:
            support.walk_terrain_edges = support.walk_terrain_edges.difference(
                paving.union(excavation)
            )
    if grade_paved_aprons(meshes, support, architecture) or not excavation.is_empty:
        wall_ground = WallGround(meshes)
    stair_sites = shapely.STRtree([s.footprint for s in fitted.ground_stairs])
    facade_obstacles = shapely.STRtree(footprints)
    building_lights = [
        seat
        for floor in architecture.hall_concourses
        for seat in concourse_light_seats(floor)
    ]
    stoops = []
    retained_floors = []
    for index, (form, adjacent) in enumerate(zip(forms, neighbours, strict=True)):
        service = building_service.get(form.polygon)
        lighting = lit_halls.get(form.polygon)
        if lighting is not None:
            ceiling_start = len(meshes["bridge deck"][1])
        front = architecture.building_entrances.get(form.polygon)
        stair_access = None
        if form.windows.clerestory and not form.passages:
            # Keep the actual fitted runs and landings clear of interior
            # posts and storage, even when the hall has no street entry.
            runs = [
                s.footprint
                for i in stair_sites.query(form.polygon, "intersects")
                if (s := fitted.ground_stairs[i]).heights.max() + 2.1 > form.bottom
                and s.heights.min() < form.top
            ]
            if runs:
                stair_access = shapely.union_all(runs)
        floor_plan = draw_building(
            building_meshes,
            form,
            eaves[index],
            grade,
            facade_view,
            adjacent,
            front,
            wall_ground,
            tags=form_tags[index],
            source=source,
            stair_access=stair_access,
            facade_site=facade_site(
                form,
                form_tags[index],
                facade_obstacles,
                entry=front,
                planting=trough_plants,
                latitude=getattr(source, "lat", None),
            ),
            rail_enclosure=rail_enclosures.get(form.polygon),
            service_bays=shapely.union_all([plan.bay for plan in service])
            if service
            else None,
            blocked_openings=partial(service_opening_bands, service)
            if service
            else None,
            lights=building_lights,
            stoops=stoops,
        )
        if lighting is not None:
            vertices, faces = meshes["bridge deck"]
            if len(faces) > ceiling_start:
                structure = np.asarray(vertices)[np.asarray(faces[ceiling_start:])]
                aisles, seats = lighting
                lights = station_luminaires(aisles, structure, seats)
                draw_station_luminaires(meshes, lights)
                architecture.rail_station_luminaires += lights
        if (
            floor_plan is not None
            and form.foundation is not None
            and not form.foundation.apron_m
        ):
            retained_floors.append(floor_plan)
    support_station_tunnels(meshes, architecture.platform_passages)
    if retained_floors:
        excavate_soil(meshes, shapely.union_all(retained_floors))
    architecture.entrance_luminaires = install_entrance_luminaires(
        meshes,
        (seat for seat in building_lights if isinstance(seat, EntranceLightSeat)),
        clearances,
    )
    architecture.dining_pendants = tuple(
        seat for seat in building_lights if isinstance(seat, DiningPendant)
    )
    architecture.task_lights = tuple(
        seat for seat in building_lights if isinstance(seat, TaskLight)
    )
    # Resolve both sides against the emitted facades, including their openings.
    site = fitted.stair_guard_site
    guard_sites = (
        *stoops,
        *site.stairs,
        *fitted.walk_guard_sites,
        *fitted.retained_walk_edges,
    )
    walls = site_wall_probes(meshes, guard_sites) if guard_sites else None
    for stoop in stoops:
        stoop.draw(building_meshes, building_lights, walls)
    architecture.stoop_luminaires = tuple(
        seat for seat in building_lights if isinstance(seat, StoopLuminaire)
    )
    for edge in fitted.retained_walk_edges:
        draw_retained_walk_guards(meshes, edge, walls)
    if fitted.walk_guard_sites:
        access = (
            *(area for front in fronts.values() for area in front.access_areas()),
            *(service.approach for service in architecture.service_access),
            *(
                area
                for plan in architecture.parking_stair_access
                for area in (
                    plan.lower.footprint,
                    plan.stair.footprint,
                    plan.gallery.footprint,
                )
            ),
            *(canopy.footprint for canopy in architecture.entrance_canopies.values()),
            *(
                area
                for drive in planned_parking_drives
                for area in (drive.connection.road.footprint, drive.landing)
            ),
        )
        for guard_site in fitted.walk_guard_sites:
            margin = guard_site.footprint.buffer(RECESSED_GUARD_REACH_M)
            occupied = shapely.union_all(
                [
                    margin.intersection(area)
                    for area in access
                    if area.intersects(margin)
                ]
            )
            guard_ground = wall_ground or WallGround.cropped(meshes, margin.bounds)
            draw_walk_wall_guards(
                meshes, guard_site, occupied, guard_ground.heights, walls=walls
            )
    draw_stair_guards(
        meshes,
        site.stairs,
        site.landings,
        site.attached,
        keep_clear=tuple(walk.floor for walk in bridge_walks),
        headroom=CLEARANCE_M,
        ground_stairs=fitted.ground_stairs,
        wall_ground=wall_ground,
        walls=walls,
    )
    for tower in towers.values():
        if extent.intersects(tower.outline):
            draw_bridge_tower(building_meshes, tower)
    deck_levels = (
        *bridges.items(),
        *((deck.layer, deck.footprint) for deck in architecture.pedestrian_overpasses),
        *(
            (deck.outline_layer, deck.footprint)
            for deck in (
                *viaducts,
                *architecture.road_bridges,
                *architecture.bridge_networks,
            )
        ),
    )
    station_platforms = shapely.union_all(
        [hall.platform for hall in station_halls.values() if hall.platform is not None]
        + [link.hall.platform for link in station_links if link.building is None]
    )
    draw_side_platform_shelters(
        meshes, building_survey.canopies, architecture.surface_platforms
    )
    draw_walk_shelters(meshes, building_survey.walk_shelters, wall_ground)
    canopy_platforms = defaultdict(list)
    for canopy in building_survey.canopies:
        if canopy.platform_layer > 0:
            canopy_platforms[canopy.platform_layer].append(canopy.platform)
    fitted_platforms = (
        shapely.union_all(
            [platform.footprint for platform in architecture.surface_platforms]
        )
        if canopy_platforms
        else None
    )
    fitted_layered_platforms = {
        layer: shapely.union_all(platforms).intersection(fitted_platforms)
        for layer, platforms in canopy_platforms.items()
    }
    platform_claims = defaultdict(list)
    for floor in architecture.hall_concourses:
        platform_claims[floor.source_way, floor.source_layer].append(floor.outline)
    for platform in architecture.surface_platforms:
        if platform.source_way is not None:
            platform_claims[platform.source_way, platform.source_layer].append(
                platform.footprint
            )
    bus_platform_claims = defaultdict(list)
    for platform in architecture.bus_platforms:
        bus_platform_claims[platform.source_way, platform.source_layer].append(
            platform.footprint
        )
    for access in (
        *architecture.bus_concourses,
        *(entry.floor for entry in architecture.bus_station_entries),
    ):
        for way, layer, footprint in access.claims:
            bus_platform_claims[way, layer].append(footprint)
    bus_platform_claims = {
        key: shapely.union_all(parts) for key, parts in bus_platform_claims.items()
    }
    platform_claims = {
        key: shapely.union_all(parts) for key, parts in platform_claims.items()
    }
    profiled_roads = {
        way
        for deck in (*architecture.road_bridges, *architecture.bridge_networks)
        for way in deck.carriageways
    }
    shore_road_levels = {}
    for deck in viaducts:
        if not isinstance(deck, Viaduct) or not deck.shore_approaches:
            continue
        levels = defaultdict(list)
        for approach in deck.shore_approaches:
            layer = (
                deck.outline_layer
                if approach.source_layer is None
                else approach.source_layer
            )
            levels[layer].append(approach.pavement)
            for other, axis in approach.owned_axes:
                if other != layer:
                    levels[other].append(
                        approach.pavement.intersection(axis.buffer(DECK_END_SNAP_M))
                    )
        shore_road_levels[id(deck)] = {
            level: shapely.union_all(areas) for level, areas in levels.items()
        }
    road_levels = (
        *((deck.layer, deck.pavement) for deck in crossings),
        *(
            (
                deck.carriageway_layer
                if isinstance(deck, Viaduct)
                else deck.outline_layer,
                deck.pavement,
            )
            for deck in viaducts
        ),
        *(pair for levels in shore_road_levels.values() for pair in levels.items()),
        *(
            (feeder.source_layer, feeder.pavement)
            for feeder in architecture.water_bridge_feeders
        ),
        *(
            (level, feeder.pavement.intersection(axis.buffer(DECK_END_SNAP_M)))
            for feeder in architecture.water_bridge_feeders
            for level, axis in feeder.owned_axes
            if level and level != feeder.source_layer and not feeder.pavement.is_empty
        ),
        *(
            (deck.outline_layer, deck.footprint)
            for deck in (*architecture.road_bridges, *architecture.bridge_networks)
        ),
    )
    road_decks = source_road_decks(viaducts, transport)
    built_outlines = defaultdict(list)
    for deck in viaducts:
        if isinstance(deck, Viaduct) and deck.outline_id is not None:
            built_outlines[deck.outline_layer, deck.outline_id].append(deck.footprint)
    built_outlines = {
        key: shapely.union_all(parts) for key, parts in built_outlines.items()
    }
    shared_decks = {
        id(axis): shapely.union_all(shared)
        for axis, tags in transport
        if (
            shared := [
                deck.pavement
                for deck in road_decks.get(id(axis), ())
                if tags.get("id") in deck.shared_road_sources
            ]
        )
    }
    road_gaps = unresolved_road_crossings(
        [
            (geometry, tags)
            for geometry, tags in transport
            if id(geometry) not in relocated
        ]
        if relocated
        else transport,
        road_levels,
        extent,
        shared_decks=shared_decks,
    )
    architecture.road_crossing_gaps = tuple(
        gap for group in road_gaps.values() for gap in group
    )
    ramp_links = {}
    ramp_axes = {}
    accepted_axes = (
        contact
        for deck in viaducts
        if isinstance(deck, Viaduct)
        for approach in deck.shore_approaches
        for contact in approach.owned_axes
    )
    packed_axes = (
        contact
        for feeder in architecture.water_bridge_feeders
        if feeder.road_paint is not None
        or (feeder.replaced_surface is not None and not feeder.crosses_deck)
        for contact in feeder.owned_axes
    )
    for level, axis in itertools.chain(
        accepted_axes, packed_axes, architecture.ramp_rail_conflicts
    ):
        ramp_axes.setdefault(level, []).append(axis)
        ramp_links[level] = ramp_links.get(level, shapely.Polygon()).union(
            axis.buffer(0.01, cap_style="flat")
        )
    shared_links = {}
    for feeder in architecture.water_bridge_feeders:
        if feeder.walks.is_empty:
            continue
        for level, axis in feeder.owned_axes:
            if level != feeder.source_layer:
                shared_links.setdefault(level, []).append(
                    axis.buffer(0.01, cap_style="flat")
                )
    shared_links = {
        level: shapely.union_all(axes) for level, axes in shared_links.items()
    }
    profiled_walks = {
        shapely.normalize(deck.source) for deck in architecture.pedestrian_overpasses
    }
    river_outlines = set()
    for deck in architecture.pedestrian_overpasses:
        if deck.river_outline is not None:
            river_outlines.add(deck.river_outline)
            profiled_walks.update(deck.flights)
    replaced_footbridges = shapely.union_all(
        [
            deck.replaced_walk.buffer(2e-6, cap_style="square")
            for deck in architecture.pedestrian_overpasses
            if deck.replaced_walk is not None
        ]
    )
    stepped_walks = {
        (deck.layer, axis)
        for deck in crossings
        if deck.steps is not None and deck.stair_route is not None
        for axis in deck.stair_route.axes
    }
    layered_walks = defaultdict(set)
    for passage in architecture.pedestrian_tunnels:
        if (bridge := passage.bridge) is not None:
            layered_walks[bridge.upper_layer, "bridge"].add(bridge.upper)
            layered_walks[bridge.lower_layer, ""].add(bridge.lower)
    bridgehead_claims = {
        layer: shapely.union_all(areas) for layer, areas in bridgehead_claims.items()
    }
    replaced.update(funicular_outlines)
    deck_end_gaps = []
    rejected_bridge_caps = []
    unfitted_routes = []
    layered_roads = LayeredRoadCaps(
        (tags["layer"], tags["id"], axis)
        for axis, tags in transport
        if tags.get("layer")
        and not tags.get("brunnel")
        and tags.get("id") is not None
        and route_class(tags) in ROAD_WIDTH
        and route_class(tags) != "path"
    )
    joints = RoadCapJoints(pavement[name] for name in CARRIAGEWAY_MATERIALS)
    path_caps = defaultdict(list)
    for path in architecture.fitted_paths:
        for source_id, area in path.blocked_caps:
            path_caps[source_id].append(area)
    path_caps = {key: shapely.union_all(areas) for key, areas in path_caps.items()}
    access_claims = defaultdict(list)
    for plan in architecture.parking_stair_access:
        for owner, part in plan.claims:
            access_claims[owner].append(part)
    # DEM caps and the snapped passage edges can differ by a fraction of a
    # grid cell. Reserve the contact too, so no floating slivers remain.
    walk_limits = shapely.union_all(
        [
            *(walk.floor.footprint for walk in bridge_walks),
            *(p.corridor for p in architecture.covered_walks if p.at_ground),
            *(
                walk.footprint
                for plan in architecture.passage_walks
                for walk in (plan, *plan.side_returns)
            ),
        ]
    ).buffer(CONTACT_TOLERANCE_M)
    retired_outlines = replaced_bridge_outlines(
        source.features, replaced_source_sections, extent
    )
    retired_station_crossings = {
        (bridge.source_way, bridge.source_layer, shapely.normalize(bridge.source))
        for bridge in architecture.station_footbridges
    }
    if architecture.bus_station_entries:
        planned_path_exclusions = shapely.union_all(
            [
                planned_path_exclusions,
                *(
                    area
                    for entry in architecture.bus_station_entries
                    for area in (entry.apron_footprint, entry.floor.footprint)
                ),
            ]
        )
    for name, geom, prop in source.features:
        if (
            name == "transportation"
            and prop.get("brunnel") != "tunnel"
            and prop.get("class") != "ferry"
            and not any(route_storey(prop))
        ):
            if (
                at_grade_width(prop) is not None
                or id(geom) in profiled_roads
                or id(geom) in relocated
                or (
                    geom.geom_type.endswith("LineString")
                    and relative_walk_layer(prop) is not None
                )
            ):
                continue
            kind = route_class(prop)
            if id(geom) in retired_outlines:
                continue
            if kind == "bridge" and any(
                level == prop.get("layer", 1) and geom.equals(outline)
                for level, outline in replaced
            ):
                continue
            geometry = shapely.make_valid(geom) if not geom.is_valid else geom
            if (
                retired_station_crossings
                and kind == "path"
                and prop.get("brunnel") == "bridge"
            ):
                geometry = shapely.union_all(
                    [
                        part
                        for part in shapely.get_parts(geometry)
                        if (
                            prop.get("id"),
                            prop.get("layer") or 1,
                            shapely.normalize(part),
                        )
                        not in retired_station_crossings
                    ]
                )
            if claims := access_claims.get(id(geom)):
                geometry = geometry.difference(shapely.union_all(claims))
            if kind == "bridge":
                layer = prop.get("layer", 1)
                if river_outlines:
                    geometry = shapely.union_all(
                        [
                            part
                            for part in shapely.get_parts(geometry)
                            if part not in river_outlines
                        ]
                    )
                    if geometry.is_empty:
                        continue
                geometry = unclaimed_bridge_outline(
                    geometry,
                    built_outlines.get((layer, prop.get("id"))),
                    built_rail_tracks.get(layer),
                )
            if gaps := road_gaps.get(id(geom)):
                geometry = geometry.difference(
                    shapely.union_all([gap.axis for gap in gaps])
                )
            if kind == "bridge" and any(
                gap.layer == prop.get("layer", 1) and geometry.intersects(gap.crossings)
                for gap in architecture.road_crossing_gaps
            ):
                continue
            if kind == "path" and (
                retired_walks := layered_walks.get(
                    (prop.get("layer") or 0, prop.get("brunnel") or "")
                )
            ):
                geometry = shapely.union_all(
                    [
                        part
                        for part in shapely.get_parts(geometry)
                        if shapely.normalize(part) not in retired_walks
                    ]
                )
            if (
                (profiled_walks or stepped_walks)
                and kind == "path"
                and prop.get("brunnel") == "bridge"
                and geometry.geom_type.endswith("LineString")
            ):
                geometry = shapely.union_all(
                    [
                        path
                        for path in shapely.get_parts(geometry)
                        if (prop.get("layer", 1), shapely.normalize(path))
                        not in stepped_walks
                        if shapely.normalize(shapely.set_precision(path, 1e-6))
                        not in profiled_walks
                    ]
                )
            if owned := fitted.carried.get(id(geom)):
                if geom.geom_type.endswith("Polygon"):
                    owned = owned.buffer(DECK_END_SNAP_M)
                geometry = geometry.difference(owned)
            material = "sidewalk" if kind == "path" else "road"
            line_width = 1.6 if material == "sidewalk" else 5.5
            bridge = prop.get("brunnel") == "bridge"
            level = prop.get("layer", 1 if bridge else 0)
            section = replaced_source_sections.get((prop.get("id"), level))
            replaced_carriageway = section is not None and kind in ROAD_WIDTH
            if replaced_carriageway:
                geometry = geometry.difference(section)
            if (
                kind == "path"
                and bridge
                and level == 1
                and not replaced_footbridges.is_empty
            ):
                geometry = geometry.difference(replaced_footbridges)
            if (
                kind == "path"
                and level in shared_links
                and "LineString" in geometry.geom_type
            ):
                claimed = geometry.intersection(shared_links[level])
                if claimed.length >= min(3.0, 0.8 * geometry.length):
                    geometry = geometry.difference(shared_links[level])
            if kind == "bridge" and any(
                geometry.intersection(axis).length >= 0.8 * axis.length
                for axis in ramp_axes.get(level, ())
            ):
                continue
            if level in ramp_links and geometry.geom_type.endswith("LineString"):
                owned = geometry.intersection(ramp_links[level])
                if owned.length > 3.0 or (
                    level < 0 and ramp_links[level].covers(geometry)
                ):
                    geometry = geometry.difference(ramp_links[level])
            decks = road_decks.get(id(geom), ())
            if decks and geom.geom_type == "LineString":
                joined = shapely.union_all(
                    [
                        areas[level]
                        for deck in decks
                        if level in (areas := shore_road_levels.get(id(deck), {}))
                    ]
                )
                geometry = geometry.difference(joined)
                gaps = tuple(
                    gap
                    for deck in decks
                    for gap in unjoined_road_deck_ends(
                        geom,
                        geometry.difference(
                            shapely.union_all(
                                [other.pavement for other in decks if other is not deck]
                            )
                        ),
                        deck,
                        extent,
                        lambda xy: source.height(xy) + 0.035,
                        source_way=prop.get("id"),
                    )
                )
                if gaps:
                    deck_end_gaps.extend(gaps)
                    geometry = geometry.difference(
                        shapely.union_all(
                            [gap.fragment.buffer(DECK_END_SNAP_M) for gap in gaps]
                        )
                    )
                paved = shapely.union_all([deck.pavement for deck in decks])
                geometry = geometry.difference(paved.buffer(DECK_END_SNAP_M))
            clipped = geometry.intersection(extent)
            if clipped.is_empty:
                continue
            if (
                kind == "pier"
                and not level
                and not bridge
                and geometry.geom_type.endswith("Polygon")
            ):
                clipped = shapely.union_all(
                    list(polygons(clipped.intersection(bodies)))
                )
            cap_axis = None
            if "LineString" in clipped.geom_type:
                if kind in ("transit", "rail"):
                    continue
                if replaced_carriageway and (bridge or level):
                    cap_axis = clipped
                if level and not bridge and material == "road" and kind in ROAD_WIDTH:
                    clipped = layered_roads.ribbon(clipped, level, line_width)
                else:
                    clipped = clipped.buffer(line_width / 2, cap_style="flat")
            clipped = polygonal_area(clipped)
            if clipped.is_empty:
                continue
            if bridge and level in bridges:
                clipped = clipped.difference(bridges[level])
            if bridge and level in bridgehead_claims:
                clipped = clipped.difference(bridgehead_claims[level])
            if level > 0 and prop.get("subclass") == "platform":
                clipped = clipped.difference(station_platforms)
                if level in fitted_layered_platforms:
                    clipped = clipped.difference(fitted_layered_platforms[level])
                if (claim := platform_claims.get((prop.get("id"), level))) is not None:
                    if geometry.geom_type.endswith("LineString"):
                        claim = claim.buffer(line_width / 2)
                    clipped = clipped.difference(claim)
            if (
                kind == "path"
                and (claim := bus_platform_claims.get((prop.get("id"), level)))
                is not None
            ):
                clipped = clipped.difference(claim)
            if bridge and (
                kind == "bridge" or (kind in ROAD_WIDTH and material == "road")
            ):
                clipped = clipped.difference(bodies)
            if bridge:
                for viaduct in viaducts:
                    is_outline = kind == "bridge" and level == viaduct.outline_layer
                    if is_outline or id(geom) in viaduct.carriageways:
                        clipped = clipped.difference(viaduct.footprint)
                    if material == "sidewalk":
                        assigned = shapely.union_all(
                            [area for key, area in viaduct.walks if key == id(geom)]
                        )
                        clipped = clipped.difference(assigned)
            if clipped.is_empty:
                continue
            if bridge and kind == "path" and clipped.intersects(bodies):
                wet = clipped.intersection(bodies)
                if wet.area > 1e-6:
                    rejected_bridge_caps.append(
                        RejectedBridgeCap(prop.get("id"), level, wet)
                    )
                    clipped = clipped.difference(bodies)
            if bridge or level:
                # An unfitted DEM cap has no vertical clearance through a deck.
                blocked = planned_path_exclusions if kind == "path" else planned_space
                if (area := path_caps.get(prop.get("id"))) is not None:
                    blocked = blocked.union(area)
                if not blocked.is_empty:
                    overlap = clipped.intersection(blocked)
                    if overlap.area > 1e-6:
                        rejected_bridge_caps.append(
                            RejectedBridgeCap(prop.get("id"), level, overlap)
                        )
                        clipped = clipped.difference(blocked)
                for upper, footprint in deck_levels:
                    if upper > level and clipped.intersects(footprint):
                        if kind == "path":
                            footprint = planned_path_limits.get(
                                id(footprint), footprint
                            )
                        clipped = clipped.difference(footprint)
                for deck in viaducts:
                    if deck.supports is not None and level >= deck.outline_layer:
                        clipped = clipped.difference(deck.footprint)
            if not fitted.openings.is_empty:
                clipped = clipped.difference(fitted.openings)
            if not walk_limits.is_empty and clipped.intersects(walk_limits):
                clipped = clipped.difference(walk_limits)
            if id(geom) in replaced_walks:
                clipped = clipped.difference(replaced_walks[id(geom)])
            for poly in polygons(clipped):
                # Deck trimming can leave ribbon edges detached from their route.
                if (
                    cap_axis is not None
                    and poly.intersection(cap_axis).length <= DECK_END_SNAP_M
                ):
                    continue
                if (bridge or level > 0) and (
                    (
                        not fitted.track_paving.is_empty
                        and poly.intersection(fitted.track_paving).area > 1e-6
                    )
                    or any(
                        poly.intersection(rail_corridors.geometries[i]).area > 1e-6
                        for i in rail_corridors.query(poly, "intersects")
                    )
                ):
                    rejected_bridge_caps.append(
                        RejectedBridgeCap(prop.get("id"), level, poly)
                    )
                    continue
                if (
                    level
                    and not bridge
                    and material == "road"
                    and kind in ROAD_WIDTH
                    and prop.get("id") is not None
                ):
                    layered_roads.add(
                        level,
                        prop["id"],
                        geom,
                        poly,
                        grade=GRADE_LIMITS.get(kind),
                        extent=extent,
                        width=line_width,
                    )
                    continue
                first_face = len(meshes.get(material, ((), ()))[1])
                if (
                    bridge
                    and material == "road"
                    and (kind == "bridge" or kind in ROAD_WIDTH)
                ):
                    profile = None
                    if kind in GRADE_LIMITS and geom.geom_type.endswith("LineString"):
                        profile = GRADE_LIMITS[kind], shapely.get_parts(geom)
                    poly = joints.draw(
                        meshes,
                        poly,
                        lambda xy: source.height(xy) + 0.035,
                        profile=profile,
                    )
                    if poly.is_empty:
                        continue
                else:
                    add_polygon_cap(
                        meshes,
                        material,
                        poly,
                        lambda xy, rise=0.13 if material == "sidewalk" else 0.035: (
                            source.height(xy) + rise
                        ),
                    )
                if (bridge or level) and (source_id := prop.get("id")) is not None:
                    end = len(meshes.get(material, ((), ()))[1])
                    if end > first_face:
                        unfitted_routes.append(
                            UnfittedRouteSurface(
                                source_id, poly, material, slice(first_face, end)
                            )
                        )
    for way, footprint, faces in layered_roads.draw(
        meshes,
        (pavement[name] for name in CARRIAGEWAY_MATERIALS),
        (
            axis
            for axis, tags in transport
            if axis.geom_type.endswith("LineString")
            and route_class(tags) != "path"
            and at_grade_width(tags) is not None
        ),
        lambda xy: source.height(xy) + 0.035,
    ):
        unfitted_routes.append(UnfittedRouteSurface(way, footprint, "road", faces))
    if layered_roads.approaches:
        cuts, sections = zip(*layered_roads.approaches, strict=True)
        area = shapely.union_all(cuts)
        vertices, faces = meshes["road"]
        road_cut_walls(
            meshes,
            area,
            np.asarray(vertices)[
                np.concatenate([faces[section] for section in sections])
            ],
            (
                meshes[name]
                for name in SOIL_MATERIALS
                if name in meshes and len(meshes[name][1])
            ),
        )
        excavate_soil(meshes, area)
        clear_paved_approaches(support, area)
    architecture.rejected_bridge_caps = tuple(rejected_bridge_caps)

    def cut_access(materials, cuts):
        cut_access_surfaces(
            meshes, materials, cuts, support, unfitted_routes,
            (*viaduct_surfaces, *road_bridge_surfaces),
        )

    if architecture.indoor_routes:
        cut_access(INDOOR_WALK_MATERIALS, mounted_clearances)
        draw_mounted_indoor_routes(meshes, architecture.indoor_routes)
    for plan, connected, circulation in parking_levels:
        draw_parking_stair_access(
            meshes,
            plan,
            road_landings=tuple(drive.landing for drive in connected),
            road_openings=tuple(drive.opening for drive in connected),
            circulation=circulation,
        )
    if access_heads:
        clearance = access_track_clearance(access_heads, meshes)
        if clearance is None:
            return None
        underpass = fit_platform_underpass(
            access_heads,
            architecture.surface_platforms,
            meshes,
            forms,
            extent,
            (
                bodies,
                fitted.openings,
                *(
                    tunnel.bore.footprint
                    for tunnel in (
                        *architecture.rail_tunnels,
                        *architecture.pedestrian_tunnels,
                        *architecture.tram_tunnels,
                    )
                ),
                *(area for cut in indoor_clearances for area in cut.index.geometries),
            ),
            clearance,
        )
        if underpass is None:
            architecture.omitted_platform_access = access_heads
        else:
            cuts = tuple(underpass.cuts())
            cut_access(UNDERPASS_MATERIALS, cuts)
            architecture.platform_underpass = draw_platform_underpass(meshes, underpass)
            support.transport_openings = shapely.union_all(
                [
                    support.transport_openings,
                    *(stair.footprint for stair in underpass.stairs),
                ]
            )
            indoor_clearances = (*indoor_clearances, *cuts)

    @cache
    def buried_ground():
        return WallGround.from_triangles(vertices[terrain_triangles(quads)])

    if records := getattr(source, "buried_rails", ()):
        occupied = [
            (
                t.bore.footprint,
                t.bore.points[..., 2].min(),
                t.bore.points[..., 2].max() + t.bore.clearance,
            )
            for t in (*architecture.rail_tunnels, *architecture.pedestrian_tunnels)
        ]
        occupied.extend(
            (shape, low, high)
            for cut in indoor_clearances
            for shape, low, high in zip(
                cut.index.geometries, cut.z_min, cut.z_max, strict=True
            )
        )
        architecture.buried_rails = plan_buried_rails(
            records,
            source.metric,
            source.datum,
            extent,
            buried_ground(),
            occupied=occupied,
        )

    architecture.subway_corridors = plan_subway_corridors(
        source,
        extent,
        buried_ground,
        subway_obstructions(
            architecture,
            (bodies, *(area for _, area in deck_levels)),
            forms,
            indoor_clearances,
        ),
    )
    for bore in (*architecture.buried_rails, *architecture.subway_corridors):
        for material, points, faces in bore.products:
            if len(faces):
                meshes.add(material, points, faces)
    draw_platform_opening_guards(meshes, architecture.surface_platforms, extent)
    draw_passage_guards(
        meshes,
        (
            *(walk.floor for walk in bridge_walks),
            *architecture.relative_walk_ramps,
            *(
                ride.passage
                for ride in architecture.bank_cycleways
                if ride.passage is not None
            ),
        ),
        extent,
    )
    if architecture.fitted_paths:
        draw_fitted_paths(meshes, architecture.fitted_paths, extent)
    architecture.road_deck_end_gaps = tuple(deck_end_gaps)
    meshes.pack()
    if draft is not None:
        result = draft.rehearse(meshes, support.ground_pavement_faces)
        if result is None:
            raise ValueError("Station draft failed its packed contact checks")
        return result
    revision = finish_station_access(
        meshes, station_trials, support.ground_pavement_faces, support.transport_openings,
    )
    if revision is not None:
        meshes = revision.meshes
        architecture = architecture.with_access(revision.access)
        support = replace(support, transport_openings=revision.openings)
    if any(ride.bore is not None for ride in architecture.bank_cycleways):
        architecture.bank_cycleways = tuple(
            drain_bank_bore(meshes, ride) for ride in architecture.bank_cycleways
        )
    return LocalGeometry(
        meshes,
        architecture,
        support,
        fitted.channel_approaches,
        tuple(unfitted_routes),
        tuple(viaduct_surfaces),
        tuple(road_bridge_surfaces),
    )
