"""A straight bridge's bearing line and deck grade from its mapped shore contacts."""

from dataclasses import dataclass, replace
from math import ceil, sqrt

import numpy as np
import shapely
from shapely.geometry import LineString
from shapely.ops import substring

from outshine.water.navigation import NavigationProfile

from .balanced_cantilever import BalancedCantilever
from .bridgehead_recipe import BridgeheadRecipe

WATERWAY_HEADROOM_M = 6.0
DECK_PROFILE_ERROR_M = 0.005


@dataclass(frozen=True, slots=True)
class StairRampRetrofit:
    width_m: float
    risers_per_flight: int
    tread_grade: float
    plate_grade: float

    def __post_init__(self):
        if (
            not np.isfinite([self.width_m, self.tread_grade, self.plate_grade]).all()
            or self.width_m <= 0
            or type(self.risers_per_flight) is not int
            or self.risers_per_flight < 1
            or not 0 <= self.tread_grade < self.plate_grade < 1
        ):
            raise ValueError("invalid stair ramp retrofit dimensions")


@dataclass(frozen=True, slots=True)
class WaterBridgeProfile:
    approach_grade: float | None = None
    vertical_radius_m: float | None = None
    cantilever: BalancedCantilever | None = None
    road_access: BridgeheadRecipe | None = None
    navigation: NavigationProfile | None = None
    stair_retrofit: StairRampRetrofit | None = None
    stone_faced_arch: bool = False
    stone_balustrade: bool = False
    deck_grade: float | None = None
    arch_centres: int = 1


def water_bridge_profiles_by_outline(records):
    profiles = {}
    for record in records:
        way = record["osm_way"]
        if (
            type(way["id"]) is not int
            or way["id"] <= 0
            or way["tags"].get("man_made") != "bridge"
            or not record["references"]
        ):
            raise ValueError("bridge fitting requires an evidenced outline and profile")
        gradient = record.get("approach_grade")
        radius = record.get("vertical_radius_m")
        if gradient is not None or radius is not None:
            if gradient is None or radius is None:
                raise ValueError("bridge camber requires both grade and radius")
            gradient, radius = float(gradient), float(radius)
            if (
                not np.isfinite([gradient, radius]).all()
                or not 0 < gradient < 1
                or radius <= 0
            ):
                raise ValueError("bridge camber requires a valid grade and radius")
        identifier = way["id"] * 10 + 2
        cantilever = record.get("balanced_cantilever")
        road_access = record.get("road_access")
        navigation = record.get("navigation")
        retrofit = record.get("stair_retrofit")
        stone_faced_arch = record.get("stone_faced_arch", False)
        stone_balustrade = record.get("stone_balustrade", False)
        if any(
            type(stone) is not bool for stone in (stone_faced_arch, stone_balustrade)
        ):
            raise ValueError("bridge arch and balustrade options require booleans")
        arch_centres = record.get("arch_centres", 1)
        if (
            type(arch_centres) is not int
            or arch_centres not in (1, 3)
            or (arch_centres == 3 and not stone_faced_arch)
        ):
            raise ValueError("a stone arch can use one or three centres")
        design = BalancedCantilever(**cantilever) if cantilever else None
        deck_grade = record.get("deck_grade")
        if deck_grade is not None:
            deck_grade = float(deck_grade)
            if not np.isfinite(deck_grade) or abs(deck_grade) >= 1:
                raise ValueError("provide a finite deck chord grade")
        if gradient is None and (
            not (
                navigation
                or retrofit
                or stone_faced_arch
                or stone_balustrade
                or deck_grade is not None
                or design
            )
            or (design is not None and not design.use_mapped_deck)
            or road_access
        ):
            raise ValueError("supply navigation or an evidenced bridge profile")
        profile = WaterBridgeProfile(
            gradient,
            radius,
            design,
            BridgeheadRecipe(**road_access) if road_access else None,
            NavigationProfile(**navigation) if navigation else None,
            StairRampRetrofit(**retrofit) if retrofit else None,
            stone_faced_arch,
            stone_balustrade,
            deck_grade,
            arch_centres,
        )
        if profiles.setdefault(identifier, profile) != profile:
            raise ValueError(f"Conflicting water bridge profiles for way {way['id']}")
    return profiles


@dataclass(frozen=True)
class WaterSpan:
    origin: np.ndarray
    direction: np.ndarray
    length: float
    elevation: float
    grade: float
    crown: tuple[float, float, float] | None = None

    def height(self, xy):
        station = (xy - self.origin) @ self.direction
        if self.crown is None:
            return self.elevation + station * self.grade
        centre, gradient, radius = self.crown
        delta = station - centre
        half = gradient * radius
        return (
            self.elevation
            + gradient * centre
            - np.where(
                np.abs(delta) <= half,
                gradient * half / 2 + delta**2 / (2 * radius),
                gradient * np.abs(delta),
            )
        )

    def grade_at(self, xy):
        if self.crown is None:
            return self.grade
        centre, gradient, radius = self.crown
        station = (xy - self.origin) @ self.direction
        return np.clip((centre - station) / radius, -gradient, gradient)

    def deck_breaks(self):
        if self.crown is None:
            return np.empty(0)
        centre, gradient, radius = self.crown
        half = gradient * radius
        pitch = sqrt(8 * radius * DECK_PROFILE_ERROR_M)
        return np.linspace(centre - half, centre + half, ceil(2 * half / pitch) + 1)


def fit_camber(span, gradient, radius):
    if not np.isfinite([gradient, radius]).all() or gradient <= 0 or radius <= 0:
        raise ValueError("bridge camber requires a positive grade and vertical radius")
    centre = span.length * (1 + span.grade / gradient) / 2
    half = gradient * radius
    if centre <= half or span.length - centre <= half:
        return None
    return replace(span, crown=(centre, gradient, radius))


def crosses_water(line, water):
    wet_length = line.intersection(water).length
    return wet_length > 0 and (
        wet_length >= line.length / 2
        or water.covers(line.interpolate(0.5, normalized=True))
    )


def _bank_tail(end, approaches, water, width, contact):
    if not water.intersects(contact):
        return np.empty((0, 2))
    tails = {}
    for approach in approaches:
        if approach.coords[-1] == end:
            approach = shapely.reverse(approach)
        prefix = substring(approach, 0, min(2 * width, approach.length))
        dry = [
            part
            for part in shapely.get_parts(prefix.difference(water))
            if part.geom_type == "LineString" and part.length > 1e-5
        ]
        if not dry:
            continue
        first = min(
            dry, key=lambda part: approach.project(shapely.Point(part.coords[0]))
        )
        start, stop = sorted(
            approach.project(shapely.Point(xy))
            for xy in (first.coords[0], first.coords[-1])
        )
        tail = substring(approach, 0, min(start + width / 2, (start + stop) / 2))
        tails[tail.wkb] = np.asarray(tail.coords)[1:]
    return next(iter(tails.values())) if len(tails) == 1 else None


def fit_connected_span(route, landings, width, water, terrain, *, full_width=False):
    def tail(index, neighbor):
        end = route.coords[index]
        contact = shapely.Point(end)
        if full_width:
            dx, dy = np.subtract(route.coords[neighbor], end)
            length = np.hypot(dx, dy)
            if length:
                side = np.array([-dy, dx]) * (width / 2 / length)
                contact = LineString([end - side, end + side])
        return _bank_tail(end, landings[end], water, width, contact)

    first, last = tail(0, 1), tail(-1, -2)
    if first is None or last is None:
        return None
    axis = np.vstack((first[::-1], route.coords, last))
    chord = axis[-1] - axis[0]
    length = np.linalg.norm(chord)
    if length == 0:
        return None
    direction = chord / length
    if np.any(np.diff(np.asarray(route.coords), axis=0) @ direction <= 0):
        return None
    heights = terrain(axis[[0, -1]])
    if not np.isfinite(heights).all():
        return None
    span = WaterSpan(
        axis[0], direction, length, heights[0], (heights[1] - heights[0]) / length
    )
    return LineString(axis), span


def solve_water_span(footprint, routes, water, terrain):
    """Fit a single bank-to-bank deck; leave branching or incomplete crossings unresolved."""
    tracks = [
        part
        for route in routes
        for part in shapely.get_parts(route.intersection(footprint))
        if part.geom_type == "LineString" and part.length > 0
    ]
    if not tracks or not footprint.intersects(water):
        return None
    path = max(tracks, key=lambda line: line.length)
    ends = np.asarray(path.coords)[[0, -1]]
    chord = ends[1] - ends[0]
    length = np.linalg.norm(chord)
    if length < 0.95 * path.length:
        return None
    axis = chord / length
    centre = ends.mean(axis=0)
    diagonal = np.linalg.norm(np.subtract(footprint.bounds[2:], footprint.bounds[:2]))
    bearing = LineString([centre - diagonal * axis, centre + diagonal * axis])
    chords = [
        part
        for part in shapely.get_parts(footprint.intersection(bearing))
        if part.geom_type == "LineString"
        and part.intersects(
            path.interpolate(0.5, normalized=True).buffer(0.05 * path.length)
        )
    ]
    if len(chords) != 1:
        return None
    line = chords[0]
    if not crosses_water(line, water):
        return None
    ends = np.asarray(line.coords)[[0, -1]]
    length = line.length
    axis = (ends[1] - ends[0]) / length
    # Buffered vector shorelines can run past the deck boundary. Seek dry land
    # along its approaches, within one deck width on each side.
    width = footprint.area / length
    probes = np.linspace(0, width, 17)
    contacts = []
    for end, direction in zip(ends, [-axis, axis], strict=True):
        points = end + probes[:, None] * direction
        dry = ~shapely.intersects_xy(water, *points.T)
        if not dry.any():
            return None
        contacts.append(points[np.argmax(dry)])
    heights = terrain(np.asarray(contacts))
    if not np.isfinite(heights).all():
        return None
    run = np.dot(contacts[1] - contacts[0], axis)
    grade = float((heights[1] - heights[0]) / run)
    elevation = float(heights[0] + np.dot(ends[0] - contacts[0], axis) * grade)
    return WaterSpan(ends[0], axis, length, elevation, grade)
