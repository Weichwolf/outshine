"""Fit the circulation surfaces and steelwork of an evidenced cantilever bridge."""

from dataclasses import dataclass, fields, replace
from itertools import pairwise
from math import ceil

import numpy as np
import shapely

from outshine.geometry.mesh_members import rectangular_member

MAIN_MEMBER_FACTOR = 1.65
PAINTED_STEEL = "painted bridge steel"


@dataclass(frozen=True, slots=True)
class BalancedCantilever:
    main_span_m: float
    suspended_span_m: float
    tower_height_m: float
    tower_top_spacing_m: float
    carriageway_m: float
    footway_m: float
    headroom_m: float
    foundation_length_m: float
    foundation_width_m: float
    hanger_pairs: int
    use_mapped_deck: bool = False

    def __post_init__(self):
        dimensions = [
            getattr(self, item.name)
            for item in fields(self)
            if item.name != "use_mapped_deck"
        ]
        if (
            not np.isfinite(dimensions).all()
            or min(dimensions) <= 0
            or self.suspended_span_m >= self.main_span_m
            or self.foundation_length_m >= self.main_span_m - self.suspended_span_m
            or self.foundation_width_m < self.footway_inset * 2
            or self.tower_height_m <= 2 * self.headroom_m
            or type(self.hanger_pairs) is not int
            or self.hanger_pairs > 256
            or type(self.use_mapped_deck) is not bool
            or (
                self.use_mapped_deck
                and self.foundation_width_m >= 4 * self.truss_seat_m
            )
        ):
            raise ValueError("invalid balanced cantilever dimensions")

    @property
    def steel_band(self):
        return self.carriageway_m * 0.085

    @property
    def footway_inset(self):
        return self.carriageway_m / 2 + self.steel_band

    @property
    def truss_seat_m(self):
        return self.footway_inset - self.steel_band / 2


def deck_band(span, start, stop, left, right):
    across = span.direction[::-1] * [-1, 1]
    along = np.array([start, stop, stop, start])[:, None] * span.direction
    across = np.array([left, left, right, right])[:, None] * across
    return shapely.Polygon(span.origin + along + across)


def cantilever_deck_outline(span, design):
    outer = design.footway_inset + design.footway_m + 0.22
    return deck_band(span, 0, span.length, -outer, outer)


def cantilever_surfaces(span, design, footprint, buildings, height):
    arm = (span.length - design.main_span_m) / 2
    if arm <= design.foundation_length_m / 2:
        return None
    foundations = list(cantilever_foundations(span, design))
    bearings = shapely.get_coordinates(shapely.centroid(foundations))
    if not np.isfinite(height(bearings)).all():
        return None
    half = design.carriageway_m / 2
    inner, outer = design.footway_inset, design.footway_inset + design.footway_m
    paved = deck_band(span, 0, span.length, -half, half)
    walks = shapely.union_all(
        [
            deck_band(span, 0, span.length, -outer, -inner),
            deck_band(span, 0, span.length, inner, outer),
        ]
    )
    extension = cantilever_deck_outline(span, design)
    added = extension.difference(footprint)
    shapely.prepare(added)
    if any(
        added.intersects(shape)
        and shapely.make_valid(shape).intersection(added).area > 1e-6
        for shape in buildings
    ):
        return None
    deck = footprint.union(extension)
    if deck.geom_type != "Polygon":
        return None
    return deck, paved, walks


def fit_mapped_cantilever(span, design, footprint, occupied, below, height):
    along = (span.length - design.main_span_m) / 2
    if along <= design.foundation_length_m / 2:
        return None
    lateral = span.direction[::-1] * [-1, 1]
    limits = (shapely.get_coordinates(footprint) - span.origin) @ lateral
    span = replace(
        span, origin=span.origin + (limits.min() + limits.max()) * 0.5 * lateral
    )
    half = design.steel_band * MAIN_MEMBER_FACTOR / 4
    seats = shapely.union_all(
        [
            deck_band(span, 0, span.length, seat - half, seat + half)
            for seat in (-design.truss_seat_m, design.truss_seat_m)
        ]
    )
    if seats.intersection(occupied).area > 2e-6:
        return None
    foundations = tuple(cantilever_foundations(span, design))
    if any(pier.intersection(below).area > 2e-6 for pier in foundations):
        return None
    bearings = shapely.get_coordinates(shapely.centroid(foundations))
    return span if np.isfinite(height(bearings)).all() else None


def _stations(span, design):
    centre = span.length / 2
    towers = centre + design.main_span_m / 2 * np.array([-1, 1])
    tips = centre + design.suspended_span_m / 2 * np.array([-1, 1])
    joints = np.r_[0, towers[0], tips, towers[1], span.length]
    pitch = design.main_span_m / (design.hanger_pairs + 1)
    bays = [
        np.linspace(left, right, ceil((right - left) / pitch) + 1)
        for left, right in pairwise(joints)
    ]
    return towers, tips, np.r_[0, *[bay[1:] for bay in bays]]


def _draw_panels(steel, top, bottom, half_band):
    for i, (a, b) in enumerate(pairwise(top)):
        c, d = bottom[i : i + 2]
        steel(a, b, half_band * 1.35)
        steel(c, d, half_band * 1.25)
        steel(a, c, half_band * 0.65)
        steel(a if i % 2 == 0 else b, d if i % 2 == 0 else c, half_band)


def draw_cantilever_steel(meshes, span, design, thickness, *, approaches_owned=False):
    centre = span.length / 2
    lateral = span.direction[::-1] * [-1, 1]
    transverse = np.r_[lateral, 0.0]
    towers, tips, stations = _stations(span, design)
    if approaches_owned:
        stations = stations[(stations >= towers[0]) & (stations <= towers[1])]
    tower_top = design.tower_height_m - thickness
    half_band = design.steel_band / 2
    seat = design.truss_seat_m
    roof = design.headroom_m + 1.5
    reach = [0, centre - tips[0], centre - towers[0], centre]
    distance = abs(stations - centre)
    upper = np.interp(distance, reach, [roof * 1.65, roof * 1.8, tower_top, 3.0])
    lower = np.interp(distance, reach, [1.25, 1.7, tower_top * 0.37, 0.0])
    material = PAINTED_STEEL if design.use_mapped_deck else "bridge metal"

    def point(station, cross, rise):
        xy = span.origin + station * span.direction + cross * lateral
        return np.r_[xy, span.height(xy) + rise]

    def steel(a, b, width, axis=transverse):
        rectangular_member(meshes, a, b, axis, width, width, material)

    for side in (-1, 1):
        x = seat * side
        for tower in towers:
            shoulder = point(tower, x, roof)
            steel(point(tower, x, -thickness), shoulder, half_band * MAIN_MEMBER_FACTOR)
            cap = point(tower, side * design.tower_top_spacing_m / 2, tower_top)
            steel(shoulder, cap, half_band * MAIN_MEMBER_FACTOR)
        top = [point(s, x, z) for s, z in zip(stations, upper, strict=True)]
        bottom = [point(s, x, z) for s, z in zip(stations, lower, strict=True)]
        _draw_panels(steel, top, bottom, half_band)
        for s in np.linspace(*towers, design.hanger_pairs + 2)[1:-1]:
            height = np.interp(abs(s - centre), reach, [1.25, 1.7, tower_top * 0.37, 0])
            steel(point(s, x, -thickness / 2), point(s, x, height), half_band * 0.4)
    for s, height in zip(stations, upper, strict=True):
        if height >= roof:
            steel(
                point(s, -seat, height),
                point(s, seat, height),
                half_band * 1.2,
                np.r_[span.direction, 0.0],
            )


def draw_cantilever_arm(meshes, span, design, thickness, bank, bearing_heights):
    towers, _, stations = _stations(span, design)
    tower = towers[bank]
    stations = (
        stations[stations <= tower] if bank == 0 else stations[stations >= tower][::-1]
    )
    lateral = span.direction[::-1] * [-1, 1]
    transverse = np.r_[lateral, 0.0]
    tower_top = design.tower_height_m - thickness
    half_band = design.steel_band / 2
    from_tower = (stations - tower) / (stations[0] - tower)
    upper = tower_top * (1 - from_tower) + 3.0 * from_tower
    lower = tower_top * 0.37 * (1 - from_tower)
    sections = []

    def steel(a, b, width, axis=transverse):
        rectangular_member(meshes, a, b, axis, width, width, "bridge metal")

    for side, bearing in zip((-1, 1), bearing_heights, strict=True):
        xy = (
            span.origin
            + stations[:, None] * span.direction
            + side * design.truss_seat_m * lateral
        )
        datum = span.height(xy)
        datum += (bearing - datum[0]) * from_tower
        top = np.c_[xy, datum + upper]
        bottom = np.c_[xy, datum + lower]
        _draw_panels(steel, top, bottom, half_band)
        sections.append(top)
    for a, b, rise in zip(sections[0][:-1], sections[1][:-1], upper[:-1], strict=True):
        if rise >= design.headroom_m + 1.5:
            steel(a, b, half_band * 1.2, np.r_[span.direction, 0.0])


def cantilever_foundations(span, design):
    towers, _, _ = _stations(span, design)
    half_width = design.foundation_width_m / 2
    half_length = design.foundation_length_m / 2
    bands = ((-half_width, half_width),)
    if design.use_mapped_deck:
        inner = 2 * design.truss_seat_m - half_width
        bands = ((-half_width, -inner), (inner, half_width))
    for tower in towers:
        for left, right in bands:
            yield deck_band(span, tower - half_length, tower + half_length, left, right)
