"""Fit potential woodland to occupied surfaces before spacing individual stems."""

from itertools import chain

import numpy as np
import shapely

from outshine.geometry.point_grid import PointGrid
from outshine.geometry.polygons import individual_polygons
from outshine.geometry.segment_crossings import (
    bounded_pairs,
    polygon_clearance,
    segment_distance,
)
from outshine.terrain.ground_surface import at_grade_width, route_area, route_strips
from outshine.vegetation.site_cache import reuse_stem_mask
from outshine.vegetation.woodland_prior import (
    ROOT_MARGIN_M,
    woodland_clearance,
    woodland_route_reservations,
)
from outshine.vegetation.woodland_sites import (
    EDGE_REGENERATION_M,
    MIN_STEM_SPACING_M,
    POLYLEPIS_INTERIOR_DEPTH_M,
    mature_stand,
)

WOODLAND_WATER_SETBACK_M = 0.6
BUILDING_SETBACK_M = 0.6
PAVED_AREA_SETBACK_M = 0.6
# Leave room for input simplification and chord error in round offsets
# with 16 segments per quadrant. Resolve the boundary band with GEOS.
OFFSET_GUARD = 0.02


def _stem_setback(props):
    return 1.4 if props.get("class") == "path" else 3.5


def woodland_surface_reservations(features, *, stems, building_footprints=None):
    if building_footprints is not None:
        yield from shapely.buffer(building_footprints, BUILDING_SETBACK_M, quad_segs=16)
    for layer, geom, props in features:
        if layer == "building" and building_footprints is None:
            footprints, _ = individual_polygons(geom)
            yield from shapely.buffer(footprints, BUILDING_SETBACK_M, quad_segs=16)
        elif layer == "water":
            yield shapely.make_valid(geom).buffer(WOODLAND_WATER_SETBACK_M)
        elif layer == "transportation" and props.get("brunnel") != "tunnel":
            if not stems and (width := at_grade_width(props)) is not None:
                yield route_area(geom, width)
                continue
            margin = _stem_setback(props)
            yield geom.buffer(margin if geom.geom_type.endswith("LineString") else PAVED_AREA_SETBACK_M)


def _building_reservations(buildings, sites, keep):
    # Buildings can arrive as very large collections. Query the individual
    # footprints, including courtyards, before constructing any round offsets.
    if buildings:
        parts, _ = individual_polygons(buildings)
        for first in range(0, len(parts), 4096):
            batch = parts[first:first + 4096]
            pad = BUILDING_SETBACK_M + 1e-8
            bounds = shapely.bounds(batch)
            pairs = sites.pairs(bounds[:, :2] - pad, bounds[:, 2:] + pad)
            if pairs is None or shapely.get_precision(batch).any():
                owners, hits = sites.tree.query(batch, predicate="dwithin", distance=pad)
                points = sites.tree.geometries[hits]
                if shapely.get_precision(batch).any():
                    inside = shapely.intersects(batch[owners], points)
                else:
                    gap = shapely.distance(batch[owners], points)
                    inside = gap < (1 - OFFSET_GUARD) * BUILDING_SETBACK_M
            else:
                owners, hits = pairs
                active = keep[hits]
                owners, hits = owners[active], hits[active]
                margin = (1 - OFFSET_GUARD) * BUILDING_SETBACK_M
                xy = sites.xy[hits]
                state = polygon_clearance(xy, batch, owners, margin, pad)
                if state is not None:
                    keep[hits[state == 1]] = False
                    check = (state == -1) & keep[hits]
                    owners, hits, xy = owners[check], hits[check], xy[check]
                gap = shapely.distance(batch[owners], shapely.points(xy))
                close = gap <= pad
                owners, hits = owners[close], hits[close]
                inside = gap[close] < margin
            keep[hits[inside]] = False
            near = np.unique(owners[keep[hits]])
            yield shapely.buffer(batch[near], BUILDING_SETBACK_M, quad_segs=16)


class _StemIndex(PointGrid):
    def nearby(self, shapes, margin, keep):
        """Skip round offsets whose expanded envelopes contain no remaining stem."""
        if not self.side:
            return shapes
        bounds = shapely.bounds(shapes)
        pad = margin + 1e-8
        lower, upper = bounds[:, :2] - pad, bounds[:, 2:] + pad
        pairs = self.pairs(lower, upper)
        if pairs is None:
            return shapes
        rows, hits = pairs
        # Fixed precision can snap an offset beyond its nominal radius.
        selected = shapely.get_precision(shapes) > 0
        selected[rows[keep[hits]]] = True
        return shapes[selected]

    def occupied(self, parts, keep):
        bounds = shapely.bounds(parts)
        pairs = self.pairs(bounds[:, :2], bounds[:, 2:])
        if pairs is None:
            return self.tree.query(parts, predicate="intersects")[1]
        rows, hits = pairs
        active = keep[hits]
        rows, hits = rows[active], hits[active]
        shapely.prepare(parts)
        return hits[shapely.intersects_xy(parts[rows], *self.xy[hits].T)]


def _nearby_pavement(parts, parents, widths, selected):
    """Keep whole connected road strips, including joins outside the stem query."""
    used = np.zeros(len(parts), dtype=bool)
    used[selected] = True
    owners = np.unique(parents[selected])
    relevant = np.isin(parents, owners)
    if np.any(relevant & ~used):
        # Follow possible strip contacts to closure so GEOS dissolves whole
        # junctions before offsetting. Overlapping boxes alone can connect
        # distant diagonal roads. Test the axes within one guarded width.
        remaining = np.flatnonzero(relevant & ~used)
        index = shapely.STRtree(parts[remaining])
        pending = selected
        budget = 1 << 19
        while len(pending):
            pad = widths[parents[pending], None] * (1 + OFFSET_GUARD)
            bounds = shapely.bounds(parts[pending])
            boxes = shapely.box(*(bounds[:, :2] - pad).T, *(bounds[:, 2:] + pad).T)
            pairs = bounded_pairs(index, boxes, budget)
            if pairs is None:
                used = relevant
                break
            rows, hits = pairs
            hits = remaining[hits]
            budget -= len(hits)
            candidate = ~used[hits] & (parents[hits] == parents[pending[rows]])
            rows, hits = rows[candidate], hits[candidate]
            near = shapely.dwithin(parts[pending[rows]], parts[hits], pad[rows, 0])
            pending = np.unique(hits[near])
            used[pending] = True
    owners, groups = np.unique(parents[used], return_inverse=True)
    return route_strips(shapely.multilinestrings(parts[used], indices=groups), widths[owners])


def _pavement_hits(pavement, xy):
    """Find stems inside the root margin of a connected street network."""
    parts = shapely.get_parts(pavement)
    index = shapely.STRtree(shapely.points(xy))
    # A positive offset shrinks courtyard holes. Filling one cannot change
    # membership outside it. Keep every ring whose bounds touch a candidate.
    perforated = shapely.get_num_interior_rings(parts) >= 8
    if perforated.any():
        rings, owner = shapely.get_rings(parts[perforated], return_index=True)
        retain = np.r_[True, owner[1:] != owner[:-1]]
        holes = np.flatnonzero(~retain)
        pairs = bounded_pairs(index, rings[holes], 1 << 19)
        if pairs is not None:
            retain[holes[pairs[0]]] = True
            parts[perforated] = shapely.polygons(rings[retain], indices=owner[retain])
    offsets = shapely.buffer(parts, ROOT_MARGIN_M, quad_segs=2)
    return index.query(offsets, predicate="intersects")[1]


def _stable_axes(parts, coords, lines, radius):
    """Keep the full offset guard on lines with potentially simplified bends."""
    # Closed lines can lose their first corner as well.
    stable = ~shapely.is_closed(parts)
    # A round buffer may drop shallow vertices on the inside of a bend.
    # If no initial chord can replace a vertex, simplification cannot start.
    middle = np.flatnonzero(lines[:-2] == lines[2:]) + 1
    if len(middle):
        gap = segment_distance(
            *coords[middle].T, *coords[middle - 1].T, *coords[middle + 1].T,
        )
        ids = lines[middle]
        stable[ids[gap <= OFFSET_GUARD * radius[ids]]] = False
    return stable


def _linear_reservations(axes, widths, setbacks, wide, sites, xy, keep, pending):
    """Test the inner setback once and keep full geometry for boundary cases."""
    parts, parents = shapely.get_parts(axes, return_index=True)
    coords, lines = shapely.get_coordinates(parts, return_index=True)
    start = np.flatnonzero(lines[:-1] == lines[1:])
    if not len(start):
        return
    line = lines[start]
    owner = parents[line]
    reach = np.where(wide, np.maximum(setbacks, widths / 2 + ROOT_MARGIN_M), setbacks)
    a, b = coords[start], coords[start + 1]
    # Include both ends of each segment in the search envelope.
    pad = (1 + OFFSET_GUARD) * reach[owner, None]
    lower, upper = np.minimum(a, b) - pad, np.maximum(a, b) + pad
    pairs = None
    if not shapely.get_precision(axes).any():
        pairs = sites.pairs(lower, upper, segments=(a, b, pad[:, 0]))
        if pairs is None:
            boxes = shapely.linestrings(np.stack((lower, upper), axis=1))
            pairs = bounded_pairs(sites.tree, boxes, 1 << 19)
    if pairs is not None:
        segment, hit = pairs
        active = keep[hit]
        segment, hit = segment[active], hit[active]
        road = owner[segment]
        distance = segment_distance(*xy[hit].T, *a[segment].T, *b[segment].T)
        keep[hit[distance < (1 - OFFSET_GUARD) * setbacks[road]]] = False
        # Away from both ends the nearest edge follows the segment.
        # On unsimplified axes only the second offset around the pavement
        # needs a simplification guard. Keep the full guard at caps and joins.
        near = (distance <= (1 + OFFSET_GUARD) * reach[road]) & keep[hit]
        rows = np.flatnonzero(near)
        if not len(rows):
            return
        indices = segment[rows]
        delta = b[indices] - a[indices]
        along = np.einsum("ij,ij->i", xy[hit[rows]] - a[indices], delta)
        length = np.hypot(*delta.T)
        margin = reach[road[rows]]
        interior = (along > margin * length) & (along < (length - margin) * length)
        stable = _stable_axes(parts, coords, lines, reach[parents])[line[indices]]
        guard = np.where(stable, OFFSET_GUARD * ROOT_MARGIN_M, OFFSET_GUARD * margin)
        # Without vertex removal the round setback stays within its radius.
        # Even a join rounded to one chord spans at most 1.5 quadrant steps
        # (16 per quadrant), retaining cos(1.5*pi/64) > .997 of the radius.
        radius = setbacks[road[rows]]
        inside = interior & (distance[rows] < margin - guard)
        inside |= stable & (distance[rows] < .997 * radius)
        keep[hit[rows[inside]]] = False
        near[rows] &= keep[hit[rows]] & (~interior | (distance[rows] <= margin + guard))

        outer = np.where(stable, radius + 1e-8, (1 + OFFSET_GUARD) * radius)
        uncertain = rows[near[rows] & (distance[rows] <= outer)]
        if len(uncertain):
            exact, rows = np.unique(line[segment[uncertain]], return_inverse=True)
            offsets = shapely.buffer(parts[exact], setbacks[parents[exact]], quad_segs=16)
            points = hit[uncertain]
            keep[points[shapely.intersects_xy(offsets[rows], *xy[points].T)]] = False

        # Preserve whole junctions but query only stems within pavement reach.
        candidate = near & wide[road] & keep[hit]
        if candidate.any():
            pending.append((parts, parents, widths, line[segment[candidate]], hit[candidate]))
        return
    if len(parts):
        yield shapely.buffer(parts, setbacks[parents], quad_segs=16)
    if wide.any():
        pavement = route_strips(axes[wide], widths[wide])
        yield shapely.buffer(shapely.get_parts(pavement), ROOT_MARGIN_M, quad_segs=2)


def _stem_reservations(woodland, obstacles, sites, xy, keep):
    """Test round offsets separately and preserve the fitted pavement at junctions."""
    # Later roads or water can already exclude a stem near a junction.
    # Bound the retained batches and keep connected strips together.
    pending = []

    def resolve_pavement():
        for parts, parents, widths, lines, hits in pending:
            active = keep[hits]
            if active.any():
                pavement = _nearby_pavement(parts, parents, widths, np.unique(lines[active]))
                points = np.unique(hits[active])
                keep[points[_pavement_hits(pavement, xy[points])]] = False
        pending.clear()

    shapely.prepare(woodland)
    for start in range(0, len(obstacles), 512):
        batch = obstacles[start:start + 512]
        water = [g for g, setback, _ in batch if setback is None]
        if water:
            water = sites.nearby(np.asarray(water, dtype=object), WOODLAND_WATER_SETBACK_M, keep)
            yield shapely.buffer(shapely.make_valid(water), WOODLAND_WATER_SETBACK_M, quad_segs=16)
        roads = [row for row in batch if row[1] is not None]
        if not roads:
            continue
        axes, margins, widths = zip(*roads, strict=True)
        axes = np.asarray(axes, dtype=object)
        kinds = shapely.get_type_id(axes)
        linear = (kinds == shapely.GeometryType.LINESTRING) | (kinds == shapely.GeometryType.MULTILINESTRING)
        setbacks = np.where(linear, margins, PAVED_AREA_SETBACK_M)
        if not linear.all():
            areas = sites.nearby(axes[~linear], PAVED_AREA_SETBACK_M, keep)
            yield shapely.buffer(areas, PAVED_AREA_SETBACK_M, quad_segs=16)

        # Skip pavement entirely inside the round stem setback, allowing
        # for chord error at the joins of its 16-segment quadrants.
        widths = np.asarray(widths)
        reach = widths / 2 + ROOT_MARGIN_M
        wide = (widths > 0) & (~linear | (reach >= 0.99 * setbacks))
        wide = shapely.dwithin(woodland, axes, reach, where=wide, out=np.zeros_like(wide))
        if linear.any():
            yield from _linear_reservations(
                axes[linear], widths[linear], setbacks[linear], wide[linear], sites, xy, keep, pending,
            )
        areas = wide & ~linear
        if areas.any():
            pavement = sites.nearby(axes[areas], ROOT_MARGIN_M, keep)
            yield shapely.buffer(shapely.make_valid(pavement), ROOT_MARGIN_M, quad_segs=2)
        if len(pending) >= 8:
            resolve_pavement()
    resolve_pavement()


def woodland_stem_filter(woodland, features, openings=None, *, cache=None):
    # Resolve each OSM width once for both the cache identity and all
    # candidate batches. Keep water and roads in their original order.
    buildings, obstacles = [], []
    shapes = [woodland]
    rules = [BUILDING_SETBACK_M, WOODLAND_WATER_SETBACK_M, ROOT_MARGIN_M, openings is not None]
    if openings is not None:
        shapes.append(openings)
    for layer, geom, props in features:
        if layer == "transportation":
            tunnel = props.get("brunnel") == "tunnel"
            setback, width = _stem_setback(props), at_grade_width(props)
            rules.append((layer, tunnel, setback, width))
            if not tunnel:
                obstacles.append((geom, setback, width or 0.))
        elif layer == "building":
            buildings.append(geom)
            rules.append(layer)
        elif layer == "water":
            obstacles.append((geom, None, None))
            rules.append(layer)
        else:
            continue
        shapes.append(geom)

    def available(xy):
        keep = np.ones(len(xy), dtype=bool)
        if not len(xy):
            return keep
        # Each cohort is queried once. Stream obstacle buffers through its point index.
        xy = np.asarray(xy, dtype=float)[:, :2]
        sites = _StemIndex(xy, minimum=32768)
        reservations = chain(
            _building_reservations(buildings, sites, keep),
            _stem_reservations(woodland, obstacles, sites, xy, keep),
            () if openings is None else (openings,),
        )
        for batch in reservations:
            keep[sites.occupied(shapely.get_parts(batch), keep)] = False
        return keep

    if cache is None:
        return available

    return lambda xy: reuse_stem_mask(cache, xy, shapes, rules, available)


def habitat(
    source,
    *,
    stems=True,
    features=None,
    woodland_prior=None,
    woodland_openings=None,
    building_footprints=None,
    stem_radius=None,
):
    features = tuple(source.features if features is None else features)
    woods = [
        shapely.make_valid(geom)
        for layer, geom, props in features
        if layer == "landcover" and props.get("class") == "wood"
    ]
    if woodland_prior is not None and not woodland_prior.is_empty:
        woods.insert(0, woodland_prior)
    if not woods:
        return None
    excluded = list(
        woodland_surface_reservations(
            features,
            stems=stems,
            building_footprints=building_footprints,
        )
    )
    if woodland_openings is not None:
        excluded.append(woodland_openings)
    woodland = shapely.union_all(woods)
    if stem_radius is None or not stems:
        domain = woodland.difference(shapely.union_all(excluded))
        return woodland_clearance(domain, features) if stems else domain

    # Include competitors and the full distance queried for edge effects.
    reach = stem_radius + MIN_STEM_SPACING_M + max(EDGE_REGENERATION_M, POLYLEPIS_INTERIOR_DEPTH_M)
    window = shapely.box(-reach, -reach, reach, reach)

    def local_union(reservations):
        # Split after buffering so joins and holes survive. A source feature
        # can group thousands of disconnected parts across an entire tile.
        parts = shapely.get_parts(list(reservations))
        return shapely.union_all(parts[shapely.intersects(window, parts)])

    domain = woodland.difference(local_union(excluded))
    domain = domain.difference(local_union(woodland_route_reservations(domain, features)))
    # An empty domain also suppresses previously prepared mature stems.
    if not domain.is_empty and not shapely.intersects(domain, window):
        return woodland_clearance(woodland.difference(shapely.union_all(excluded)), features)
    return domain


def regional_woodland(
    source, features, reach, seed, receipts, woodland_prior, woodland_openings, *,
    polylepis, cluster_habitat, dense_canopy, woodland_establishment,
):
    stem_filter = None
    if (
        not getattr(source, "development_land_cover", True)
        and woodland_prior is not None
        and polylepis is None
        and cluster_habitat is None
        and dense_canopy is None
    ):
        domain = woodland_prior
        if not domain.is_empty:
            stem_filter = woodland_stem_filter(
                domain, features, woodland_openings, cache=getattr(source, "canopy_site_cache", None),
            )
    else:
        domain = habitat(
            source, features=features, woodland_prior=woodland_prior, woodland_openings=woodland_openings,
        )
    return mature_stand(
        source, domain, reach, seed, receipts,
        polylepis=polylepis, cluster_habitat=cluster_habitat, dense_canopy=dense_canopy,
        establishment=woodland_establishment, stem_filter=stem_filter,
    )
