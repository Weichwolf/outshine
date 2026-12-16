"""Fit and verify a fork together with the road surfaces it crosses."""

from collections import defaultdict
from dataclasses import dataclass, replace
from time import monotonic

import numpy as np
import shapely
from scipy.sparse import csc_matrix
from scipy.sparse.linalg import lsqr

from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.deck_clearance import SLAB_DEPTH
from outshine.architecture.transport.deck_grades import RoadDeckCorrection, RoadDeckLift
from outshine.architecture.transport.heights import HeightBudget
from outshine.architecture.transport.road_deck_clearance import _station_rows
from outshine.architecture.transport.road_deck_connection import PAVEMENT_SEAM_M
from outshine.architecture.transport.road_grade_contacts import APPROACH_SLOPE_SAMPLE_M
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.road_surface_constraints import (
    BRIDGE_CLEARANCE_MARGIN_M,
)
from outshine.architecture.transport.stacked_road_profiles import (
    STACKED_ROAD_TIME_LIMIT_S,
    RoadOpening,
    RoadSurface,
    fit_stacked_road_profiles,
)
from outshine.architecture.transport.surface import close_surface
from outshine.architecture.transport.viaducts import DEFAULT_ROAD_CLEARANCE_M, Viaduct
from outshine.geometry.polygons import polygons
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    has_matching_surface,
    surface_overlay,
)

from .road_connection_repairs import (
    RoadConnectionRepair,
    _crossing_regions,
    _retained_floors,
    prepare_road_connection,
)
from .road_crossing_component import road_crossing_component
from .road_deck_repairs import HEADROOM_ALLOWANCE_M
from .road_surface_contacts import measured_road_headroom, owned_road_surface

# Give established pavements priority over the provisional height of a new fork.
NEW_FORK_ADJUSTMENT_WEIGHT = 0.04


@dataclass(frozen=True, slots=True)
class CoupledForkRepair:
    forks: tuple[RoadConnectionRepair, ...]
    connections: tuple
    deck_changes: dict
    crossings: tuple
    deck_replacements: tuple = ()
    retained_pavements: tuple = ()
    fallback: "CoupledForkRepair | None" = None

    def replace_decks(self, decks):
        keys = [_deck_key(deck) for deck in decks]
        replacements = {
            _deck_key(old): (old, new) for old, new in self.deck_replacements
        }
        if any(
            keys.count(key) != 1
            for key in self.deck_changes.keys() | replacements.keys()
        ):
            return None
        if any(
            not deck.footprint.equals(replacements[key][0].footprint)
            or not deck.pavement.equals(replacements[key][0].pavement)
            for deck, key in zip(decks, keys, strict=True)
            if key in replacements
        ):
            return None
        return tuple(
            replacements[key][1]
            if key in replacements
            else replace(deck, deck_grade=self.deck_changes[key])
            if key in self.deck_changes
            else deck
            for deck, key in zip(decks, keys, strict=True)
        )

    def keeps_clearance(self, world):
        roads = {id(record.network): record for record in world.road_bridge_surfaces}
        decks = defaultdict(list)
        for record in world.viaduct_surfaces:
            decks[_deck_key(record.deck)].append(record)

        def record_for(owner):
            if not isinstance(owner, Viaduct):
                return roads.get(id(owner))
            records = [
                record
                for record in decks[_deck_key(owner)]
                if record.deck.footprint.equals(owner.footprint)
            ]
            return records[0] if len(records) == 1 else None

        for deck, pavement, footprint in self.retained_pavements:
            records = decks[_deck_key(deck)]
            if len(records) != 1:
                return False
            (record,) = records
            actual, _ = owned_road_surface(world, record, "road", footprint)
            if actual is None or not has_matching_surface(
                actual, pavement, footprint, PAVEMENT_SEAM_M
            ):
                return False

        for upper, lower, area in self.crossings:
            ceiling, floor = record_for(upper), record_for(lower)
            if (
                ceiling is None
                or floor is None
                or not measured_road_headroom(world, ceiling, floor, area).covers(
                    area, DEFAULT_ROAD_CLEARANCE_M
                )
            ):
                return False
        return True


def _deck_key(deck):
    return deck.outline_id, deck.outline_layer


def _adjustable_road(road):
    return (
        road.piers is None
        and road.retaining_edges is None
        and not (
            road.bents
            or road.aprons
            or road.ground_seats
            or road.relocated_piers
            or road.through_trusses
            or road.tram_tracks
        )
    )


def _deck_grade_limit(deck):
    if not (
        deck.outline_id is not None
        and not deck.pavement.is_empty
        and not (
            deck.prescribed_profile
            or deck.stack_spacing is not None
            or deck.tracks
            or deck.walks
            or deck.steel_truss
            or deck.stayed_spans
            or deck.shore_approaches
            or deck.guard_contacts
        )
        and isinstance(deck.deck_grade, (RoadDeckLift, type(None)))
        and deck.carriageway_uses
    ):
        return None
    limits = [GRADE_LIMITS.get(kind) for kind, _ in deck.carriageway_uses]
    return min(limits) if all(limit is not None for limit in limits) else None


def _fixed_surface(pavement):
    return RoadSurface(
        pavement,
        (),
        (),
        np.empty(0),
        0.0,
        height_basis=csc_matrix((len(pavement.vertices), 0)),
    )


def _retained_surface(pavement, axes, anchors, ground, grade, basis=None):
    present_cut = np.max(
        ground.height(pavement.vertices[:, :2]) - pavement.vertices[:, 2], initial=0
    )
    return RoadSurface(
        pavement,
        axes,
        anchors,
        np.full(len(axes), grade),
        present_cut + BRIDGE_CLEARANCE_MARGIN_M,
        height_basis=basis,
        adjustment_weight=1.0,
    )


def _lines(geometry, minimum):
    return tuple(
        part
        for part in shapely.get_parts(geometry)
        if part.geom_type == "LineString" and part.length > minimum
    )


def _deck_surface(deck, seams, ground, grade, budget):
    span = shapely.get_coordinates(deck.footprint) - deck.origin
    side = deck.direction[::-1] * [-1, 1]
    along, across = span @ deck.direction, span @ side
    spacing = APPROACH_SLOPE_SAMPLE_M / 2
    count = int(np.ceil(np.ptp(along) / spacing)) + 1
    if count > budget.max_vertices:
        return None, None
    stations = np.linspace(along.min(), along.max(), count)
    nominal = () if deck.deck_grade is None else deck.deck_grade.deck_breaks()
    knots = np.union1d(stations.round(7), np.round(nominal, 7))
    centres = deck.origin + knots[:, None] * deck.direction
    lines = shapely.linestrings(
        centres[:, None, :]
        + np.array([across.min() - 1, across.max() + 1])[None, :, None] * side
    )
    breaks = tuple(
        line
        for section in shapely.intersection(lines, deck.footprint)
        for line in _lines(section, CONTACT_TOLERANCE_M)
    )
    pavement = patch_mesh(
        deck.footprint,
        deck.height,
        deck.origin,
        APPROACH_SLOPE_SAMPLE_M,
        breaks=(*breaks, *seams),
    )
    if grade is None or count < 5:
        return _fixed_surface(pavement), None
    basis = _station_rows(
        (pavement.vertices[:, :2] - deck.origin) @ deck.direction, stations
    )[:, 2:-2]
    trace = shapely.LineString(deck.origin + stations[[0, -1], None] * deck.direction)
    axes = _lines(trace.intersection(deck.footprint), 2 * APPROACH_SLOPE_SAMPLE_M)
    anchors = tuple(
        part
        for station in stations[[1, -2]]
        for part in _lines(
            lines[np.argmin(abs(knots - station))].intersection(deck.footprint),
            CONTACT_TOLERANCE_M,
        )
    )
    if not axes or not anchors:
        return None, None
    return _retained_surface(pavement, axes, anchors, ground, grade, basis), (
        stations,
        basis,
    )


def _crossing_order(overlap, owners, profiles, layout, layer, sections):
    a, b, area = overlap.first, overlap.second, overlap.area
    if a == 0:
        ceiling, _ = _crossing_regions(owners[b], layout, layer, sections)
        return (b, a) if ceiling.covers(area.representative_point()) else (a, b)
    first, second = profiles[a].pavement, profiles[b].pavement
    xy, left, right = surface_overlay(first, second, area)
    gap = face_height(first, left, xy) - face_height(second, right, xy)
    if len(gap) and gap.min() > CONTACT_TOLERANCE_M:
        return a, b
    if len(gap) and gap.max() < -CONTACT_TOLERANCE_M:
        return b, a
    return None


def _revise_profiles(
    span,
    fitted,
    owners,
    profiles,
    stations,
    retained,
    world,
    cuts,
    sections,
    layer,
    openings,
):
    connection = span.connection(fitted[0], span.layout.clearance_layer(layer))
    if connection is None:
        return None
    connection = replace(connection, replaced_source_sections=sections)
    new_fork = RoadConnectionRepair(
        connection, cuts, tuple(_retained_floors(world, span.layout.footprint, cuts))
    )
    changed = {0: connection.road}
    deck_changes = {}
    for index, surface in fitted.items():
        if index == 0:
            continue
        owner = owners[index]
        delta = surface.vertices[:, 2] - profiles[index].pavement.vertices[:, 2]
        if abs(delta).max(initial=0) <= CONTACT_TOLERANCE_M:
            continue
        if index not in stations:
            changed[index] = replace(
                owner, top=surface, solid=close_surface(surface, SLAB_DEPTH)
            )
            continue
        knots, basis = stations[index]
        offsets = lsqr(
            basis, delta, atol=1e-13, btol=1e-13, iter_lim=5 * basis.shape[1]
        )[0]
        if abs(basis @ offsets - delta).max() > CONTACT_TOLERANCE_M:
            return None
        deck_changes[_deck_key(owner)] = RoadDeckCorrection(
            owner.origin,
            owner.direction,
            knots,
            np.r_[0.0, 0.0, offsets, 0.0, 0.0],
            owner.deck_grade,
        )
    revised = tuple(
        replace(link, road=changed[index]) if index in changed else link
        for index, link in enumerate(retained, 1)
    )
    by_road = {id(old.road): new for old, new in zip(retained, revised, strict=True)}
    forks = tuple(
        replace(item, connection=by_road[id(item.connection.road)])
        for item in world.architecture.road_forks
    )
    return CoupledForkRepair(
        (*forks, new_fork),
        (*revised, connection),
        deck_changes,
        tuple(
            (changed.get(upper, owners[upper]), changed.get(lower, owners[lower]), area)
            for upper, lower, area in openings
        ),
    )


def fit_coupled_fork(
    source,
    world,
    layout,
    tags,
    ground,
    pavement,
    elevation,
    occupied,
    *,
    retained,
    sections,
    deadline,
):
    decks = tuple(record.deck for record in world.viaduct_surfaces)
    owners = (None, *(link.road for link in retained), *decks)
    existing_forks = {
        id(item.connection.road) for item in world.architecture.road_forks
    }
    if not existing_forks.issubset(id(link.road) for link in retained):
        return None
    deck_grades = {
        i: _deck_grade_limit(deck) for i, deck in enumerate(decks, len(retained) + 1)
    }
    adjustable = {
        0,
        *(i for i, limit in deck_grades.items() if limit is not None),
        *(
            i
            for i, link in enumerate(retained, 1)
            if id(link.road) in existing_forks and _adjustable_road(link.road)
        ),
    }
    scope = road_crossing_component(layout, retained, decks, adjustable)
    if not any(a.first == 0 and a.second in adjustable for a in scope.overlaps):
        return None
    coupled = {id(owners[i]) for i in scope.members if i and i in adjustable}
    span, cuts = prepare_road_connection(
        source,
        world,
        layout,
        tags,
        ground,
        pavement,
        elevation,
        occupied,
        observed_sections=sections,
        coupled_owners=coupled,
    )
    if span is None:
        return None
    seams = defaultdict(list)
    for join in scope.joins:
        seams[join.first].append(join.contact)
        seams[join.second].append(join.contact)
    profiles = {
        0: replace(
            span.profile,
            anchors=tuple(
                a
                for a in span.profile.anchors
                if not any(a.equals(edge) for edge in seams[0])
            ),
            adjustment_weight=NEW_FORK_ADJUSTMENT_WEIGHT,
        )
    }
    stations = {}
    budget = HeightBudget(time_limit_s=STACKED_ROAD_TIME_LIMIT_S)
    grade = GRADE_LIMITS[tags["class"]]
    vertices = len(span.profile.pavement.vertices)
    for i in scope.members[1:]:
        if monotonic() >= deadline:
            return None
        owner = owners[i]
        if isinstance(owner, Viaduct):
            profile, plate = _deck_surface(
                owner, seams[i], ground, deck_grades[i], budget
            )
            if profile is None:
                return None
            if plate is not None:
                stations[i] = plate
        else:
            profile = (
                _retained_surface(
                    owner.top, owner.axes, owner.ground_anchors, ground, grade
                )
                if i in adjustable
                else _fixed_surface(owner.top)
            )
        profiles[i] = profile
        vertices += len(profile.pavement.vertices)
        if vertices > budget.max_vertices:
            return None
    indices = {i: local for local, i in enumerate(scope.members)}
    openings = []
    layer = tags.get("layer", 1)
    for crossing in scope.overlaps:
        order = _crossing_order(
            crossing, owners, profiles, span.layout, layer, sections
        )
        if order is None:
            return None
        upper, lower = order
        area = crossing.area
        if isinstance(owners[lower], Viaduct):
            area = area.intersection(owners[lower].pavement)
        openings.extend(
            (upper, lower, part)
            for part in polygons(area)
            if part.area > CONTACT_TOLERANCE_M**2
        )
    if not openings:
        return None
    gap = DEFAULT_ROAD_CLEARANCE_M + SLAB_DEPTH + HEADROOM_ALLOWANCE_M
    fitted = fit_stacked_road_profiles(
        tuple(profiles[i] for i in scope.members),
        tuple(
            RoadOpening(indices[up], indices[low], area, gap)
            for up, low, area in openings
        ),
        ground,
        source,
        joins=tuple(
            replace(join, first=indices[join.first], second=indices[join.second])
            for join in scope.joins
        ),
        deadline=deadline,
    )
    if fitted is None:
        return None
    return _revise_profiles(
        span,
        dict(zip(scope.members, fitted, strict=True)),
        owners,
        profiles,
        stations,
        retained,
        world,
        cuts,
        sections,
        layer,
        openings,
    )
