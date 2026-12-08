from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.polygons import polygonal_area
from outshine.terrain.ground_surface import route_area

from .passage_pavement import MAXIMUM_GRADE
from .route_graph import NON_PUBLIC

BOARDING_LENGTH_M = 8.0
APRON_LENGTH_M = 5.0
PLATFORM_LENGTH_M = BOARDING_LENGTH_M + 2 * APRON_LENGTH_M
STOP_REACH_M = 3.0
WALK_REAR_WIDTH_M = 1.1
MAXIMUM_FRONT_REACH_M = 7.0
KERB_M = 0.18
KERB_RANGE_M = (0.10, 0.30)
OVERLAY_TOLERANCE_M = 2e-6
PEDESTRIAN_HEADROOM_M = 2.7


@dataclass(frozen=True, slots=True)
class BusPlatform:
    footprint: shapely.Polygon
    boarding_edges: tuple[shapely.LineString, ...]
    deck_floor: object
    origin: np.ndarray
    direction: np.ndarray
    elevation: float
    grade: float
    source_way: int
    source_layer: int
    deck_breaks: tuple[shapely.LineString, ...] = ()

    def heights(self, xy):
        stage = (xy - self.origin) @ self.direction
        inset = PLATFORM_LENGTH_M / 2 - abs(stage)
        mix = np.clip(inset / APRON_LENGTH_M, 0, 1)
        base = self.deck_floor(xy)
        return base + mix * (self.elevation + stage * self.grade - base)

    @property
    def breaks(self):
        across = self.direction[::-1] * [-1, 1]
        side = (shapely.get_coordinates(self.footprint) - self.origin) @ across
        ends = self.origin + np.outer([side.min() - 1, side.max() + 1], across)
        landings = shapely.linestrings(
            [
                ends + offset * self.direction
                for offset in (-BOARDING_LENGTH_M / 2, BOARDING_LENGTH_M / 2)
            ]
        )
        return (*landings, *self.deck_breaks)


def _bus_stops(features):
    for name, geometry, tags in features:
        if (
            name == "poi"
            and geometry.geom_type == "Point"
            and (
                tags.get("subclass") == "bus_stop" or tags.get("highway") == "bus_stop"
            )
        ):
            yield geometry


def _platform_spines(features, deck):
    for name, geometry, tags in features:
        if (
            name != "transportation"
            or tags.get("class") != "path"
            or tags.get("subclass") not in {"pedestrian", "footway"}
            or tags.get("layer", 0) <= 0
            or tags.get("id") is None
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or not geometry.geom_type.endswith("LineString")
            or not geometry.intersects(deck)
        ):
            continue
        for part in shapely.get_parts(geometry.intersection(deck)):
            if (
                part.geom_type == "LineString"
                and part.length >= PLATFORM_LENGTH_M
                and part.is_simple
            ):
                yield shapely.normalize(part), tags["id"], tags["layer"]


def _platform_envelope(spine, pavement, deck):
    xy = shapely.line_interpolate_point(spine, np.linspace(0, spine.length, 19))
    front = shapely.get_coordinates(
        shapely.get_point(shapely.shortest_line(xy, pavement), -1)
    )
    xy = shapely.get_coordinates(xy)
    side = front - xy
    reach = np.linalg.norm(side, axis=1)
    tangent = np.gradient(xy, axis=0)
    skew = abs(np.sum(side * tangent, axis=1))
    if (
        (reach < WALK_REAR_WIDTH_M).any()
        or (reach > MAXIMUM_FRONT_REACH_M).any()
        or (skew > 0.35 * reach * np.linalg.norm(tangent, axis=1)).any()
    ):
        return None
    normal = side / reach[:, None]
    inner = front + 0.05 * normal
    outer = xy - WALK_REAR_WIDTH_M * normal
    outline = shapely.Polygon(np.r_[outer, inner[::-1]])
    if not outline.is_valid:
        return None
    area = polygonal_area(outline.intersection(deck).difference(pavement))
    if area.geom_type != "Polygon" or not area.buffer(OVERLAY_TOLERANCE_M).covers(
        route_area(substring(spine, 0.25, spine.length - 0.25), 1.8)
    ):
        return None
    return area, xy, front


def _platform_deck_breaks(deck, area):
    profile = deck.deck_grade
    if profile is None:
        return ()
    normal = profile.direction[::-1] * [-1, 1]
    xy = shapely.get_coordinates(area) - profile.origin
    side, run = xy @ normal, xy @ profile.direction
    offsets = profile.deck_breaks()
    edges = profile.origin + np.outer([side.min() - 1, side.max() + 1], normal)
    return tuple(
        shapely.LineString(edges + at * profile.direction)
        for at in offsets[(run.min() < offsets) & (offsets < run.max())]
    )


def _fit_bus_platform(spine, source, layer, stop, deck):
    half = PLATFORM_LENGTH_M / 2
    station = np.clip(spine.project(stop), half, spine.length - half)
    part = substring(spine, station - half, station + half)
    envelope = _platform_envelope(part, deck.pavement, deck.footprint)
    if envelope is None:
        return None
    area, centre, front = envelope
    if not area.buffer(STOP_REACH_M).covers(stop):
        return None
    origin = centre[len(centre) // 2]
    direction = centre[-1] - centre[0]
    direction /= np.linalg.norm(direction)
    marks = (front - origin) @ direction
    core = abs(marks) < BOARDING_LENGTH_M / 2 + 0.4
    if np.count_nonzero(core) < 2:
        return None
    levels = deck.height(front[core])
    span = np.ptp(marks[core])
    if span < BOARDING_LENGTH_M / 2 or not np.isfinite(levels).all():
        return None
    grade = np.clip((levels[-1] - levels[0]) / span, -MAXIMUM_GRADE, MAXIMUM_GRADE)
    offset = levels - grade * marks[core]
    low, high = offset.max() + KERB_RANGE_M[0], offset.min() + KERB_RANGE_M[1]
    if low > high:
        return None
    elevation = float(np.clip(np.median(offset) + KERB_M, low, high))
    front_line = shapely.LineString(front[core])
    contact = area.boundary.intersection(deck.pavement.buffer(OVERLAY_TOLERANCE_M))
    merged = shapely.line_merge(
        contact.intersection(front_line.buffer(0.15, cap_style="flat"))
    )
    boarding = tuple(
        part
        for part in shapely.get_parts(merged)
        if part.geom_type == "LineString" and part.length > 0.05
    )
    if sum(part.length for part in boarding) < BOARDING_LENGTH_M - 1.0:
        return None
    return BusPlatform(
        area,
        boarding,
        deck.height,
        origin,
        direction,
        elevation,
        float(grade),
        source,
        layer,
        _platform_deck_breaks(deck, area),
    )


def _clears_structure(platform, volumes, index):
    footprint = platform.footprint
    for n in index.query(footprint, "intersects"):
        volume = volumes[n]
        overlap = footprint.intersection(volume.footprint)
        if overlap.area <= 1e-6:
            continue
        xy = shapely.get_coordinates(shapely.segmentize(overlap, 0.5))
        floor = platform.heights(xy)
        if (
            volume.top > floor.min()
            and volume.bottom < floor.max() + PEDESTRIAN_HEADROOM_M
        ):
            return False
    return True


def _clears_decks(platform, owner, decks, index):
    for n in index.query(platform.footprint, "intersects"):
        deck = decks[n]
        if deck is owner:
            continue
        overlap = platform.footprint.intersection(deck.footprint)
        if overlap.area <= 1e-6:
            continue
        xy = shapely.get_coordinates(shapely.segmentize(overlap, 0.5))
        floor = platform.heights(xy)
        if np.any(
            (deck.height(xy) > floor)
            & (deck.soffit(xy) < floor + PEDESTRIAN_HEADROOM_M)
        ):
            return False
    return True


def plan_bus_platforms(decks, features, occupied, *, reserved=None):
    carriers = tuple(
        deck
        for deck in decks
        if ("busway", deck.carriageway_layer) in deck.carriageway_uses
        and not deck.tracks
        and not deck.shore_approaches
    )
    if not carriers:
        return {}
    stops = tuple(sorted(set(_bus_stops(features)), key=lambda point: point.wkb))
    if not stops:
        return {}
    occupied = occupied() if callable(occupied) else occupied
    index = shapely.STRtree([volume.footprint for volume in occupied])
    outlines = shapely.STRtree([deck.footprint for deck in carriers])
    support = shapely.STRtree([deck.footprint for deck in decks])
    spines = {}
    claims = {}
    reserved = reserved or {}
    for stop in stops:
        matched = []
        for n in sorted(outlines.query(stop, "covered_by")):
            deck = carriers[n]
            if n not in spines:
                spines[n] = tuple(_platform_spines(features, deck.footprint))
            candidates = sorted(
                {
                    (spine.distance(stop), way, layer, spine.wkb, spine)
                    for spine, way, layer in spines[n]
                    if spine.dwithin(stop, STOP_REACH_M)
                },
                key=lambda item: item[:4],
            )
            if not candidates or (
                len(candidates) > 1 and candidates[1][0] - candidates[0][0] < 0.20
            ):
                continue
            _, way, layer, _, spine = candidates[0]
            platform = _fit_bus_platform(spine, way, layer, stop, deck)
            blocked = shapely.union_all(
                [
                    *(walk for _, walk in deck.walks),
                    *(other.footprint for other in claims.get(n, ())),
                    *reserved.get(id(deck), ()),
                ]
            )
            if (
                platform is not None
                and platform.footprint.intersection(blocked).area <= 1e-6
                and _clears_structure(platform, occupied, index)
                and _clears_decks(platform, deck, decks, support)
            ):
                matched.append((n, platform))
        if len(matched) == 1:
            ((n, platform),) = matched
            claims.setdefault(n, []).append(platform)
    return {id(carriers[n]): tuple(platforms) for n, platforms in claims.items()}
