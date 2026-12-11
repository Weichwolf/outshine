"""Fit a missing ramp directly from the installed through road."""

from dataclasses import replace
from itertools import chain
from time import monotonic

import shapely
from shapely.ops import substring

from outshine.architecture.transport.bridge_walk_sharing import MAXIMUM_DETOUR_M
from outshine.architecture.transport.path_junction_relocation import (
    relocate_path_junctions,
)
from outshine.architecture.transport.road_bridge_networks import _walkable_grade
from outshine.architecture.transport.road_deck_connection import (
    ground_port_stations,
    plan_deck_departure,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.contracts import Mesh
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import GroundRouteReplacement, terrain_triangles

from .coupled_forks import CoupledForkRepair
from .road_connection_repairs import (
    _crossing_regions,
    fit_road_connection,
    independent_ground_carriageways,
    protected_road_cuts,
)
from .road_departure_junctions import ground_departure_junctions
from .road_fork_pavement import covers_departure_gap
from .road_path_relocations import retired_path_floors
from .road_surface_contacts import owned_road_surface
from .road_walk_passages import (
    compact_passage,
    passage_candidates,
    prepare_passage,
    reserve_passage,
)


def _departure_sections(exit, layout):
    reach = layout.footprint.buffer(CONTACT_TOLERANCE_M)
    return tuple(
        (way, layer, part)
        for way, layer, line in exit.course.sections
        for part in shapely.get_parts(line.intersection(reach))
        if part.geom_type == "LineString" and part.length > CONTACT_TOLERANCE_M
    )


def _crossings(world, parent, road, layout, tags, sections):
    for record in world.viaduct_surfaces:
        deck = record.deck
        if deck is parent:
            continue
        domain = polygonal_area(deck.pavement.intersection(road.footprint))
        if domain.area <= CONTACT_TOLERANCE_M**2:
            continue
        _, paved = owned_road_surface(world, record, "road", domain)
        if paved.area <= CONTACT_TOLERANCE_M**2:
            continue
        above, _ = _crossing_regions(deck, layout, tags.get("layer", 1), sections)
        lower = polygonal_area(paved.difference(above))
        upper = polygonal_area(paved.intersection(above))
        if lower.area > CONTACT_TOLERANCE_M**2:
            yield road, deck, lower
        if upper.area > CONTACT_TOLERANCE_M**2:
            yield deck, road, upper


def _fit_departure(
    source, world, layout, tags, ground, pavement, elevation, occupied, **options
):
    args = (source, world, layout, tags, ground, pavement, elevation, occupied)
    fit = fit_road_connection(*args, **options)
    if fit is not None:
        return (fit,)
    deadline = options["deadline"]
    if not layout.ground_arms or monotonic() >= deadline:
        return ()
    terminal = layout.footprint.intersection(layout.cuts)
    roads = independent_ground_carriageways(
        source.features, terminal.buffer(MAXIMUM_DETOUR_M / 2), layout.ground_sources
    )
    terrain = Mesh(ground.vertices, terrain_triangles(ground.quads))
    for moves in relocate_path_junctions(
        source.features,
        layout.footprint,
        terminal,
        occupied.union(roads),
        lambda area: _walkable_grade(ground, terrain, area),
        deadline,
    ):
        fit = fit_road_connection(*args, path_moves=moves, **options)
        if fit is not None:
            return (fit,)
    cuts = protected_road_cuts(source, layout)

    def fit_passage(candidate):
        footprint, ports, spacing, parts = candidate
        path_cuts = retired_path_floors(world, source.features, layout.footprint, parts)
        if not any(cut.area > CONTACT_TOLERANCE_M**2 for cut in path_cuts.values()):
            return None
        passage = prepare_passage(world, ground, footprint, ports, spacing, deadline)
        if passage is None:
            return None
        fit = fit_road_connection(
            *args, path_cuts=path_cuts, walk_opening=passage, **options
        )
        if fit is None:
            return None
        road = reserve_passage(fit.connection.road, parts)
        volume = passage[0].estimated_earthwork(road.lower_walk_network.surface.mesh)
        return replace(fit, connection=replace(fit.connection, road=road)), volume

    for candidate in passage_candidates(
        source, world, layout, ground, cuts, occupied, deadline
    ):
        result = fit_passage(candidate)
        if result is None:
            continue
        wider, wider_volume = result
        if monotonic() < deadline and (compact := compact_passage(layout, candidate)):
            attempt = fit_passage(compact)
            if attempt is not None:
                narrower, narrower_volume = attempt
                if narrower_volume < wider_volume:
                    return narrower, wider
        return (wider,)
    return ()


def fit_fork_departure(
    source,
    world,
    fork,
    exits,
    width,
    gaps,
    ground,
    pavement,
    elevation,
    occupied,
    *,
    retained,
    extent,
    deadline,
    planning_decks=None,
    graph=None,
):
    split = shapely.Point(fork.stem.axis.coords[-1])
    parents = {
        (exit.deck.outline_id, exit.deck.outline_layer)
        for exit in exits
        if exit.deck is not None and exit.deck.pavement.covers(split)
    }
    if len(parents) != 1:
        return None
    (key,) = parents
    records = [
        record
        for record in world.viaduct_surfaces
        if key == (record.deck.outline_id, record.deck.outline_layer)
        and record.deck.pavement.covers(split)
    ]
    if len(records) != 1:
        return None
    (record,) = records
    built = record.deck
    decks = (built,) if planning_decks is None else planning_decks
    matching = [deck for deck in decks if (deck.outline_id, deck.outline_layer) == key]
    if len(matching) != 1:
        return None
    (deck,) = matching
    old_pavement, owned = owned_road_surface(world, record, "road", built.pavement)
    if old_pavement is None:
        return None
    tags = dict(fork.tags)
    grade = GRADE_LIMITS[tags["class"]]
    reserved = shapely.union_all(
        [
            contact.pavement
            for connection in retained
            for contact in connection.contacts
            if contact.matches_deck(deck)
        ]
    )
    landings = shapely.union_all(
        [
            shape
            for approach in built.shore_approaches
            for shape in (approach.footprint, approach.deck_pavement, *approach.joins)
        ]
    )
    reserved = shapely.union_all([reserved, owned, landings])
    for exit in exits:
        if exit.deck is not None or not covers_departure_gap(
            exit.course.sections, gaps
        ):
            continue
        terminal = exit.course.sections[-exit.ground_section_count :]
        length = sum(line.length for _, _, line in terminal)
        last = terminal[-1][2]
        owners = {way for way, _, _ in terminal}
        ports = ground_port_stations(last.reverse(), width, pavement, grade)
        junctions = (
            ground_departure_junctions(
                exit, graph, source.metric, pavement, features=source.features
            )
            if graph is not None
            else ()
        )
        direct = ((station, ()) for station in ports)
        connected = ((0.0, arms) for arms in junctions)
        for station, arms in chain(direct, connected):
            if monotonic() >= deadline:
                return None
            axis = substring(exit.axis, 0, exit.axis.length - station)
            plan = plan_deck_departure(
                deck, axis, width, length - station, reserved, arms=arms
            )
            if plan is None:
                continue
            parent, layout = plan
            if not extent.covers(layout.footprint) or (
                layout.footprint.intersection(
                    landings.difference(parent.footprint)
                ).area
                > CONTACT_TOLERANCE_M**2
            ):
                continue
            arms_on_ground = tuple(
                (arm.source, 0, axis)
                for arm, axis in zip(arms, layout.axes[1:] if arms else (), strict=True)
            )
            sections = (*_departure_sections(exit, layout), *arms_on_ground)
            if not covers_departure_gap(sections, gaps):
                continue
            ground_sources = owners | {arm.source for arm in arms}
            replacements = tuple(
                GroundRouteReplacement(way, line)
                for way, layer, line in sections
                if layer == 0 and way in ground_sources
            )
            layout = replace(
                layout, ground_sources=frozenset(x.source for x in replacements)
            )
            fits = _fit_departure(
                source,
                world,
                layout,
                tags,
                ground,
                pavement,
                elevation,
                occupied,
                observed_sections=sections,
                removed_owners=frozenset({id(built)}),
                deadline=deadline,
            )
            if not fits:
                continue
            proposal = None
            for fitted in reversed(fits):
                road = fitted.connection.road
                road = replace(
                    road, ground_replacements=(*road.ground_replacements, *replacements)
                )
                connection = replace(
                    fitted.connection, road=road, replaced_source_sections=sections
                )
                repair = replace(fitted, connection=connection)
                proposal = CoupledForkRepair(
                    (*world.architecture.road_forks, repair),
                    (*retained, connection),
                    {},
                    tuple(_crossings(world, built, road, layout, tags, sections)),
                    ((deck, parent),) if parent is not deck else (),
                    ((parent, old_pavement, owned),),
                    fallback=proposal,
                )
            return proposal
    return None
