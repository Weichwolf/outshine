"""Grade terrain into the mapped WGS84 water contact."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely

from outshine.geometry.polygons import polygons

from .channel_shore import ChannelShore

SHORE_REACH_M = 14.0
CONTACT_TOLERANCE_M = 2e-6
RETAINING_SETBACK_M = 9.0
REVETMENT_TRANSITION_M = 3.0
NATURAL_BANK_GRADE = 0.55
MINIMUM_RETAINED_RISE_M = 0.45
STEEP_BANK_CONTACT_M = 2.5


def surveyed_influence(distance, broad, rise, confidence, rim_rise=None, bank_grade=None):
    grade = rise / np.maximum(distance, STEEP_BANK_CONTACT_M)
    steep = smoothstep(np.clip(2 * grade / NATURAL_BANK_GRADE - 1, 0, 1))
    narrow = 1 - smoothstep(np.clip(distance / STEEP_BANK_CONTACT_M, 0, 1))
    measured = broad
    if rim_rise is not None and bank_grade is not None:
        # Size the shoreward correction at the natural grade for the
        # measured rim mismatch. Keep the broad lift of a submerged bank.
        reach = np.clip(
            1.5 * abs(rim_rise) / NATURAL_BANK_GRADE,
            STEEP_BANK_CONTACT_M, SHORE_REACH_M,
        )
        cliff = smoothstep(np.clip(2 * bank_grade / NATURAL_BANK_GRADE - 1, 0, 1))
        reach += cliff * (SHORE_REACH_M - reach)
        measured = np.where(
            np.isfinite(rim_rise) & (rise >= 0),
            1 - smoothstep(np.clip(distance / reach, 0, 1)), broad,
        )
    surveyed = measured + steep * (narrow - measured)
    return broad + confidence * (surveyed - broad)


def surveyed_bank_profile(sample, points, rim, confidence):
    """Measure the landward grade of the native bank before choosing a taper."""
    rim_height = np.full(len(points), np.nan)
    grade = np.full(len(points), np.inf)
    direction = points - rim
    distance = np.linalg.norm(direction, axis=1)
    measured = (confidence > 0) & (distance > CONTACT_TOLERANCE_M)
    if not measured.any():
        return rim_height, grade
    foot = rim[measured]
    direction = direction[measured] / distance[measured, None]
    rim_height[measured] = sample(foot)
    ranges = np.array([STEEP_BANK_CONTACT_M, 6.0])
    probes = foot[:, None] + ranges[:, None] * direction[:, None]
    height = sample(probes.reshape(-1, 2)).reshape(-1, len(ranges))
    grades = abs(height - rim_height[measured, None]) / ranges
    grade[measured] = np.max(np.where(np.isfinite(grades), grades, np.inf), axis=1)
    return rim_height, grade


def bank_reservations(obstacles, water):
    """Keep whole obstacles within one bank reach plus one protection reach."""
    parts = shapely.get_parts(obstacles)
    index = shapely.STRtree(parts)
    _, hits = index.query(
        water, predicate="dwithin", distance=2 * SHORE_REACH_M + CONTACT_TOLERANCE_M
    )
    return parts[np.unique(hits)]


@dataclass(frozen=True)
class ShoreProtection:
    footprint: shapely.Geometry

    def __post_init__(self):
        if self.footprint.geom_type not in ("Polygon", "MultiPolygon"):
            areas = shapely.union_all(tuple(polygons(self.footprint)))
            object.__setattr__(self, "footprint", areas)

    @cached_property
    def index(self):
        shapely.prepare(self.footprint)
        index, _ = segment_index((self.footprint.boundary,))
        return index

    def weight(self, points, xy, distance):
        weights = np.ones(len(points))
        if not len(self.index):
            return weights
        inside = shapely.contains_xy(self.footprint, *xy.T)
        weights[inside] = 0
        outside = np.flatnonzero(~inside)
        matched, clearance = self.index.query_nearest(
            points[outside],
            max_distance=SHORE_REACH_M,
            all_matches=False,
            return_distance=True,
        )
        clearance[clearance <= CONTACT_TOLERANCE_M] = 0
        active = outside[matched[0]]
        span = clearance + distance[active]
        protection = np.divide(clearance, span, out=np.zeros_like(span), where=span > 0)
        fade = smoothstep(clearance / SHORE_REACH_M)
        weights[active] = fade + (1 - fade) * smoothstep(protection)
        return weights


@dataclass(frozen=True)
class ShoreGrade:
    bodies: tuple
    contacts: tuple
    protection: ShoreProtection
    neighbor: tuple[ShoreProtection, shapely.Geometry] | None = None
    retaining_height: Callable[[np.ndarray], np.ndarray] | None = None
    revetments: shapely.Geometry | None = None

    @cached_property
    def coast_segments(self):
        return segment_index(self.contacts)

    @cached_property
    def channel_shore(self):
        return ChannelShore(self.bodies, self.coast_segments)

    def breaks(self, wet, extent):
        if not self.contacts:
            return []
        shore = shapely.union_all(self.contacts)
        offsets = (0.8, STEEP_BANK_CONTACT_M, 6.0, SHORE_REACH_M)
        contours = shapely.boundary(shapely.buffer(shore, offsets, quad_segs=3))
        dry = extent.difference(wet, grid_size=1e-6)
        return shapely.intersection(contours, dry, grid_size=1e-6).tolist()

    def heights(self, source, ground):
        if not len(ground) or not self.contacts:
            return ground[:, 2]
        points = shapely.points(ground[:, :2])
        index, owners = self.coast_segments
        indices, distances = index.query_nearest(
            points, max_distance=SHORE_REACH_M, return_distance=True
        )
        body_numbers = owners[indices[1]]
        order = np.lexsort((body_numbers, distances, indices[0]))
        _, first = np.unique(indices[0, order], return_index=True)
        chosen = order[first]
        vertices, bodies = indices[0, chosen], body_numbers[chosen]
        distances = distances[chosen]
        distance = np.maximum(distances - CONTACT_TOLERANCE_M, 0)
        influence = 1 - smoothstep(distance / SHORE_REACH_M)
        bank_points = points[vertices]
        xy = ground[vertices, :2]
        blended_rows, nearest_weight, peer_stage = self.channel_shore.levels(
            source, bank_points, xy, bodies, distances, SHORE_REACH_M,
        )
        stage_weight = np.ones(len(vertices))
        stage_offset = np.zeros(len(vertices))
        stage_weight[blended_rows], stage_offset[blended_rows] = nearest_weight, peer_stage
        weights = self.protection.weight(bank_points, xy, distance)
        if self.neighbor is not None:
            protection, seam = self.neighbor
            seam_distance = shapely.distance(bank_points, seam)
            uses = seam_distance < SHORE_REACH_M
            blend = 1 - smoothstep(seam_distance[uses] / SHORE_REACH_M)
            local = protection.weight(bank_points[uses], xy[uses], distance[uses])
            # The local window can extend a reservation across its edge. Its
            # clipped footprint must never release a fitted regional contact.
            weights[uses] -= blend * np.maximum(weights[uses] - local, 0)
        pullback = weights
        feet = None
        if self.revetments is not None:
            feet = coast_feet(index.geometries[indices[1, chosen]], bank_points)
            blend = shapely.distance(feet, self.revetments) / REVETMENT_TRANSITION_M
            pullback = weights * smoothstep(np.clip(blend, 0, 1))
        confidence = rim_height = rim_xy = bank_grade = None
        if coverage := getattr(source, "surveyed_bank_weight", None):
            if feet is None:
                feet = coast_feet(index.geometries[indices[1, chosen]], bank_points)
            rim_xy = shapely.get_coordinates(feet)
            confidence = np.minimum(coverage(xy), coverage(rim_xy))
            if sample := getattr(source, "covered_height", None):
                rim_height, bank_grade = surveyed_bank_profile(sample, xy, rim_xy, confidence)
        heights = ground[:, 2].astype(float)
        for i in np.unique(bodies):
            uses = bodies == i
            rows = vertices[uses]
            body = self.bodies[i]
            level = body.heights(source, ground[rows, :2])
            level = stage_weight[uses] * level + stage_offset[uses]
            influence_i = influence[uses]
            rise = heights[rows] - level
            if confidence is not None:
                rim_rise = None
                grade_i = None
                if rim_height is not None and body.control is None:
                    rim_rise = rim_height[uses] - body.heights(source, rim_xy[uses])
                    grade_i = bank_grade[uses]
                influence_i = surveyed_influence(
                    distance[uses], influence_i, rise, confidence[uses], rim_rise, grade_i,
                )
            heights[rows] -= pullback[uses] * influence_i * rise
            if body.control is None or body.control.retaining_limits_m is None:
                continue
            segments = index.geometries[indices[1, chosen[uses]]]
            feet = coast_feet(segments, bank_points[uses])
            coast_xy = shapely.get_coordinates(feet)
            retained, dry = body.control.retaining_profile(source, coast_xy)
            gain = (
                retained
                * weights[uses]
                * (1 - smoothstep(np.clip(distance[uses] / RETAINING_SETBACK_M, 0, 1)))
            )
            active = gain > 0
            if not active.any():
                continue
            height = self.retaining_height or source.height
            crest = height(coast_xy[active] + RETAINING_SETBACK_M * dry[active])
            crest = np.maximum(crest, body.control.upstream_m - source.datum + 0.3)
            sites = rows[active]
            heights[sites] += gain[active] * np.maximum(crest - heights[sites], 0)
        return heights

    def deform(self, source, ground):
        if not self.contacts:
            return ground
        return np.column_stack((ground[:, :2], self.heights(source, ground)))

    def _bank_contacts(self, banks):
        index, owners = self.coast_segments
        midpoints = shapely.points(banks[:, :, :2].mean(axis=1))
        hits, segments = index.query(
            midpoints, predicate="dwithin", distance=CONTACT_TOLERANCE_M
        )
        return hits, owners[segments]

    def shoreline_edges(self, banks):
        if not self.contacts or not len(banks):
            return banks[:0]
        hits, _ = self._bank_contacts(banks)
        return banks[np.unique(hits)]

    def bank_candidates(self, banks):
        """Visit each nearby body once, preserving source body and edge order."""
        if not self.contacts or not len(banks):
            return
        hits, owners = self._bank_contacts(banks)
        pairs = np.unique(owners * len(banks) + hits)
        bodies, edges = np.divmod(pairs, len(banks))
        groups = np.unique(bodies, return_index=True, return_counts=True)
        for body, first, count in zip(*groups, strict=True):
            yield self.bodies[body], self.contacts[body], banks[edges[first:first + count]]

    def revetment_edges(self, edges):
        if self.revetments is None:
            return np.zeros(len(edges), dtype=bool)
        return shapely.dwithin(
            shapely.points(edges[:, :, :2].mean(axis=1)),
            self.revetments,
            REVETMENT_TRANSITION_M,
        )


def smoothstep(t):
    return t * t * (3 - 2 * t)


def coast_feet(segments, points):
    return shapely.line_interpolate_point(
        segments, shapely.line_locate_point(segments, points)
    )


def segment_index(geometries):
    parts, owners = shapely.get_parts(geometries, return_index=True)
    parts, parent = shapely.get_parts(parts, return_index=True)
    points, lines = shapely.get_coordinates(parts, return_index=True)
    starts = np.flatnonzero(lines[:-1] == lines[1:])
    edges = shapely.linestrings(points[starts[:, None] + [0, 1]])
    return shapely.STRtree(edges), owners[parent[lines[starts]]]


def bridge_revetments(shore, source, decks, paving, ground):
    if not decks or paving.is_empty:
        return None
    reach = shapely.union_all([deck.footprint for deck in decks]).buffer(SHORE_REACH_M)
    paving = paving.intersection(reach.buffer(SHORE_REACH_M))
    if paving.is_empty:
        return None
    result = []
    for body, contact in zip(shore.bodies, shore.contacts, strict=True):
        line = shapely.segmentize(contact.intersection(reach), 1.0)
        segments, _ = segment_index((line,))
        segments = segments.geometries
        if not len(segments):
            continue
        feet = shapely.line_interpolate_point(segments, 0.5, normalized=True)
        connections = shapely.shortest_line(feet, paving)
        xy = shapely.get_coordinates(feet)
        road = shapely.get_coordinates(shapely.get_point(connections, 1))
        level = body.heights(source, xy)
        rise = ground(xy) - level
        paved_rise = ground(road) - level
        short = paved_rise > NATURAL_BANK_GRADE * shapely.length(connections)
        dry = shapely.length(shapely.intersection(connections, body.footprint)) < 1e-5
        result.extend(segments[(rise >= MINIMUM_RETAINED_RISE_M) & short & dry])
    return shapely.union_all(result) if result else None


def shore_grade(bodies, extent, protected, *, neighbor=None, retaining_height=None):
    protection = ShoreProtection(protected)
    neighborhood = extent.buffer(SHORE_REACH_M + 1.0, quad_segs=2)
    nearby = tuple(b for b in bodies if b.footprint.intersects(neighborhood))
    if not nearby:
        return ShoreGrade((), (), protection)
    clipped = shapely.intersection(
        [b.footprint for b in nearby], neighborhood, grid_size=1e-6
    )
    # A tangent water polygon can clip to a line or point on the neighborhood.
    clipped = [
        part
        if isinstance(part, (shapely.Polygon, shapely.MultiPolygon))
        else part.buffer(0)
        for part in clipped
    ]
    wet = shapely.union_all(clipped, grid_size=1e-6)
    if wet.is_empty:
        return ShoreGrade((), (), protection)
    coast = wet.boundary.difference(neighborhood.boundary, grid_size=1e-6)
    contacts = shapely.intersection(shapely.boundary(clipped), coast, grid_size=1e-6)
    active = [
        (body, contact)
        for body, contact in zip(nearby, contacts, strict=True)
        if contact.length > 0
    ]
    return ShoreGrade(
        tuple(body for body, _ in active),
        tuple(contact for _, contact in active),
        protection,
        neighbor,
        retaining_height,
    )
