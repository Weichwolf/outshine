"""Repair clearance between two installed viaducts and verify the emitted slabs."""

from collections import Counter
from dataclasses import dataclass, replace
from itertools import chain
from time import monotonic

import numpy as np
import shapely

from outshine.architecture.transport.deck_grades import RoadDeckCorrection, RoadDeckLift
from outshine.architecture.transport.heights import HeightBudget, _face_gradients
from outshine.architecture.transport.road_deck_clearance import fit_road_deck_clearance
from outshine.architecture.transport.road_grade_contacts import APPROACH_SLOPE_SAMPLE_M
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.viaducts import (
    DEFAULT_ROAD_CLEARANCE_M,
    SLAB_DEPTH,
)
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)

from .road_deck_repairs import HEADROOM_ALLOWANCE_M
from .road_overpass_replacements import _surface


def _key(deck):
    return deck.outline_id, deck.outline_layer


def _owned_surface(world, record, material, area, *, underside=False):
    part = record.faces.get(material)
    if part is None or material not in world:
        return None, shapely.Polygon()
    vertices, faces = map(np.asarray, world[material])
    return _surface(
        {material: (vertices, faces[part])}, material, area, underside=underside
    )


def _measured_headroom(world, upper, lower, area):
    roof, ceiling = _owned_surface(world, upper, "bridge deck", area, underside=True)
    floor, pavement = _owned_surface(world, lower, "road", area)
    if roof is None or floor is None:
        return np.empty((0, 2)), np.empty(0), shapely.Polygon()
    contact = polygonal_area(pavement.intersection(ceiling))
    xy, high, low = surface_overlay(roof, floor, contact)
    return xy, face_height(roof, high, xy) - face_height(floor, low, xy), contact


def _overhead_allowance(world, record):
    area = record.deck.footprint
    slab, _ = _owned_surface(world, record, "bridge deck", area, underside=True)
    roofs, _ = _surface(world, "bridge deck", area, underside=True)
    if slab is None or roofs is None:
        return None
    xy, above, below = surface_overlay(roofs, slab, area)
    height = face_height(roofs, above, xy) - face_height(slab, below, xy) - SLAB_DEPTH
    above = height > CONTACT_TOLERANCE_M
    if above.any():
        return xy[above], np.maximum(0, height[above] - DEFAULT_ROAD_CLEARANCE_M)
    return None


def _adjustable(deck):
    return (
        deck.outline_id is not None
        and (deck.deck_grade is None or isinstance(deck.deck_grade, RoadDeckLift))
        and not deck.pavement.is_empty
        and not (
            deck.prescribed_profile
            or deck.tracks
            or deck.walks
            or deck.shore_approaches
            or deck.stack_spacing is not None
            or deck.steel_truss
            or deck.stayed_spans
        )
    )


def _fixed_contacts(world, record, source, approaches, connections):
    deck = record.deck
    owned = [
        (axis, tags)
        for name, axis, tags in chain(source.features, source.viaduct_context)
        if name == "transportation" and id(axis) in deck.carriageways
    ]
    grade = min(
        (GRADE_LIMITS.get(tags.get("class"), np.inf) for _, tags in owned),
        default=np.inf,
    )
    if not np.isfinite(grade):
        return None, ()
    crossing = deck.footprint
    connections = [
        contact.edge
        for link in connections
        for contact in link.contacts
        if contact.matches_deck(deck)
    ]
    ends = [
        shapely.Point(point)
        for axis, _ in owned
        for point in (axis.coords[0], axis.coords[-1])
        if crossing.dwithin(shapely.Point(point), APPROACH_SLOPE_SAMPLE_M)
    ]
    buildings = [
        part.intersection(crossing)
        for part in world.architecture.building_footprints
        if part.intersects(crossing)
    ]
    return grade, (
        *deck.guard_contacts,
        *connections,
        *ends,
        *buildings,
        *(end.deck_contact for end in approaches if _key(end.span) == _key(deck)),
    )


@dataclass(frozen=True, slots=True)
class ViaductHeadroomRepair:
    key: tuple[int, int]
    profile: RoadDeckCorrection
    crossings: tuple[tuple[tuple[int, int], shapely.Geometry], ...]
    maximum_grade: float

    def apply(self, decks, approaches):
        revised = {
            id(deck): replace(deck, deck_grade=self.profile)
            for deck in decks
            if _key(deck) == self.key
        }
        return (
            tuple(revised.get(id(deck), deck) for deck in decks),
            tuple(
                replace(end, span=revised[id(end.span)])
                if id(end.span) in revised
                else end
                for end in approaches
            ),
        )

    def accepts(self, world):
        records = {_key(item.deck): item for item in world.viaduct_surfaces}
        if (upper := records.get(self.key)) is None:
            return False
        top, _ = _owned_surface(world, upper, "road", upper.deck.pavement)
        if top is None:
            return False
        slopes = _face_gradients(top.vertices[:, :2], top.triangles, top.vertices[:, 2])
        steepest = np.linalg.norm(slopes, axis=1).max()
        if not steepest <= self.maximum_grade + CONTACT_TOLERANCE_M:
            return False
        for key, area in self.crossings:
            if (lower := records.get(key)) is None:
                return False
            _, gaps, covered = _measured_headroom(world, upper, lower, area)
            if (
                not len(gaps)
                or gaps.min() < DEFAULT_ROAD_CLEARANCE_M - CONTACT_TOLERANCE_M
                or not covered.buffer(CONTACT_TOLERANCE_M).covers(area)
            ):
                return False
        return True


def viaduct_headroom_repairs(source, world, decks, approaches, connections):
    installed = world.viaduct_surfaces
    keys = Counter(map(_key, decks))
    rendered = Counter(_key(record.deck) for record in installed)
    index = shapely.STRtree([record.deck.pavement for record in installed])
    deadline = monotonic() + HeightBudget().time_limit_s
    for upper in installed:
        if monotonic() >= deadline:
            return
        deck = upper.deck
        key = _key(deck)
        if keys[key] != 1 or rendered[key] != 1 or not _adjustable(deck):
            continue
        crossings, xy, minimum = [], [], []
        for j in sorted(index.query(deck.footprint, "intersects")):
            lower = installed[j]
            supported = _key(lower.deck)
            if (
                lower.deck.outline_id is None
                or lower.deck.outline_layer >= deck.outline_layer
                or rendered[supported] != 1
            ):
                continue
            area = polygonal_area(deck.footprint.intersection(lower.deck.pavement))
            if area.area <= CONTACT_TOLERANCE_M**2:
                continue
            points, gaps, covered = _measured_headroom(world, upper, lower, area)
            if not len(gaps) or not 0 < gaps.min() < DEFAULT_ROAD_CLEARANCE_M:
                continue
            crossings.append((supported, covered))
            xy.append(points)
            minimum.append(DEFAULT_ROAD_CLEARANCE_M + HEADROOM_ALLOWANCE_M - gaps)
        if not crossings:
            continue
        grade, fixed = _fixed_contacts(world, upper, source, approaches, connections)
        if grade is None:
            continue
        profile = fit_road_deck_clearance(
            deck,
            (np.concatenate(xy), np.concatenate(minimum)),
            grade,
            maximum=_overhead_allowance(world, upper),
            fixed_contacts=fixed,
            deadline=deadline,
        )
        if profile is not None:
            yield ViaductHeadroomRepair(key, profile, tuple(crossings), grade)
