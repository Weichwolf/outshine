"""Grade terrain into the mapped WGS84 water contact."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely

from outshine.geometry.geodesy import local_geography
from outshine.geometry.mesh_buffers import (
    BOUNDARY_TOLERANCE_M,
    boundary_edge_mask,
    grouped_rows,
    ordered_rows,
)
from outshine.geometry.partition_cache import cached_layout
from outshine.geometry.polygons import covered_samples, polygonal_area, simple_parts
from outshine.geometry.segment_crossings import (
    bounded_pairs,
    grid_distances,
    line_segments,
    segment_clearance,
    segment_distance,
    segment_index,
)

from .channel_shore import ChannelShore
from .connected_water import STILL_WATER
from .geodetic import local_points

SHORE_REACH_M = 14.0
SHORE_QUERY_M = SHORE_REACH_M + 1.0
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


def _near_bank(obstacles, water, reach):
    # Repaired tile features can wrap thousands of buildings in a single
    # MultiPolygon inside a GeometryCollection. Index each building separately.
    parts = simple_parts(obstacles)
    index = shapely.STRtree(parts)
    _, hits = index.query(
        water, predicate="dwithin", distance=reach + CONTACT_TOLERANCE_M
    )
    return parts[np.unique(hits)]


def _shore_sections(water):
    """Split long shorelines into runs of up to sixteen original segments."""
    rings = shapely.get_rings(shapely.get_parts(water))
    xy = shapely.get_coordinates(rings)
    sizes = shapely.get_num_coordinates(rings)
    ends = sizes.cumsum()
    # Repeat the last vertex of one run at the start of the next.
    runs = (sizes + 14) // 16
    offsets = np.arange(runs.sum()) - np.repeat(runs.cumsum() - runs, runs)
    starts = np.repeat(ends - sizes, runs) + 16 * offsets
    lengths = np.minimum(17, np.repeat(ends, runs) - starts)
    owner = np.repeat(np.arange(len(starts)), lengths)
    rows = np.arange(len(owner)) + (starts - lengths.cumsum() + lengths)[owner]
    return shapely.linestrings(xy[rows], indices=owner)


def bank_reservations(obstacles, water):
    """Keep whole obstacles within one bank reach plus one protection reach."""
    reach = 2 * SHORE_REACH_M
    if not isinstance(water, shapely.STRtree):
        return _near_bank(obstacles, water, reach)
    parts = simple_parts(obstacles)
    if not len(parts) or shapely.is_empty(parts).all():
        return parts[:0]
    distance = reach + CONTACT_TOLERANCE_M
    # Obstacles may extend past the tile. Bound the search by their full extent.
    bounds = shapely.total_bounds(parts) + np.array([-1, -1, 1, 1]) * distance
    nearby = water.geometries[water.query(shapely.box(*bounds))]
    if not len(nearby):
        return parts[:0]
    sizes = shapely.get_num_coordinates(nearby)
    polygons = (shapely.GeometryType.POLYGON, shapely.GeometryType.MULTIPOLYGON)
    if (
        len(parts) < 128 or sizes.max() < 128 or sizes.sum() > 500_000
        or not np.isin(shapely.get_type_id(nearby), polygons).all()
    ):
        return _near_bank(parts, nearby, reach)
    # Intersecting obstacles include those fully inside water. For disjoint
    # parts the closest point must be on a shell or a hole boundary.
    keep = np.zeros(len(parts), dtype=bool)
    keep[shapely.STRtree(parts).query(nearby, predicate="intersects")[1]] = True
    remaining = np.flatnonzero(~keep)
    if len(remaining):
        index = shapely.STRtree(parts[remaining])
        _, hits = index.query(_shore_sections(nearby), predicate="dwithin", distance=distance)
        keep[remaining[hits]] = True
    return parts[keep]


def _paving_windows(parts, contacts):
    """Trim large connected street networks beyond every possible bank query."""
    if (
        shapely.get_num_coordinates(parts).sum() < 1024
        or shapely.get_precision(parts).any()
        or not np.all(shapely.get_type_id(parts) == shapely.GeometryType.POLYGON)
    ):
        return parts
    # Each foot lies on a contact. An extra metre keeps artificial edges
    # strictly outside the nearest-edge search, including at the exact limit.
    lines = shapely.get_parts(contacts)
    if not 0 < len(lines) <= 128 or shapely.is_empty(lines).any():
        return parts
    pad = SHORE_QUERY_M
    bounds = shapely.bounds(lines) + [-pad, -pad, pad, pad]
    windows = shapely.get_parts(shapely.union_all(shapely.box(*bounds.T)))
    if not 0 < len(windows) <= 32 or len(parts) * len(windows) > 65536:
        return parts
    # Fast rectangular clipping can produce an invalid ring at a tangent.
    # Fall back to the original network if it cannot be safely dissolved.
    return np.concatenate([shapely.clip_by_rect(parts, *box) for box in shapely.bounds(windows)])


def bank_paving(routes, contacts, *, cache=None, search_only=False):
    """Keep complete nearby paving unless only bank distance queries consume it."""
    surfaces = [routes[name] for name in ("road", "paving", "sidewalk")]

    def dissolve():
        parts = _near_bank(surfaces, contacts, SHORE_REACH_M)
        if search_only:
            try:
                pieces = _paving_windows(parts, contacts)
                if pieces is not parts and shapely.is_valid(pieces).all():
                    return shapely.union_all(pieces)
            except shapely.GEOSException:
                pass
        return shapely.union_all(parts)

    recipe = ("bank-paving-v1", shapely.__version__, shapely.geos_version, SHORE_REACH_M, CONTACT_TOLERANCE_M)
    if search_only:
        recipe += ("search-v1",)
    return cached_layout(cache, recipe, [*surfaces, *contacts], dissolve)


def bank_walks(routes, crests):
    """Keep complete walk surfaces within guard reach of a retained crest."""
    if not crests:
        return shapely.Polygon()
    edges = shapely.linestrings(np.concatenate([top for top, _ in crests])[:, :, :2])
    walks = [routes["sidewalk"], routes["paving"]]
    return shapely.union_all(_near_bank(walks, edges, SHORE_REACH_M))


@dataclass(frozen=True)
class ShoreProtection:
    footprint: shapely.Geometry
    independent: bool = False

    def __post_init__(self):
        if not self.independent:
            object.__setattr__(self, "footprint", polygonal_area(self.footprint))

    @cached_property
    def areas(self):
        areas = shapely.STRtree(simple_parts([self.footprint]))
        shapely.prepare(areas.geometries)
        return areas

    @cached_property
    def index(self):
        if self.independent:
            return segment_index(shapely.boundary(self.areas.geometries))[0]
        shapely.prepare(self.footprint)
        index, _ = segment_index((self.footprint.boundary,))
        return index

    @cached_property
    def clearance(self):
        return segment_clearance(self.index)

    def weight(self, points, xy, distance):
        weights = np.ones(len(points))
        if not len(self.index):
            return weights
        # Stacked terrain corners can share XY while retaining different
        # distances to water. Only the obstacle clearance is shared.
        if len(xy) >= 1024:
            first, inverse = ordered_rows(xy)
            gaps = self.gaps(xy[first], points=points[first])[inverse]
        else:
            gaps = self.gaps(xy, points=points)
        active = np.isfinite(gaps)
        clearance = gaps[active]
        clearance[clearance <= CONTACT_TOLERANCE_M] = 0
        span = clearance + distance[active]
        protection = np.divide(clearance, span, out=np.zeros_like(span), where=span > 0)
        fade = smoothstep(clearance / SHORE_REACH_M)
        weights[active] = fade + (1 - fade) * smoothstep(protection)
        return weights

    def gaps(self, xy, *, points=None):
        """Distance to protected area, saturated at infinity beyond bank reach."""
        if not len(self.index):
            return np.full(len(xy), np.inf)
        if self.independent:
            # Outside the union its distance is the minimum over all parts.
            # Inside any part it is zero, even across buried edges.
            outside = ~covered_samples(self.areas, xy, points=points)
        else:
            outside = ~shapely.contains_xy(self.footprint, *xy.T)
        gaps = np.zeros(len(xy))
        positions = xy[outside]
        distances = grid_distances(self.index, positions, SHORE_REACH_M)
        if distances is None:
            samples = None if points is None else points[outside]
            distances = self.clearance(positions, SHORE_REACH_M, points=samples)
        gaps[outside] = distances
        return gaps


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
        if not self.contacts or extent.is_empty:
            return []
        # A regional tile only needs contours along its narrow window seam.
        # Keep complete contacts so that clipping cannot introduce end caps.
        # The query halo extends beyond the largest offset and snap tolerance.
        contacts = np.asarray(self.contacts, dtype=object)
        nearby = shapely.dwithin(contacts, extent, SHORE_QUERY_M)
        if not nearby.any():
            return []
        # A single lake may span many tiles. Filter whole component lines,
        # preserving the original joins and caps inside the query halo.
        parts = contacts[nearby]
        if shapely.get_num_geometries(parts).sum() > 32:
            parts = shapely.get_parts(parts)
            parts = parts[shapely.dwithin(parts, extent, SHORE_QUERY_M)]
        shore = shapely.union_all(parts)
        offsets = (0.8, STEEP_BANK_CONTACT_M, 6.0, SHORE_REACH_M)
        if len(parts) > 32:
            # Buffer distributes over union. Dissolve the overlapping strips
            # hierarchically instead of noding all offset curves at once.
            segments = shapely.get_parts(shore)
            contours = [
                shapely.union_all(shapely.buffer(segments, width, quad_segs=3)).boundary
                for width in offsets
            ]
        else:
            contours = shapely.boundary(shapely.buffer(shore, offsets, quad_segs=3))
        dry = extent.difference(wet, grid_size=1e-6)
        return shapely.intersection(contours, dry, grid_size=1e-6).tolist()

    def _segment_cells(self, pad, spacing, resolution):
        index, _ = self.coast_segments
        bounds = shapely.bounds(index.geometries)
        lower, upper = bounds[:, :2] - pad, bounds[:, 2:] + pad
        origin = lower.min(axis=0)
        pitch = np.maximum(spacing, (upper.max(axis=0) - origin) / resolution)
        left, bottom = np.floor((lower - origin) / pitch).astype(int).T
        right, top = np.floor((upper - origin) / pitch).astype(int).T + 1
        return origin, pitch, left, bottom, right, top

    def _segment_grid(self, pad, spacing, resolution):
        """Mark all cells touched by expanded shoreline segment bounds."""
        origin, pitch, left, bottom, right, top = self._segment_cells(pad, spacing, resolution)
        # Difference array keeps long diagonal segments bounded in cost.
        delta = np.zeros((right.max() + 1, top.max() + 1), dtype=int)
        for x, y, sign in ((left, bottom, 1), (left, top, -1), (right, bottom, -1), (right, top, 1)):
            np.add.at(delta, (x, y), sign)
        return origin, pitch, delta.cumsum(axis=0).cumsum(axis=1) > 0

    @cached_property
    def _bank_grid(self):
        return self._segment_grid(SHORE_REACH_M + CONTACT_TOLERANCE_M, SHORE_REACH_M, 128)

    @cached_property
    def _contact_grid(self):
        return self._segment_grid(2 * CONTACT_TOLERANCE_M, 1., 512)

    def bank_blocks(self, centres, radius):
        """Conservatively retain terrain blocks within the shore grading halo."""
        if not len(self.coast_segments[0]):
            return np.empty(0, dtype=np.intp)
        pad = SHORE_REACH_M + CONTACT_TOLERANCE_M + radius
        return self._grid_rows(centres, self._segment_grid(pad, pad, 128))

    def _bank_rows(self, xy):
        return self._grid_rows(xy, self._bank_grid)

    @staticmethod
    def _grid_indices(xy, origin, pitch, cells):
        # The last row and column are empty sentinels beyond the shore.
        x, y = np.floor((xy - origin) / pitch).astype(int).T
        return x.clip(-1, len(cells) - 1), y.clip(-1, cells.shape[1] - 1)

    @classmethod
    def _grid_rows(cls, xy, grid):
        return np.flatnonzero(grid[2][cls._grid_indices(xy, *grid)])

    @cached_property
    def _bank_query(self):
        index, owners = self.coast_segments
        return segment_clearance(index, owners=owners)

    def _nearest_bank(self, xy, *, sorted_xy, owner_only):
        # Stacked surfaces share a bank search even when their heights differ.
        groups = None
        if sorted_xy and len(xy):
            x, y = xy.T
            starts = np.r_[True, (x[1:] != x[:-1]) | (y[1:] != y[:-1])]
            if not starts.all():
                groups = starts.cumsum() - 1
                xy = xy[starts]
        points = shapely.points(xy)
        distances, segments = self._bank_query(xy, SHORE_REACH_M, points=points, owner_only=owner_only)
        if groups is not None:
            distances, segments = distances[groups], segments[groups]
        vertices = np.flatnonzero(segments >= 0)
        rows = vertices if groups is None else groups[vertices]
        return vertices, points[rows], segments[vertices], distances[vertices]

    @cached_property
    def _stages(self):
        return (
            np.array([body.level for body in self.bodies], dtype=float),
            np.array([body.profile is not None for body in self.bodies]),
        )

    def water_heights(self, source, xy, owners):
        """Project all stages together, sampling each variable profile separately."""
        origin = source.lon, source.lat
        lonlat = local_geography(xy, origin, source.metres)
        levels, profiled = self._stages
        stage = levels[owners]
        rows = np.flatnonzero(profiled[owners])
        for i, group in grouped_rows(owners[rows]):
            use = rows[group]
            stage[use] = self.bodies[i].level_at(lonlat[use])
        return local_points(origin, lonlat, stage + source.datum)[:, 2] - source.datum

    def heights(self, source, ground):
        if not len(ground) or not self.contacts:
            return ground[:, 2]
        if not len(self.coast_segments[0]):
            return ground[:, 2].astype(float)
        candidates = self._bank_rows(ground[:, :2]) if len(ground) >= 1024 else np.arange(len(ground))
        # Adjacent cut faces repeat their corners. Fit each shared sample once,
        # including its elevation so stacked surfaces retain separate profiles.
        if len(candidates) >= 256:
            first, inverse = ordered_rows(ground[candidates, :3])
            unique = candidates[first]
            heights = self._fit_heights(source, ground, unique, sorted_xy=True)
            heights[candidates] = heights[unique][inverse]
            return heights
        return self._fit_heights(source, ground, candidates, sorted_xy=False)

    def _fit_heights(self, source, ground, candidates, *, sorted_xy):
        index, owners = self.coast_segments
        # Keep the ordered segment wherever a later step projects the bank foot.
        coverage = getattr(source, "surveyed_bank_weight", None)
        owner_only = self.revetments is None and not coverage and not any(
            body.control is not None and body.control.retaining_limits_m is not None for body in self.bodies
        )
        vertices, bank_points, segment_ids, distances = self._nearest_bank(
            ground[candidates, :2], sorted_xy=sorted_xy, owner_only=owner_only,
        )
        if not len(distances):
            return ground[:, 2].astype(float)
        vertices = candidates[vertices]
        bodies = owners[segment_ids]
        distance = np.maximum(distances - CONTACT_TOLERANCE_M, 0)
        influence = 1 - smoothstep(distance / SHORE_REACH_M)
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
            feet = coast_feet(index.geometries[segment_ids], bank_points)
            blend = self.revetment_distance(feet, transition_only=True) / REVETMENT_TRANSITION_M
            pullback = weights * smoothstep(np.clip(blend, 0, 1))
        confidence = rim_height = rim_xy = bank_grade = None
        if coverage:
            if feet is None:
                feet = coast_feet(index.geometries[segment_ids], bank_points)
            rim_xy = shapely.get_coordinates(feet)
            confidence = np.minimum(coverage(xy), coverage(rim_xy))
            if sample := getattr(source, "covered_height", None):
                rim_height, bank_grade = surveyed_bank_profile(sample, xy, rim_xy, confidence)
        heights = ground[:, 2].astype(float)
        level = stage_weight * self.water_heights(source, xy, bodies) + stage_offset
        rise = heights[vertices] - level
        if confidence is None:
            heights[vertices] -= pullback * influence * rise
            if not any(body.control is not None for body in self.bodies):
                return heights
        for i, uses in grouped_rows(bodies):
            rows = vertices[uses]
            body = self.bodies[i]
            if confidence is not None:
                rim_rise = None
                grade_i = None
                if rim_height is not None and body.control is None:
                    rim_rise = rim_height[uses] - body.heights(source, rim_xy[uses])
                    grade_i = bank_grade[uses]
                influence_i = surveyed_influence(
                    distance[uses], influence[uses], rise[uses], confidence[uses], rim_rise, grade_i,
                )
                heights[rows] -= pullback[uses] * influence_i * rise[uses]
            if body.control is None or body.control.retaining_limits_m is None:
                continue
            segments = index.geometries[segment_ids[uses]]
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

    @cached_property
    def _contact_bins(self):
        """Index every segment that could touch a midpoint in each cell."""
        origin, pitch, left, bottom, right, top = self._segment_cells(2 * CONTACT_TOLERANCE_M, 1., 256)
        height = top - bottom
        counts = (right - left) * height
        # Long diagonal bounds can fill the entire grid. Keep the existing
        # tree for these and for queries with many overlapping segments.
        if counts.sum() > 1 << 17:
            return None
        segments = np.repeat(np.arange(len(left)), counts)
        offset = np.arange(len(segments)) - (counts.cumsum() - counts)[segments]
        x, y = np.divmod(offset, height[segments])
        shape = right.max() + 1, top.max() + 1
        keys = (left[segments] + x) * shape[1] + bottom[segments] + y
        order = segments[keys.argsort(kind="stable")]
        sizes = np.bincount(keys, minlength=shape[0] * shape[1]).reshape(shape)
        ends = sizes.cumsum().reshape(shape)
        index, _ = self.coast_segments
        lines = shapely.get_coordinates(index.geometries).reshape(-1, 4)
        return origin, pitch, sizes, ends, order, lines

    def _contact_pairs(self, xy):
        if self._contact_bins is None:
            return None
        origin, pitch, sizes, ends, order, lines = self._contact_bins
        x, y = self._grid_indices(xy, origin, pitch, sizes)
        counts = sizes[x, y]
        if counts.sum() > min(8 * len(xy), 1 << 18):
            return None
        rows = np.flatnonzero(counts)
        counts = counts[rows]
        hits = np.repeat(rows, counts)
        offsets = ends[x[rows], y[rows]] - counts.cumsum()
        segments = order[np.arange(len(hits)) + np.repeat(offsets, counts)]
        gap = segment_distance(*xy[hits].T, *lines[segments].T)
        keep = gap <= CONTACT_TOLERANCE_M
        # Let GEOS decide contacts close to the threshold in local metres.
        margin = 64 * np.finfo(float).eps * max(1., np.abs(lines).max())
        ties = np.flatnonzero(abs(gap - CONTACT_TOLERANCE_M) <= margin)
        if len(ties):
            index, _ = self.coast_segments
            keep[ties] = shapely.dwithin(
                shapely.points(xy[hits[ties]]), index.geometries[segments[ties]], CONTACT_TOLERANCE_M
            )
        return hits[keep], segments[keep]

    def _bank_segments(self, xy):
        index, _ = self.coast_segments
        selected = None
        if len(index) and len(xy) >= 1024:
            pairs = self._contact_pairs(xy)
            if pairs is not None:
                return pairs
            selected = self._grid_rows(xy, self._contact_grid)
            xy = xy[selected]
        hits, segments = index.query(
            shapely.points(xy), predicate="dwithin", distance=CONTACT_TOLERANCE_M
        )
        if selected is not None:
            hits = selected[hits]
        return hits, segments

    def shoreline_indices(self, midpoints):
        if not self.contacts or not len(midpoints):
            return np.empty(0, dtype=np.intp)
        hits, _ = self._bank_segments(midpoints)
        return np.unique(hits)

    def bank_edges(self, banks, patch_ends=None):
        """Match whole edges in patch, body and input edge order."""
        xy = banks[:, :, :2]
        midpoints = (xy[:, 0] + xy[:, 1]) * 0.5 if xy.dtype == np.float64 else xy.mean(axis=1)
        hits, segments = self._bank_segments(midpoints)
        index, owners = self.coast_segments
        pairs, first = np.unique(owners[segments] * len(banks) + hits, return_index=True)
        bodies, edges = np.divmod(pairs, len(banks))
        candidates = banks[edges]
        whole = np.zeros(len(edges), dtype=bool)
        if len(edges) >= 32 and banks.dtype == np.float64:
            # A segment's tolerance band is convex. If both ends are well
            # inside it, the midpoint is too. At bends the other segments
            # of the same body can still cover either end.
            lines = shapely.get_coordinates(index.geometries[segments[first]]).reshape(-1, 4)
            x, y = candidates[:, :, :2].transpose(2, 1, 0)
            gap = segment_distance(x, y, *lines.T)
            margin = 64 * np.finfo(float).eps * np.maximum(1., np.abs(lines).max(axis=1))
            whole = gap.max(axis=0) + margin < BOUNDARY_TOLERANCE_M
        if not whole.all():
            contacts = np.asarray(self.contacts, dtype=object)
            whole[~whole] = boundary_edge_mask(candidates[~whole], contacts[bodies[~whole]])
        bodies, edges = bodies[whole], edges[whole]
        if patch_ends is None:
            return bodies, np.zeros_like(bodies), banks[edges]
        patches = np.searchsorted(patch_ends, edges, side="right")
        order = np.argsort(patches, kind="stable")
        return bodies[order], patches[order], banks[edges[order]]

    @cached_property
    def revetment_ends(self):
        """Locate wall ends along each continuous shoreline in metres."""
        ends = shapely.get_parts(self.revetments.boundary)
        chains = shapely.get_parts(shapely.line_merge(self.contacts))
        rows, hits = shapely.STRtree(ends).query(
            chains, predicate="dwithin", distance=CONTACT_TOLERANCE_M
        )
        for_chain = {}
        for row in np.unique(rows):
            chain = chains[row]
            stations = shapely.line_locate_point(chain, ends[hits[rows == row]])
            if chain.is_closed:
                stations = np.r_[stations, stations.max() - chain.length, stations.min() + chain.length]
            for_chain[chain] = np.sort(stations)
        return for_chain

    @cached_property
    def _revetment_segments(self):
        return shapely.STRtree(shapely.linestrings(line_segments(self.revetments)))

    def revetment_distance(self, feet, *, transition_only=False):
        # Both grading and edge selection saturate at the end of the fade.
        # Search individual wall segments so bends do not span the whole lake.
        if transition_only and shapely.get_num_coordinates(self.revetments) >= 64:
            distance = np.full(len(feet), REVETMENT_TRANSITION_M)
            (rows, _), gaps = self._revetment_segments.query_nearest(
                feet, max_distance=REVETMENT_TRANSITION_M, all_matches=False, return_distance=True,
            )
            distance[rows] = gaps
        else:
            distance = shapely.distance(feet, self.revetments)
        # A Euclidean fade can lift the opposite bank of a narrow inlet.
        nearby = np.flatnonzero(
            (distance > CONTACT_TOLERANCE_M) & (distance < REVETMENT_TRANSITION_M)
        )
        if not len(nearby):
            return distance
        distance[nearby] = REVETMENT_TRANSITION_M
        index = shapely.STRtree(feet[nearby])
        for chain, ends in self.revetment_ends.items():
            rows = nearby[index.query(chain, predicate="dwithin", distance=CONTACT_TOLERANCE_M)]
            if len(rows):
                at = shapely.line_locate_point(chain, feet[rows])
                i = np.searchsorted(ends, at)
                left = ends[np.maximum(i - 1, 0)]
                right = ends[np.minimum(i, len(ends) - 1)]
                distance[rows] = np.minimum(abs(at - left), abs(at - right))
        return distance

    def revetment_edges(self, edges):
        if self.revetments is None:
            return np.zeros(len(edges), dtype=bool)
        feet = shapely.points(edges[:, :, :2].mean(axis=1))
        return self.revetment_distance(feet, transition_only=True) < REVETMENT_TRANSITION_M


def smoothstep(t):
    return t * t * (3 - 2 * t)


def coast_feet(segments, points):
    return shapely.line_interpolate_point(
        segments, shapely.line_locate_point(segments, points)
    )


def _revetment_segments(contact, edge_index):
    """Keep original subdivision stations wherever paving can reach the bank."""
    if contact.geom_type not in ("LineString", "MultiLineString"):
        return segment_index((shapely.segmentize(contact, 1.0),))[0].geometries
    if contact.length >= 256:
        edges = line_segments(contact)
        pad = SHORE_REACH_M + CONTACT_TOLERANCE_M
        lower = np.minimum(edges[:, 0], edges[:, 1]) - pad
        upper = np.maximum(edges[:, 0], edges[:, 1]) + pad
        boxes = shapely.box(*lower.T, *upper.T)
        pairs = bounded_pairs(edge_index, boxes, 16 * len(edges))
        if pairs is not None:
            keep = np.zeros(len(edges), dtype=bool)
            keep[pairs[0]] = True
            if not keep.all():
                contact = shapely.linestrings(edges[keep])
    # Only the paving is searched. The bank needs no second spatial index.
    return shapely.linestrings(line_segments(shapely.segmentize(contact, 1.0)))


def paved_revetments(shore, source, decks, paving, ground):
    """Retain a bank where a fitted hard surface leaves too little dry run."""
    # A flowing or intermittent bank is eligible only beside a bridge.
    # Resolve those limits before constructing the nearby pavement union.
    bridges = None
    active = []
    for body, contact in zip(shore.bodies, shore.contacts, strict=True):
        lake = body.water_class in STILL_WATER and not body.intermittent and body.control is None
        if not lake:
            if bridges is None:
                bridges = shapely.union_all([deck.footprint for deck in decks]).buffer(SHORE_REACH_M)
            contact = contact.intersection(bridges)
        if not contact.is_empty:
            active.append((body, contact, lake))
    if not active:
        return None
    if isinstance(paving, Mapping):
        paving = bank_paving(
            paving, [contact for _, contact, _ in active], cache=getattr(source, "partition_cache", None),
            search_only=True,
        )
    if paving.is_empty:
        return None
    edge_index, _ = segment_index((paving.boundary,))
    shapely.prepare(paving)
    result = []
    for body, contact, lake in active:
        segments = _revetment_segments(contact, edge_index)
        feet = shapely.line_interpolate_point(segments, 0.5, normalized=True)
        hits, edges = edge_index.query_nearest(
            feet, max_distance=SHORE_REACH_M, all_matches=False
        )
        if not len(hits):
            continue
        feet = feet[hits]
        xy = shapely.get_coordinates(feet)
        road = shapely.get_coordinates(coast_feet(edge_index.geometries[edges], feet))
        inside = shapely.contains_xy(paving, *xy.T)
        road[inside] = xy[inside]
        level = body.heights(source, xy)
        rise = ground(xy) - level
        paved_rise = ground(road) - level
        run = np.linalg.norm(road - xy, axis=1)
        short = (rise >= MINIMUM_RETAINED_RISE_M) & (paved_rise > NATURAL_BANK_GRADE * run)
        # A sustained steep native slope already carries the walk above
        # the lake. A flat terrace ending in a drop still needs support.
        if lake:
            probe = np.flatnonzero(short & (run >= STEEP_BANK_CONTACT_M))
            if len(probe):
                mid = ground((xy[probe] + road[probe]) * 0.5) - level[probe]
                half = 0.5 * run[probe]
                cliff = (mid - rise[probe] >= half) & (paved_rise[probe] - mid >= half)
                short[probe[cliff]] = False
        # Ignore a nearer route across an inlet or on the opposite bank.
        connections = shapely.linestrings(np.stack((xy[short], road[short]), axis=1))
        dry = shapely.length(shapely.intersection(connections, body.footprint)) < 1e-5
        result.extend(segments[hits[short][dry]])
    return shapely.line_merge(shapely.union_all(result)) if result else None


def join_revetments(regional, local_shore, local):
    """Keep both ends of a taper crossing the local boundary on the same profile."""
    # A regional wall starting just outside the window would otherwise lift
    # the local water contact by up to its entire height.
    overlap = local.buffer(REVETMENT_TRANSITION_M)
    parts = []
    if local_shore.revetments is not None:
        parts.append(local_shore.revetments.intersection(overlap))
    if regional is not None:
        parts.append(regional.difference(overlap))
    walls = shapely.line_merge(shapely.union_all(parts, grid_size=1e-6))
    return None if walls.is_empty else walls


def _shore_contacts(clipped, boundary):
    """Only dissolve banks that can meet another basin or the clipping edge."""
    clipped = np.asarray(clipped, dtype=object)
    contacts = np.empty_like(clipped)
    pending = np.ones(len(clipped), dtype=bool)
    if len(clipped) >= 32:
        # Both sides of the overlay snap to a micron grid. Keep a halo
        # even around disjoint envelopes and bound work on stacked basins.
        pad = CONTACT_TOLERANCE_M
        bounds = shapely.bounds(clipped) + np.array([-pad, -pad, pad, pad])
        pairs = bounded_pairs(shapely.STRtree(clipped), shapely.box(*bounds.T), 8 * len(clipped))
        if pairs is not None:
            rows, others = pairs
            simple = shapely.get_type_id(clipped) == shapely.GeometryType.POLYGON
            simple &= shapely.get_num_interior_rings(clipped) == 0
            simple[rows[rows != others]] = False
            ids = np.flatnonzero(simple)
            ids = ids[~shapely.dwithin(clipped[ids], boundary, pad)]
            ids = ids[shapely.minimum_clearance(clipped[ids]) > pad]
            if len(ids):
                # The clipped ring is already snapped. Intersecting it
                # with its own coast returns each edge in ring order.
                xy, owner = shapely.get_coordinates(clipped[ids], return_index=True)
                start = np.flatnonzero(owner[:-1] == owner[1:])
                lines = shapely.linestrings(xy[start[:, None] + [0, 1]])
                contacts[ids] = shapely.multilinestrings(lines, indices=owner[start])
                pending[ids] = False
    if pending.any():
        shapes = clipped[pending]
        wet = shapely.union_all(shapes, grid_size=1e-6)
        coast = wet.boundary.difference(boundary, grid_size=1e-6)
        contacts[pending] = shapely.intersection(shapely.boundary(shapes), coast, grid_size=1e-6)
    return contacts


def shore_grade(bodies, extent, protected, *, neighbor=None, retaining_height=None):
    protection = protected if isinstance(protected, ShoreProtection) else ShoreProtection(protected)
    neighborhood = extent.buffer(SHORE_QUERY_M, quad_segs=2)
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
    keep = np.flatnonzero(~shapely.is_empty(clipped))
    if not len(keep):
        return ShoreGrade((), (), protection)
    contacts = _shore_contacts([clipped[i] for i in keep], neighborhood.boundary)
    active = [
        (nearby[i], contact)
        for i, contact in zip(keep, contacts, strict=True)
        if contact.length > 0
    ]
    return ShoreGrade(
        tuple(body for body, _ in active),
        tuple(contact for _, contact in active),
        protection,
        neighbor,
        retaining_height,
    )
