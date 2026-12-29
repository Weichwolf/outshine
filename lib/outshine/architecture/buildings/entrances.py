"""Choose accessible entrances and fit their connections to solved terrain."""

from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import count as integers
from itertools import groupby, islice, pairwise, product, takewhile
from math import floor

import numpy as np
import shapely

from outshine.architecture.buildings.building_envelope import exposed_wall
from outshine.architecture.buildings.entrance_walks import (
    EntranceWalk,
    fit_entrance_walk,
)
from outshine.architecture.buildings.facade_layout import BAY_PITCH_M
from outshine.architecture.transport.bridges import slab
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.route_graph import NON_PUBLIC
from outshine.geometry.mesh_buffers import vertical_faces
from outshine.geometry.partition_cache import cached_boundary
from outshine.geometry.polygons import (
    polygonal_area,
    projected_triangles,
    projected_union,
)
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    SOIL_MATERIALS,
    WALK_MATERIALS,
    at_grade_width,
    cut_terrain,
    indexed_surface_elevations,
    partition_triangles,
    route_area,
    route_strips,
)
from outshine.terrain.wall_ground import WallGround, footing_meshes, footing_triangles

from .building_use import (
    DINING_USES,
    SHOP_TYPES,
    STOREFRONT_USES,
    occupants_by_building,
)
from .facade_layout import WINDOW_RECESS_M

DOOR_WIDTH_M = 1.35
DOOR_HEIGHT_M = 2.24
APPROACH_WIDTH_M = 2.05
APPROACH_WALL_GAP_M = 0.02
WALK_WIDTH_M = 1.55
PATH_OVERLAP_M = 0.45
SUPPORT_SAMPLE_M = 0.25
WALK_TURN_INSET_M = 0.35
LANDING_DEPTH_M = 0.72
TREAD_DEPTH_M = 0.30
APPROACH_DEPTH_M = LANDING_DEPTH_M + 3 * TREAD_DEPTH_M
SILL_MAX_STEP_M = 0.02
ENTRY_LANDING_M = 1.70
EXTERIOR_LANDING_M = 1.50
ENTRY_RAMP_M = 1.25
ENTRY_SLAB_DEPTH_M = 0.16
RISER_M = 0.165
MAX_FITTED_RISER_M = 0.18
SHARED_ENTRY_SPACING_M = 21.0
STREET_STOREY_M = 3.35
LOW_FRONT_MAX_HEIGHT_M = 5.4
ENTRY_REACH_M = 18.0
FLIGHT_RISERS = int(np.ceil(STREET_STOREY_M / (2 * RISER_M)))
PUBLIC_ENTRY_USES = DINING_USES | frozenset(
    {
        "shop",
        "pharmacy",
        "grocery",
        "cinema",
        "library",
        "lodging",
        "museum",
        "town_hall",
    }
)


@dataclass(frozen=True)
class EntranceFloor:
    footprint: shapely.Geometry
    origin: np.ndarray
    level: float
    gradient: np.ndarray
    excavated: bool = False

    def elevation(self, xy):
        return self.level + (xy - self.origin) @ self.gradient


@dataclass(frozen=True)
class Frontage:
    side: int
    station: float
    ground: float
    approach: shapely.Polygon
    low: bool
    sill: float | None = None
    floor: tuple[EntranceFloor, ...] = ()
    ramp: tuple[EntranceFloor, ...] = ()
    pave_landing: bool = False
    walk: EntranceWalk | None = None
    risers: int | None = None
    public_use: str | None = None
    stairs: shapely.Polygon | None = None
    upper: bool = False

    @property
    def public_entry(self):
        return self.public_use is not None

    def access_areas(self):
        yield self.approach
        if self.stairs is not None:
            yield self.stairs
        if self.walk is not None:
            yield self.walk.footprint
        for section in (*self.floor, *self.ramp):
            yield section.footprint

    @property
    def needs_paving(self):
        return self.sill is None or (
            self.walk is None and (bool(self.ramp) or self.pave_landing)
        )


@dataclass(frozen=True, slots=True)
class EntryCandidate:
    score: float
    side: int
    station: float
    point: np.ndarray
    axis: np.ndarray
    normal: np.ndarray
    approach: shapely.Polygon
    tie: np.ndarray
    depth: float = APPROACH_DEPTH_M
    direct: bool = False
    pave_landing: bool = False
    turn: np.ndarray | None = None


def edge_frame(a, b):
    span = b - a
    length = np.linalg.norm(span)
    axis = span / length
    return length, axis, axis[::-1] * [1, -1]


def door_opening(station, threshold):
    half = DOOR_WIDTH_M / 2
    return station - half, threshold, station + half, threshold + DOOR_HEIGHT_M


def street_room_side(polygon, front, height, grounded):
    if front is not None and (not front.low or front.public_use in STOREFRONT_USES):
        return front.side
    if grounded and height >= 2.75:
        exterior = np.asarray(polygon.exterior.coords)
        return int(np.argmax(np.linalg.norm(np.diff(exterior, axis=0), axis=1)))
    return None


def has_street_storey(form):
    height = form.top - form.bottom
    return bool(
        form.foundation
        and (height >= 6.4 or (form.group is not None and height >= 4.4))
    )


def _entry_strip(point, axis, normal, start, end, width):
    across = axis * (width / 2)
    first = point + start * normal
    last = point + end * normal
    return shapely.Polygon(
        [first - across, first + across, last + across, last - across]
    )


def _entry_strips(points, axis, normal, start, end, width):
    across = axis * (width / 2)
    first = points + start * normal
    last = points + np.asarray(end)[..., None] * normal
    return shapely.polygons(np.stack((first - across, first + across, last + across, last - across), axis=1))


def _access_network(area):
    routes = shapely.get_parts(area)
    shapely.prepare(routes)
    return shapely.STRtree(routes)


def _route_hits(network, probes, predicate):
    """Keep tree order, testing the prepared street or path against each door."""
    # STRtree normally prepares the query geometry. The long route outlines
    # are shared across many facades, while each probe is used only once.
    bounds = probes
    if predicate is shapely.dwithin:
        boxes = shapely.bounds(probes) + np.array([-1, -1, 1, 1]) * ENTRY_REACH_M
        bounds = shapely.box(*boxes.T)
    hits = network.query(bounds)
    if not hits.size:
        return hits
    if hits.ndim == 2:
        rows, routes = hits
        probes = probes[rows]
    else:
        routes = hits
    areas = network.geometries[routes]
    if predicate is shapely.dwithin:
        keep = shapely.dwithin(areas, probes, ENTRY_REACH_M)
    else:
        keep = predicate(areas, probes)
    return hits[..., keep]


def _direct_entries(polygon, points, axis, normal, paths, reserved, obstacles):
    """Test both pavement contacts along a facade before building landings."""
    found = {}
    for depth, overlap_start in (
        (LANDING_DEPTH_M, CONTACT_TOLERANCE_M),
        (LANDING_DEPTH_M + PATH_OVERLAP_M, LANDING_DEPTH_M),
    ):
        ties = _entry_strips(points, axis, normal, overlap_start, depth, WALK_WIDTH_M)
        # A path covering a tie is necessarily within entry reach of its door.
        rows, _ = _route_hits(paths, ties, shapely.covers)
        for row in np.unique(rows):
            if row in found:
                continue
            point = points[row]
            inside = _entry_strip(
                point, axis[row], normal[row], -ENTRY_LANDING_M - ENTRY_RAMP_M, -CONTACT_TOLERANCE_M, WALK_WIDTH_M,
            )
            if not polygon.covers(inside):
                continue
            landing = _entry_strip(point, axis[row], normal[row], CONTACT_TOLERANCE_M, depth, WALK_WIDTH_M)
            if not reserved.intersects(landing) and not obstacles.query(landing, "intersects").size:
                found[row] = landing, depth
    return found


def _flight_depth(count):
    landings = (count - 1) // FLIGHT_RISERS
    return max(APPROACH_DEPTH_M, LANDING_DEPTH_M + (count - 1) * TREAD_DEPTH_M) + (
        landings * (EXTERIOR_LANDING_M - TREAD_DEPTH_M)
    )


_RUNS = np.fromiter(
    takewhile(
        lambda run: run + WALK_WIDTH_M <= ENTRY_REACH_M, map(_flight_depth, integers(4))
    ),
    dtype=float,
)


def _landing_depths(points, axis, normal, bottom, ground):
    """Probe short flights together, then extend only unresolved doors."""
    depths = np.full(len(points), APPROACH_DEPTH_M)
    if ground is None:
        return depths
    across = np.array([-.5, 0, .5])[:, None] * (np.broadcast_to(axis, points.shape)[:, None] * APPROACH_WIDTH_M)
    normal = np.broadcast_to(normal, points.shape)
    split = FLIGHT_RISERS - 3
    pending = np.arange(len(points))
    for first, runs in ((4, _RUNS[:1]), (5, _RUNS[1:split]), (FLIGHT_RISERS + 1, _RUNS[split:])):
        if not len(pending):
            break
        ends = points[pending, None] + runs[:, None] * normal[pending, None]
        edges = ends[:, :, None, :] + across[pending, None]
        z = ground.heights(edges.reshape(-1, 2)).reshape(len(pending), len(runs), 3)
        rise = bottom - z.max(axis=2)
        counts = np.arange(first, first + len(runs))
        fits = np.isfinite(z).all(axis=2) & (rise <= counts * RISER_M)
        resolved = fits.any(axis=1)
        depths[pending[resolved]] = runs[fits[resolved].argmax(axis=1)]
        pending = pending[~resolved]
    return depths


def _dot(a, b):
    # Match the per-door dot products, including threshold rounding.
    return (a[:, None, :] @ b[:, :, None]).ravel()


def _walk_links(points, normals, ends, routes, offset):
    """Try both origins and tie depths in order for each door and route."""
    ties = np.empty(points.shape, dtype=float)
    distances = np.full(len(points), np.inf)
    for origins in (points, ends):
        rows = np.flatnonzero(~np.isfinite(distances))
        if not len(rows):
            break
        probes = origins[rows]
        if offset:
            probes = probes + offset * normals[rows, ::-1] * [-1, 1]
        connectors = shapely.shortest_line(shapely.points(probes), routes[rows])
        delta = shapely.get_coordinates(connectors).reshape(-1, 2, 2)[:, 1] - origins[rows]
        run = np.sqrt(_dot(delta, delta))
        target = origins[rows] + delta
        gap = target - points[rows]
        distance = np.sqrt(_dot(gap, gap))
        forward = _dot(gap, normals[rows])
        possible = (run > CONTACT_TOLERANCE_M) & (distance >= 2.35)
        possible &= forward >= np.maximum(.55 * distance, APPROACH_DEPTH_M)
        for depth in (PATH_OVERLAP_M, WALK_WIDTH_M):
            take = np.flatnonzero(possible)
            if not len(take):
                break
            ids = rows[take]
            tie = target[take] + depth * (delta[take] / run[take, None])
            axis = tie - ends[ids]
            across = axis[:, ::-1] * [-1, 1] * (WALK_WIDTH_M / (2 * np.sqrt(_dot(axis, axis))))[:, None]
            edges = shapely.linestrings(np.stack((tie - across, tie + across), axis=1))
            hit = shapely.covers(routes[ids], edges)
            ties[ids[hit]] = tie[hit]
            distances[ids[hit]] = distance[take[hit]]
            possible[take[hit]] = False
    return ties, distances


def _approach_links(
    points, axes, normals, ends, depths, aprons, eligible, paths, owners, routes, offset
):
    """Preserve route order while bounding work at busy junctions."""
    links = [[] for _ in points]
    active = np.flatnonzero(eligible[owners])
    for first in range(0, len(active), 512):
        ids = active[first:first + 512]
        rows = owners[ids]
        areas = paths.geometries[routes[ids]]
        ties, distances = _walk_links(points[rows], normals[rows], ends[rows], areas, offset)
        valid = np.flatnonzero(np.isfinite(distances))
        doors = rows[valid]
        forward = _dot(ties[valid] - ends[doors], normals[doors])
        valid = valid[(depths[doors] <= APPROACH_DEPTH_M) | (forward >= LANDING_DEPTH_M + PATH_OVERLAP_M)]
        if not len(valid):
            continue

        # Turn on the lower landing, clear of the stair and its guards.
        doors = rows[valid]
        skew = np.abs(_dot(ties[valid] - ends[doors], axes[doors])) > WALK_WIDTH_M / 2
        landing = np.where(skew, WALK_WIDTH_M, LANDING_DEPTH_M)
        inset = np.where(skew, WALK_WIDTH_M / 2, -WALK_TURN_INSET_M)
        turns = ends[doors] + inset[:, None] * normals[doors]
        access = shapely.linestrings(np.stack((turns, ties[valid]), axis=1))
        feet = _entry_strips(
            ends[doors], axes[doors], normals[doors], -TREAD_DEPTH_M, landing, WALK_WIDTH_M
        )
        walks = shapely.union(aprons[doors], route_strips(access, WALK_WIDTH_M))
        approaches = shapely.union(walks, feet)
        for k, i in enumerate(valid):
            links[rows[i]].append(
                (areas[i], ties[i], distances[i], turns[k], approaches[k], skew[k])
            )
    return links


def _walk_stations(a, b, normal, paths):
    edge = shapely.LineString(np.array([a, b]) + APPROACH_WALL_GAP_M * normal)
    nearby = _route_hits(paths, edge, shapely.intersects)
    if not len(nearby):
        return []
    contacts = shapely.get_parts(shapely.intersection(paths.geometries[nearby], edge))
    return [
        station
        for contact in contacts
        if WALK_WIDTH_M <= contact.length < APPROACH_WIDTH_M
        and 1.4 <= (station := edge.project(contact.centroid)) <= edge.length - 1.4
    ]


def _terminal_walks(paths, aprons, points, axes, normals, depths, eligible):
    """Keep cross traffic clear and reserve a full landing beyond the last riser."""
    rows = np.flatnonzero(eligible)
    if not len(rows):
        return {}
    across = np.array([-0.5, 0.5])[:, None] * (APPROACH_WIDTH_M * axes[rows, None])
    starts = points[rows, None] + across
    sides = shapely.linestrings(np.stack((
        starts + APPROACH_WALL_GAP_M * normals[rows, None],
        starts + depths[rows, None, None] * normals[rows, None],
    ), axis=2).reshape(-1, 2, 2))
    # Each door owns two consecutive side probes. Either hit blocks it.
    clear = np.ones(len(rows), dtype=bool)
    clear[_route_hits(paths, sides, shapely.intersects)[0] // 2] = False
    rows = rows[clear]
    if not len(rows):
        return {}
    runs = depths[rows] + WALK_WIDTH_M
    strips = _entry_strips(
        points[rows], axes[rows], normals[rows], APPROACH_WALL_GAP_M, runs, WALK_WIDTH_M
    )
    covered = np.unique(_route_hits(paths, strips, shapely.covers)[0])
    doors = rows[covered]
    ties = points[doors] + runs[covered, None] * normals[doors]
    landings = shapely.union(aprons[doors], strips[covered])
    return dict(zip(doors, zip(landings, ties, strict=True), strict=True))


def _flare_landing(approach, turn, tie, axis, normal, reserved, obstacles):
    """Carry the outside corner of a square landing into the oblique walk."""
    delta = tie - turn
    run = np.linalg.norm(delta)
    if run <= WALK_WIDTH_M + PATH_OVERLAP_M or delta @ normal <= 0:
        return approach
    outside = -np.sign(delta @ axis) * axis
    along = delta / run
    across = (normal @ along) * outside - (outside @ along) * normal
    radius = WALK_WIDTH_M / 2
    corner = turn + radius * (normal + outside)
    reach = min(1.5 * WALK_WIDTH_M, run - PATH_OVERLAP_M)
    edge = turn + reach * along + radius * across
    flare = shapely.Polygon([turn, corner, edge])
    if reserved.intersects(flare) or obstacles.query(flare, "intersects").size:
        return approach
    flare = shapely.snap(flare, approach, 1e-8)
    return shapely.remove_repeated_points(approach.union(flare), 1e-8)


def pier_side(pier, a, b):
    """Locate an intact street edge after the hall has split the footprint."""
    ring = shapely.orient_polygons(pier).exterior
    for side, (start, end) in enumerate(pairwise(ring.coords)):
        if start == tuple(a) and end == tuple(b):
            return side
    return None


def _door_stations(form, polygon, paths, neighbours, tall, street):
    """Yield possible doors in facade and station order before matching public routes."""
    for side, (a, b) in enumerate(pairwise(np.asarray(polygon.exterior.coords))):
        if np.linalg.norm(b - a) < 3.2:
            continue
        if getattr(form, "passages", ()) and not any(
            pier_side(pier, a, b) is not None for pier in form.piers
        ):
            continue
        length, axis, normal = edge_frame(a, b)
        if tall:
            pitch = length / max(1, round(length / BAY_PITCH_M))
            stations = np.arange(pitch / 2, length, pitch)
            visible = exposed_wall(
                a, b, form.bottom, form.bottom + STREET_STOREY_M, neighbours
            )
        else:
            stations = np.clip(np.array([0.5, 0.25, 0.75]) * length, 1.4, length - 1.4)
            if not street:
                stations = np.unique(
                    np.r_[stations, _walk_stations(a, b, normal, paths)]
                )
            visible = (
                exposed_wall(
                    a, b, form.bottom, form.bottom + DOOR_HEIGHT_M + 0.15, neighbours
                )
                if neighbours
                else None
            )
        if visible is not None:
            doors = shapely.box(stations - .78, form.bottom, stations + .78, form.bottom + DOOR_HEIGHT_M + .15)
            stations = stations[shapely.covers(visible, doors)]
        points = a + stations[:, None] * axis
        for u, point in zip(stations, points, strict=True):
            yield side, length, u, point, axis, normal


def _street_reservations(reserved, footprint):
    """Share nearby street edges across doors and turns on the same building."""
    west, south, east, north = footprint.bounds
    reach = ENTRY_REACH_M + WALK_WIDTH_M
    bounds = west - reach, south - reach, east + reach, north + reach
    local = shapely.clip_by_rect(reserved, *bounds)
    # Rectangle clipping can split a courtyard into an invalid polygon.
    return shapely.box(*bounds), local if local.is_valid else reserved


def _entry_candidates(
    form,
    paths,
    obstacles,
    reserved,
    neighbours,
    tall,
    *,
    street=False,
    offset=0.0,
    ground=None,
):
    polygon = shapely.orient_polygons(form.polygon)
    candidates = []
    window = None
    doors = _door_stations(form, polygon, paths, neighbours, tall, street)
    # Bound door × flight × tread-edge samples while sharing spatial
    # queries across the short walls of the same building.
    while batch := tuple(islice(doors, 64)):
        points, axes, normals = np.asarray([door[3:] for door in batch]).transpose(1, 0, 2)
        rows, routes = _route_hits(paths, shapely.points(points), shapely.dwithin)
        if not len(rows):
            continue
        used, owners = np.unique(rows, return_inverse=True)
        points, axes, normals = points[used], axes[used], normals[used]
        direct = {} if street else _direct_entries(polygon, points, axes, normals, paths, reserved, obstacles)
        interiors = _entry_strips(points, axes, normals, -ENTRY_LANDING_M, -CONTACT_TOLERANCE_M, WALK_WIDTH_M)
        fits = shapely.covers(polygon, interiors)
        depths = np.full(len(points), APPROACH_DEPTH_M)
        depths[fits] = _landing_depths(points[fits], axes[fits], normals[fits], form.bottom, ground)
        aprons = _entry_strips(points, axes, normals, APPROACH_WALL_GAP_M, depths, APPROACH_WIDTH_M)
        fits &= ~shapely.intersects(polygon, aprons) & ~shapely.intersects(reserved, aprons)
        fits[obstacles.query(aprons, "intersects")[0]] = False
        on_route = np.zeros(len(points), dtype=bool)
        on_route[_route_hits(paths, aprons, shapely.intersects)[0]] = True
        ends = points + depths[:, None] * normals
        links = _approach_links(
            points, axes, normals, ends, depths, aprons, fits & ~on_route,
            paths, owners, routes, offset,
        )
        terminals = {} if street else _terminal_walks(
            paths, aprons, points, axes, normals, depths, fits & on_route
        )
        for row, index in enumerate(used):
            side, length, u, point, axis, normal = batch[index]
            if row in direct:
                landing, depth = direct[row]
                candidates.append(
                    EntryCandidate(
                        0.2 * abs(u - length / 2),
                        side,
                        u,
                        point,
                        axis,
                        normal,
                        landing,
                        point + depth * normal,
                        direct=True,
                        pave_landing=depth > LANDING_DEPTH_M,
                    )
                )
            if not fits[row]:
                continue
            depth = float(depths[row])
            if on_route[row]:
                if row not in terminals:
                    continue
                approach, tie = terminals[row]
                if polygon.intersects(approach) or reserved.intersects(approach):
                    continue
                if obstacles.query(approach, "intersects").size:
                    continue
                candidates.append(
                    EntryCandidate(
                        depth + 0.2 * abs(u - length / 2),
                        side,
                        u,
                        point,
                        axis,
                        normal,
                        approach,
                        tie,
                        depth=depth,
                    )
                )
                continue
            for route, tie, distance, turn, approach, skew in links[row]:
                if skew:
                    approach = _flare_landing(
                        approach, turn, tie, axis, normal, reserved, obstacles
                    )
                if street:
                    if window is None:
                        window, nearby = _street_reservations(reserved, polygon)
                    local = nearby if window.contains_properly(approach) else reserved
                    overlap = approach.intersection(local)
                    if not shapely.Point(tie).buffer(WALK_WIDTH_M).covers(
                        overlap
                    ) or not route.covers(overlap.buffer(-CONTACT_TOLERANCE_M)):
                        continue
                    approach = approach.difference(local)
                    if approach.geom_type == "MultiPolygon":
                        # Retriangulated street edges can leave isolated slivers
                        # inside the carriageway at the mesh contact tolerance.
                        parts = [
                            part
                            for part in approach.geoms
                            if not part.buffer(-CONTACT_TOLERANCE_M).is_empty
                        ]
                        if len(parts) != 1 or not parts[0].covers(aprons[row].centroid):
                            continue
                        approach = parts[0]
                    if approach.geom_type != "Polygon" or approach.interiors:
                        continue
                if polygon.intersects(approach) or (
                    not street and reserved.intersects(approach)
                ):
                    continue
                if obstacles.query(approach, "intersects").size:
                    continue
                score = distance + abs(u - length / 2) * 0.20
                candidates.append(
                    EntryCandidate(
                        score,
                        side,
                        u,
                        point,
                        axis,
                        normal,
                        approach,
                        tie,
                        depth=depth,
                        turn=turn,
                    )
                )
    return candidates


def _projected_faces(meshes):
    for points, faces in meshes:
        if len(faces):
            yield np.asarray(points)[np.asarray(faces), :2]


def _surface_areas(xy):
    panels = shapely.polygons(xy)
    return panels[shapely.area(panels) > CONTACT_TOLERANCE_M**2]


def _pavement_area(meshes, *, cache, grid_size=None):
    """Reuse only the projected destination. Stair and sill fits use live heights."""
    batches = tuple(_projected_faces(meshes))
    if not batches:
        return shapely.GeometryCollection()

    def dissolve():
        if all(xy.shape[1] == 3 for xy in batches):
            return projected_triangles(np.concatenate(batches), grid_size, CONTACT_TOLERANCE_M**2)
        return projected_union(
            np.concatenate([_surface_areas(xy) for xy in batches]), grid_size=grid_size,
        )

    if cache is None:
        return dissolve()
    recipe = ("entry-pavement-v2", shapely.__version__, shapely.geos_version, CONTACT_TOLERANCE_M, grid_size)
    digest = sha256(repr(recipe).encode())
    for xy in batches:
        digest.update(repr((xy.shape, xy.dtype.str)).encode())
        digest.update(np.ascontiguousarray(xy))
    return cached_boundary(cache, digest.hexdigest(), dissolve)


def _entry_support(rows, meshes):
    """Index only triangles near the sill, landing and approach sample strips."""
    points = np.array([c.point for _, _, c in rows])
    ends = np.array([c.point + c.depth * c.normal for _, _, c in rows])
    ties = np.array([c.tie for _, _, c in rows])
    # All samples lie within half a strip width of these two segments.
    # Include the seam probes and keep spanning triangles whole.
    margin = max(APPROACH_WIDTH_M, WALK_WIDTH_M, DOOR_WIDTH_M) / 2 + CONTACT_TOLERANCE_M
    low = np.minimum(np.minimum(points, ends), ties) - margin
    high = np.maximum(np.maximum(points, ends), ties) + margin
    return [indexed_surface_elevations(mesh, local_probes=True) for mesh in footing_meshes(low, high, meshes)]


def _entry_ground(candidate, support):
    end = candidate.point + candidate.normal * candidate.depth
    landing = end + np.outer([-0.5, 0, 0.5], candidate.axis * APPROACH_WIDTH_M)
    delta = candidate.tie - end
    length = np.linalg.norm(delta)
    sections = np.linspace(0.0, 1.0, 1 + int(np.ceil(length / SUPPORT_SAMPLE_M)))
    across = delta[::-1] * [-1, 1] / length
    walk = end + np.outer(sections, delta)
    strip = walk[:, None, :] + np.outer([-0.45, 0.0, 0.45], across * WALK_WIDTH_M)
    points = np.vstack((landing, strip.reshape(-1, 2)))
    z = np.maximum.reduce([sample(points) for sample in support])
    if not np.isfinite(z).all() or np.ptp(z[:3]) >= 0.18:
        return None
    heights = z[3:].reshape(-1, 3)
    # Bound the excess rise across every interval, including the full approach.
    limit = sections[:, None] * (length * MAXIMUM_GRADE)
    for profile in (heights, -heights):
        residual = profile - limit
        if np.any(residual - np.minimum.accumulate(residual, axis=0) > SILL_MAX_STEP_M):
            return None
    return float(z[:3].max())


def _direct_sills(candidates, samples, bottoms):
    """Probe ranked thresholds together on the same unmodified pavement."""
    points = np.array([c.point for c in candidates])
    normal = np.array([c.normal for c in candidates])
    axis = np.array([c.axis for c in candidates])
    depth = np.array([(c.tie - c.point) @ c.normal for c in candidates])
    along = np.linspace(CONTACT_TOLERANCE_M, depth, 4, axis=1)
    across = np.linspace(-DOOR_WIDTH_M / 2, DOOR_WIDTH_M / 2, 5)
    probes = (
        points[:, None, None]
        + along[:, :, None, None] * normal[:, None, None]
        + across[None, :, None] * axis[:, None, None]
    )
    xy = probes.reshape(-1, 2)
    heights = np.maximum.reduce([sample(xy) for sample in samples]).reshape(len(points), 4, 5)
    finite = np.isfinite(heights).all(axis=(1, 2))
    heights[~finite] = 0
    sill = np.maximum(bottoms, heights[:, 0].max(axis=1))
    valid = (
        finite
        & (sill - bottoms <= ENTRY_RAMP_M * MAXIMUM_GRADE)
        & (sill - heights[:, 0].min(axis=1) <= SILL_MAX_STEP_M)
        & (np.max(abs(np.diff(heights, axis=1)), axis=(1, 2)) <= MAXIMUM_GRADE * (along[:, 1] - along[:, 0]))
        & (np.max(abs(np.diff(heights, axis=2)), axis=(1, 2)) <= MAXIMUM_GRADE * (across[1] - across[0]))
    )
    return [float(z) if ok else None for z, ok in zip(sill, valid, strict=True)]


def _paving_sill(candidate, samples, sill, support):
    indices = support.index.query(candidate.approach, "intersects")
    panels = support.index.geometries[indices]
    covered = shapely.intersection(panels, candidate.approach)
    inside = shapely.area(covered) > CONTACT_TOLERANCE_M**2
    if np.any(np.linalg.norm(support.slopes[indices[inside]], axis=1) > MAXIMUM_GRADE):
        return None
    origin = candidate.point + CONTACT_TOLERANCE_M * candidate.normal
    positions = origin + np.array([[-0.5, 0.0], [0.5, 0.0], [-0.5, 1.0]]) @ np.stack(
        (candidate.axis * WALK_WIDTH_M, candidate.tie - origin)
    )
    heights = np.maximum.reduce([sample(positions) for sample in samples])
    if not np.isfinite(heights).all():
        return None
    gradient = np.linalg.solve(positions[1:] - positions[0], heights[1:] - heights[0])
    tolerance = SILL_MAX_STEP_M / 2
    contact = support.open_floor(
        candidate.approach,
        positions[0],
        heights[0],
        gradient,
        support_depth=tolerance,
        cut_depth=tolerance,
    )
    return sill if contact is not None else None


def entrance_treads(rise, count=None):
    if count is None:
        count = int(np.ceil(rise / RISER_M))
    if count <= 0:
        return iter(())
    flights = 1 + (count - 1) // FLIGHT_RISERS
    depths = np.full(count, TREAD_DEPTH_M)
    depths[0] = max(LANDING_DEPTH_M, APPROACH_DEPTH_M - (count - 1) * TREAD_DEPTH_M)
    depths[np.arange(1, flights) * count // flights] = EXTERIOR_LANDING_M
    edges = np.r_[0.0, np.cumsum(depths)]
    return (
        (begin, end, i * rise / count) for i, (begin, end) in enumerate(pairwise(edges))
    )


def _tread_footprints(candidate, rise, count):
    for start, stop, drop in entrance_treads(rise, count):
        footprint = _entry_strip(
            candidate.point,
            candidate.axis,
            candidate.normal,
            start,
            stop,
            APPROACH_WIDTH_M,
        )
        yield footprint, drop


def _stoop_supported(candidate, bottom, landing, ground, count=None):
    if ground.height_range(candidate.approach) is None:
        return False
    skirt = landing - ENTRY_SLAB_DEPTH_M
    for footprint, drop in _tread_footprints(candidate, bottom - landing, count):
        level = bottom - drop
        if (
            ground.open_floor(
                footprint,
                candidate.point,
                level,
                np.zeros(2),
                support_depth=level - skirt,
            )
            is None
        ):
            return False
    return True


def _entrance_floor(candidate, bottom, sill, ground, *, cut_area=None):
    profile = [(-WINDOW_RECESS_M, sill), (0.0, sill)]
    if sill > bottom:
        profile = [
            (-ENTRY_LANDING_M - ENTRY_RAMP_M, bottom),
            (-ENTRY_LANDING_M, sill),
            (0.0, sill),
        ]
    point, axis, normal = candidate.point, candidate.axis, candidate.normal
    floors = []
    for (start, lower), (end, higher) in pairwise(profile):
        floor = _entry_strip(point, axis, normal, start, end, DOOR_WIDTH_M)
        origin = point + start * normal
        gradient = normal * ((higher - lower) / (end - start))
        excavated = False
        if ground is not None:
            open_area = ground.open_floor(floor, origin, lower, gradient)
            if open_area is None:
                if cut_area is None or not cut_area.buffer(CONTACT_TOLERANCE_M).covers(
                    floor
                ):
                    return None
                if (
                    ground.open_floor(
                        floor, origin, lower, gradient, cut_depth=ENTRY_SLAB_DEPTH_M
                    )
                    is None
                ):
                    return None
                excavated = True
            else:
                floor = open_area
        if not floor.is_empty:
            floors.append(EntranceFloor(floor, origin, lower, gradient, excavated))
    return tuple(floors)


def _approach_ramp(candidate, bottom, ground):
    point, axis, normal = candidate.point, candidate.axis, candidate.normal
    end = point + APPROACH_DEPTH_M * normal
    contact = shapely.LineString(end + np.outer([-0.5, 0.5], axis * WALK_WIDTH_M))
    edges = ground.height_range(contact)
    if edges is None or edges[1] - edges[0] > SILL_MAX_STEP_M:
        return None
    reach = APPROACH_DEPTH_M - LANDING_DEPTH_M
    if abs(edges[1] - bottom) > reach * MAXIMUM_GRADE + ENTRY_RAMP_M * MAXIMUM_GRADE:
        return None
    landing = _entry_strip(point, axis, normal, 0, LANDING_DEPTH_M, WALK_WIDTH_M)
    levels = ground.height_range(landing)
    if levels is None:
        return None
    sill = max(bottom, levels[1])
    rise = sill - edges[1]
    if (
        abs(rise) > reach * MAXIMUM_GRADE
        or sill - bottom > ENTRY_RAMP_M * MAXIMUM_GRADE
    ):
        return None
    ramp = _entry_strip(
        point, axis, normal, LANDING_DEPTH_M, APPROACH_DEPTH_M, WALK_WIDTH_M
    )
    sections = []
    for area, origin, gradient in (
        (landing, point, np.zeros(2)),
        (ramp, point + LANDING_DEPTH_M * normal, -normal * (rise / reach)),
    ):
        exposed = ground.open_floor(
            area, origin, sill, gradient, support_depth=ENTRY_SLAB_DEPTH_M
        )
        if exposed is None:
            return None
        sections.append(EntranceFloor(exposed, origin, sill, gradient))
    return sill, tuple(sections)


def _door_clear(candidate, sill, ground):
    edges = candidate.point + np.outer([-0.5, 0.5], candidate.axis * DOOR_WIDTH_M)
    return (
        ground.buried(
            *edges, sill + CONTACT_TOLERANCE_M, sill + DOOR_HEIGHT_M, clearance=0.0
        )
        is None
    )


def _walk_options(stoops, fronts, forms, occupants, ranked):
    """Try the selected door first, then other bays serving the same tenant."""
    yield from stoops.items()
    for i, _, candidate in ranked:
        if i not in stoops or candidate.direct or candidate is stoops[i]:
            continue
        front = fronts[i]
        if (
            not front.public_entry
            or front.walk is not None
            or forms[i].group is not None
        ):
            continue
        if _nearest_occupant(occupants[i], candidate.point) == _nearest_occupant(
            occupants[i], stoops[i].point
        ):
            yield i, candidate


def _walk_reservation(candidate):
    landing = _entry_strip(
        candidate.point,
        candidate.axis,
        candidate.normal,
        0,
        EXTERIOR_LANDING_M,
        WALK_WIDTH_M,
    )
    # Snapping a clipped street tie may collapse slivers into dangling lines.
    return landing, polygonal_area(candidate.approach.union(landing, grid_size=1e-6))


def _walk_outlines(candidate, landing, area):
    """Sweep the walk first. Keep the wider apron for constrained grade fits."""
    if candidate.turn is not None:
        path = shapely.LineString([candidate.point, candidate.turn, candidate.tie])
        strip = path.buffer(WALK_WIDTH_M / 2, cap_style="flat", quad_segs=12)
        outline = strip.union(landing, grid_size=1e-6)
        available = area.buffer(CONTACT_TOLERANCE_M)
        if available.covers(outline):
            yield outline
        else:
            # Preserve the clipped street contact while removing the extra
            # width reserved for stair cheeks. Keep a continuous walking strip.
            frame = candidate.point, candidate.axis, candidate.normal
            strip = _entry_strip(*frame, 0, candidate.depth, WALK_WIDTH_M)
            if available.covers(strip):
                apron = _entry_strip(*frame, 0, candidate.depth, APPROACH_WIDTH_M)
                trimmed = area.difference(apron, grid_size=1e-6).union(
                    strip, grid_size=1e-6
                )
                if trimmed.geom_type == "Polygon" and not trimmed.interiors:
                    yield trimmed
    yield area


def _level_entry_walk(candidate, bottom, ground, routes, landing, area):
    doorway = shapely.LineString(
        candidate.point + np.outer([-0.5, 0.5], candidate.axis * WALK_WIDTH_M)
    )
    course = shapely.LineString(
        [candidate.point, candidate.turn, candidate.tie]
        if candidate.turn is not None
        else [candidate.point, candidate.point + candidate.normal * candidate.depth]
    )
    for outline in _walk_outlines(candidate, landing, area):
        walk = fit_entrance_walk(
            outline,
            landing,
            doorway,
            bottom,
            WALK_WIDTH_M,
            ground,
            routes,
            course=course,
        )
        if walk is not None:
            return walk
    return None


def _upgrade_stoops(fronts, candidates, forms, ground, footways, reserved):
    if (
        ground is None
        or not footways
        or not any(f.sill is None for f in fronts.values())
    ):
        return
    candidates = tuple(candidates)
    if not candidates:
        return
    # Keep whole pavement triangles around each approach and the exterior
    # landing. A triangle can span the strip without a vertex inside it.
    bounds = shapely.bounds([c.approach for _, c in candidates])
    points = np.array([c.point for _, c in candidates])
    margin = EXTERIOR_LANDING_M + WALK_WIDTH_M
    low = np.minimum(bounds[:, :2], points) - margin
    high = np.maximum(bounds[:, 2:], points) + margin
    panels = list(footing_triangles(low, high, footways.values()))
    if not panels:
        return
    walks = WallGround.from_triangles(np.concatenate(panels))
    owners = np.asarray(tuple(fronts))
    approaches = shapely.STRtree([front.approach for front in fronts.values()])
    relocated = []
    for i, candidate in candidates:
        if fronts[i].walk is not None:
            continue
        if not walks.index.query(candidate.approach, "intersects").size:
            continue
        front = fronts[i]
        bottom = forms[i].bottom
        landing, area = _walk_reservation(candidate)
        if reserved.intersects(area) or any(
            area.intersects(other) for other in relocated
        ):
            continue
        nearby = approaches.query(area, "intersects")
        possible = approaches.geometries[nearby[owners[nearby] != i]]
        if np.any(
            shapely.area(shapely.intersection(area, possible)) > CONTACT_TOLERANCE_M
        ):
            continue
        floor = _entrance_floor(candidate, bottom, bottom, ground)
        if floor is None:
            continue
        if not _door_clear(candidate, bottom, ground):
            continue
        walk = _level_entry_walk(candidate, bottom, ground, walks, landing, area)
        if walk is not None:
            if candidate.side != front.side or candidate.station != front.station:
                relocated.append(area)
            fronts[i] = replace(
                front,
                side=candidate.side,
                station=candidate.station,
                approach=area,
                ground=bottom,
                sill=bottom,
                floor=floor,
                walk=walk,
                stairs=None,
            )


def _stair_contact(candidate, approach):
    point, axis, normal = candidate.point, candidate.axis, candidate.normal
    end = point + candidate.depth * normal
    edge = shapely.LineString(end + np.outer([-0.5, 0.5], axis * APPROACH_WIDTH_M))
    stairs = _entry_strip(point, axis, normal, 0, candidate.depth, APPROACH_WIDTH_M)
    area = approach.difference(stairs, grid_size=1e-6)
    if area.geom_type != "Polygon" or area.is_empty:
        return None
    start = area.intersection(
        _entry_strip(
            end,
            axis,
            normal,
            -CONTACT_TOLERANCE_M,
            ENTRY_SLAB_DEPTH_M / 2,
            APPROACH_WIDTH_M,
        )
    )
    return area, start, edge


def _raised_landing(candidate, bottom, level, ground, count):
    """Lift the foot only enough to clear soil beneath each equal riser."""
    for i, (footprint, _) in enumerate(
        _tread_footprints(candidate, bottom - level, count)
    ):
        if not i:
            continue
        heights = ground.height_range(footprint)
        if heights is None:
            return None
        # Tread i sits at bottom + (level - bottom) * i / count.
        level = max(level, bottom + (heights[1] - bottom) * count / i)
    if level >= bottom or int(np.ceil((bottom - level) / RISER_M)) != count:
        return None
    return level


def _fit_stair_approach(candidate, bottom, ground, routes):
    """Fit the lower landing to the public path when the raw soil is too steep."""
    target = routes.heights(candidate.tie[None, :])[0]
    if not np.isfinite(target) or target >= bottom:
        return None
    count = min(
        int(np.ceil((bottom - target) / RISER_M)),
        int(np.searchsorted(_RUNS, candidate.depth)) + 4,
    )
    if _flight_depth(count) != candidate.depth:
        return None
    level = max(target, bottom - count * MAX_FITTED_RISER_M)
    if not _stoop_supported(candidate, bottom, level, ground, count):
        lifted = _raised_landing(candidate, bottom, level, ground, count)
        if (
            lifted is None
            or lifted <= level
            or not _stoop_supported(candidate, bottom, lifted, ground, count)
        ):
            return None
        level = lifted
    contact = _stair_contact(candidate, candidate.approach)
    if contact is None:
        return None
    walk = fit_entrance_walk(*contact, level, WALK_WIDTH_M, ground, routes)
    if walk is not None:
        return level, count, walk
    return None


def _level_stair_contacts(fronts, candidates, forms, ground, route_ground):
    """Tie the lower riser to a level edge while retaining the public surface."""
    if ground is None:
        return
    for index, candidate in candidates.items():
        front = fronts[index]
        if front.walk is not None:
            continue
        contact = _stair_contact(candidate, front.approach)
        if contact is None:
            continue
        area, start, edge = contact
        levels = ground.height_range(edge)
        if levels is None or levels[1] - levels[0] <= SILL_MAX_STEP_M:
            continue
        bottom = forms[index].bottom
        count = int(np.ceil((bottom - front.ground) / RISER_M))
        faces = ground.index.query(area, "intersects")
        grade = max(
            MAXIMUM_GRADE, np.linalg.norm(ground.slopes[faces], axis=1).max(initial=0)
        )
        for level in (
            front.ground,
            max(bottom - count * MAX_FITTED_RISER_M, levels[0]),
        ):
            if level != front.ground and not _stoop_supported(
                candidate, bottom, level, ground, count
            ):
                continue
            walk = fit_entrance_walk(
                area, start, edge, level, WALK_WIDTH_M, ground, route_ground(), grade=grade
            )
            if walk is not None:
                fronts[index] = replace(front, walk=walk, ground=level, risers=count)
                break


def _stair_course(candidate):
    end = candidate.point + candidate.normal * candidate.depth
    turn = candidate.turn
    if turn is None:
        return [end, candidate.tie]
    if (turn - end) @ candidate.normal > 0:
        return [end, turn, candidate.tie]
    return [turn, candidate.tie]


def _shorter_flights(group, fronts, stoops, forms, ground):
    """Trade one riser for a higher landing within the same stair footprint."""
    highest = max(fronts[j].ground for j in group)
    adjusted = {}
    for j in group:
        front, candidate = fronts[j], stoops[j]
        count = front.risers
        if not count or count < 3 or _flight_depth(count - 1) != candidate.depth:
            continue
        bottom = forms[j].bottom
        level = front.ground + (bottom - front.ground) / count
        if level <= highest and _stoop_supported(
            candidate, bottom, level, ground, count - 1
        ):
            adjusted[j] = replace(front, ground=level, risers=count - 1)
    return adjusted


def _fit_court(
    group, fronts, stoops, forms, ground, routes, area, starts, edges, clear=None
):
    faces = ground.index.query(area, "intersects")
    grade = max(
        MAXIMUM_GRADE, np.linalg.norm(ground.slopes[faces], axis=1).max(initial=0)
    )
    courses = shapely.MultiLineString([_stair_course(stoops[j]) for j in group])
    doorway = shapely.union_all(edges)

    def fit(entries, limit, outline, landings=starts):
        return fit_entrance_walk(
            outline,
            landings[0],
            doorway,
            entries[group[0]].ground,
            WALK_WIDTH_M,
            ground,
            routes,
            grade=limit,
            course=courses,
            additional_landings=tuple(
                (part, entries[j].ground)
                for part, j in zip(landings[1:], group[1:], strict=True)
            ),
        )

    walk = fit(fronts, MAXIMUM_GRADE, area)
    if walk is None:
        alternatives = _shorter_flights(group, fronts, stoops, forms, ground)
        if alternatives:
            walk = fit(
                {j: alternatives.get(j, fronts[j]) for j in group}, MAXIMUM_GRADE, area
            )
            if walk is not None:
                fronts.update(alternatives)
        if walk is None and grade > MAXIMUM_GRADE:
            return fit(fronts, grade, area)
    if walk is None or clear is None:
        return walk

    # Try one extra solve per court, prioritizing the sharpest inside turn.
    candidates = []
    for j in group:
        taper = _inside_taper(stoops[j])
        if taper is None:
            continue
        sharpness, flare = taper
        if clear(j, flare) and not area.buffer(CONTACT_TOLERANCE_M).covers(flare):
            candidates.append((sharpness, tuple(stoops[j].point), j, flare))
    if not candidates:
        return walk
    _, _, j, flare = max(candidates)
    approach = fronts[j].approach.union(flare, grid_size=1e-6)
    contact = _stair_contact(stoops[j], approach)
    if contact is None:
        return walk
    expanded = area.union(contact[0], grid_size=1e-6)
    if expanded.geom_type != "Polygon" or expanded.interiors:
        return walk
    landings = list(starts)
    landings[group.index(j)] = contact[1]
    trial = fit(fronts, MAXIMUM_GRADE, expanded, landings)
    if trial is None:
        return walk
    fronts[j] = replace(fronts[j], approach=approach)
    return trial


def _inside_taper(candidate):
    """Join the inside cheek to the walking edge without a soil notch."""
    if candidate.turn is None:
        return None
    end = candidate.point + candidate.depth * candidate.normal
    delta = candidate.tie - candidate.turn
    run = np.linalg.norm(delta)
    forward = (candidate.turn - end) @ candidate.normal
    if forward <= 0 or run <= WALK_WIDTH_M + PATH_OVERLAP_M:
        return None
    along = delta / run
    side = np.sign(along @ candidate.axis) * candidate.axis
    if along @ candidate.normal <= 0 or not side.any():
        return None
    across = (candidate.normal @ along) * side - (side @ along) * candidate.normal
    cheek = end + (APPROACH_WIDTH_M / 2) * side
    edge = candidate.turn + WALK_WIDTH_M * along + (WALK_WIDTH_M / 2) * across
    flare = shapely.Polygon([end, cheek, edge, candidate.turn])
    return (along @ side, flare) if flare.is_valid else None


def _shared_stair_walks(fronts, stoops, ground, route_ground, pending_shared, forms, clear):
    """Give intersecting stair approaches one surface with all riser levels pinned."""
    ids = [i for i in stoops if fronts[i].stairs is not None]
    if ground is None or len(ids) < 2 or not any(fronts[i].walk for i in ids):
        return
    index = shapely.STRtree([fronts[i].approach for i in ids])

    seen = set()
    for k, i in enumerate(ids):
        if k in seen or fronts[i].walk is None:
            continue
        pending = [k]
        group = []
        while pending:
            j = pending.pop()
            if j in seen:
                continue
            seen.add(j)
            group.append(ids[j])
            pending.extend(index.query(index.geometries[j], "intersects"))
        if len(group) < 2:
            continue
        contacts = [_stair_contact(stoops[j], fronts[j].approach) for j in group]
        if None in contacts:
            continue
        areas, starts, edges = zip(*contacts, strict=True)
        area = shapely.union_all(areas, grid_size=1e-6)
        if area.geom_type != "Polygon":
            continue
        walk = _fit_court(
            group, fronts, stoops, forms, ground, route_ground(), area, starts, edges, clear
        )
        if walk is not None:
            pending_shared.difference_update(group)
            for j in group:
                fronts[j] = replace(fronts[j], walk=walk)


def _public_frontages(footprints, features):
    observations = [
        (
            shape,
            SHOP_TYPES.get(tags.get("subclass"), "shop")
            if tags["class"] == "shop"
            else tags["class"],
        )
        for layer, shape, tags in features
        if layer == "poi"
        and shape.geom_type == "Point"
        and tags.get("class") in PUBLIC_ENTRY_USES
        and tags.get("access") not in NON_PUBLIC
        and all(tags.get(key) in (None, "", 0, "0") for key in ("level", "layer"))
    ]
    return occupants_by_building(footprints, observations)


def _nearest_occupant(observations, point):
    door = shapely.Point(point)
    return min(
        observations,
        key=lambda item: (door.distance(item[0]), item[1], item[0].x, item[0].y),
    )


def _entry_use(observations, point):
    return _nearest_occupant(observations, point)[1] if observations else None


def _street_contacts(transport, carriageways, excluded):
    """Allow public local street edges only where the built carriageway agrees."""
    local = []
    barriers = [excluded]
    for shape, tags in transport:
        if tags.get("class") == "path" or not (width := at_grade_width(tags)):
            continue
        public = (
            tags.get("class") in {"minor", "service"}
            and tags.get("access") not in NON_PUBLIC
            and tags.get("foot") not in NON_PUBLIC
        )
        (local if public else barriers).append(route_area(shape, width))
    streets = carriageways.intersection(shapely.union_all(local)).difference(
        shapely.union_all(barriers)
    )
    return _access_network(streets)


def _courtyard_offsets(candidate, stairs):
    """Aim through the gap between stairs on opposite sides of a court."""
    if candidate.turn is None:
        return
    point, normal, axis = candidate.point, candidate.normal, candidate.axis
    reach = (candidate.tie - point) @ normal - PATH_OVERLAP_M
    sides = ([], [])
    for flight in stairs:
        xy = shapely.get_coordinates(flight) - point
        along, across = xy @ normal, xy @ axis
        if along.min() <= candidate.depth or along.max() >= reach:
            continue
        if across.min() > 0:
            sides[1].append((across.min(), along.min(), along.max()))
        elif across.max() < 0:
            sides[0].append((across.max(), along.min(), along.max()))
    if not all(sides):
        return
    left, a, b = max(sides[0])
    right, c, d = min(sides[1])
    if right - left < WALK_WIDTH_M or min(b, d) <= max(a, c):
        return
    center = (left + right) / 2
    run = (max(a, c) + min(b, d)) / 2
    # Project from each possible landing turn through the gap to the street.
    for shift in (-WALK_TURN_INSET_M, WALK_WIDTH_M / 2):
        turn = candidate.depth + shift
        if run > turn:
            offset = center * (reach - turn) / (run - turn)
            if abs(offset) <= ENTRY_REACH_M:
                yield offset


def _entrance_cells(area):
    x0, y0, x1, y1 = (floor(v / ENTRY_REACH_M) for v in area.bounds)
    return product(range(x0, x1 + 1), range(y0, y1 + 1))


def frontages(forms, neighbours, features, water, ground, pavement, wall_ground=None, *, cache=None):
    eligible = []
    for index, (form, _) in enumerate(zip(forms, neighbours, strict=True)):
        if not form.foundation or any(
            not item.ground_branches for item in form.passages
        ):
            continue
        tall = not form.passages and has_street_storey(form)
        if form.passages and form.soffit - form.bottom < DOOR_HEIGHT_M + 0.15:
            continue
        if getattr(form, "station", None) is not None:
            if not tall or form.polygon.area < 90:
                continue
        elif form.top - form.bottom < 3.15:
            continue
        eligible.append((index, form, tall))
    if not eligible:
        return {}
    transport = [
        (shape, tags) for layer, shape, tags in features if layer == "transportation"
    ]
    restrictions = shapely.union_all(
        [
            route_area(shape, width)
            for shape, tags in transport
            if tags.get("class") == "path"
            and (
                tags.get("subclass") in {"steps", "bridleway"}
                or tags.get("foot") in NON_PUBLIC
                or tags.get("access") in NON_PUBLIC
            )
            and (width := at_grade_width(tags))
        ]
    )
    walkways = tuple(pavement[name] for name in WALK_MATERIALS if name in pavement)
    destinations = _pavement_area(walkways, cache=cache)
    paths = _access_network(destinations.difference(restrictions))
    rails = (ground[name] for name in ("rail ballast", "tram slab") if name in ground)
    track_beds = [panel for xy in _projected_faces(rails) for panel in _surface_areas(xy)]
    tracks = shapely.STRtree(track_beds)
    protected = shapely.union_all([water, restrictions, *track_beds], grid_size=1e-6)
    roads = tuple(
        pavement[name]
        for name in CARRIAGEWAY_MATERIALS
        if name in pavement and len(pavement[name][1])
    )
    carriageways = _pavement_area(roads, cache=cache, grid_size=1e-6)
    reserved = protected.union(carriageways, grid_size=1e-6)
    shapely.prepare(reserved)
    streets = _street_contacts(transport, carriageways, protected)
    footprints = shapely.STRtree([form.polygon for form in forms])

    def candidates(index, form, tall, network, offset=0.0):
        if not _route_hits(network, form.polygon, shapely.dwithin).size:
            return ()
        nearby = footprints.query(form.polygon, "dwithin", 20.0)
        barriers = shapely.STRtree(footprints.geometries[nearby[nearby != index]])
        return _entry_candidates(
            form,
            network,
            barriers,
            reserved,
            neighbours[index],
            tall,
            street=network is streets,
            offset=offset,
            ground=wall_ground,
        )

    matches = []
    deferred = []
    for index, form, tall in eligible:
        rows = candidates(index, form, tall, paths)
        if rows:
            deferred.append((index, form, tall))
        else:
            rows = candidates(index, form, tall, streets)
        matches.extend((index, tall, row) for row in rows)
    if not matches:
        return {}
    public_frontages = _public_frontages(footprints, features)
    walks = [mesh for mesh in walkways if len(mesh[1])]
    soil = [ground[name] for name in SOIL_MATERIALS if name in ground and len(ground[name][1])]
    if not (walks or roads or soil):
        return {}
    paving_support = None
    landings = [candidate.approach for _, _, candidate in matches if candidate.pave_landing]
    if landings:
        bounds = shapely.bounds(landings)
        panels = footing_triangles(bounds[:, :2], bounds[:, 2:], [*soil, *walks])
        paving_support = WallGround.from_triangles(np.concatenate(list(panels)))
    grouped = {}
    result = {}
    stoops = {}
    decided = set()
    occupied_entrance_ground = None

    def ranked(rows):
        return sorted(
            rows,
            key=lambda row: (
                not row[2].direct,
                row[2].pave_landing,
                # Prefer room for a pedestrian beside the track over a shorter tie.
                bool(tracks)
                and bool(
                    tracks.query(row[2].approach, "dwithin", WALK_WIDTH_M / 2).size
                ),
                row[2].score,
                row[0],
                row[2].side,
                row[2].station,
            ),
        )

    preferred = ranked(matches)
    conflicts = {}

    def supported(rows):
        if not rows:
            return
        support = _entry_support(rows, [*walks, *roads, *soil])
        walk_support = support[:len(walks)]
        for (direct, pave), group in groupby(rows, key=lambda row: (row[2].direct, row[2].pave_landing)):
            if not direct:
                for i, tall, candidate in group:
                    yield i, tall, candidate, support, None
                continue
            samples = support if pave else walk_support
            # Bound speculative work as earlier doors settle each building.
            group = list(group)
            for start in range(0, len(group), 32):
                batch = [row for row in group[start:start + 32] if row[0] not in decided]
                if not batch:
                    continue
                bottoms = np.array([forms[i].bottom for i, _, _ in batch])
                sills = _direct_sills([row[2] for row in batch], samples, bottoms)
                for (i, tall, candidate), sill in zip(batch, sills, strict=True):
                    if sill is not None:
                        yield i, tall, candidate, samples, sill

    def options():
        yield from supported(preferred)
        # A nearby walk may offer a plan view contact but no usable sill or
        # stair. Keep street access available after checking the actual heights.
        alternatives = ranked(
            (index, tall, row)
            for index, form, tall in deferred
            if index not in decided
            for row in candidates(index, form, tall, streets)
            if not row.approach.intersects(destinations)
        )
        yield from supported(alternatives)

        # Conflicts change after each accepted entry. Share one full index
        # across these incremental retries instead of rescanning per offset.
        retry_support = None
        for i, tall, candidate in shifted_options(conflicts):
            if retry_support is None:
                retry_support = [indexed_surface_elevations(mesh) for mesh in (*walks, *roads, *soil)]
            yield i, tall, candidate, retry_support, None

    def shifted_options(indices):
        # Retry only the offsets collected during overlap checks.
        for i in sorted(indices):
            if i in decided:
                continue
            form = forms[i]
            tall = not form.passages and has_street_storey(form)
            for network in (paths, streets):
                yield from ranked(
                    (i, tall, row)
                    for offset in sorted(conflicts[i])
                    for row in candidates(i, form, tall, network, offset)
                    if row.turn is not None
                    and (network is paths or not row.approach.intersects(destinations))
                )
                if i in decided:
                    break

    rejected = []
    unresolved = []
    pending_shared = set()
    footways = {name: pavement[name] for name in WALK_MATERIALS if name in pavement}
    routes = None

    def route_ground():
        # All entrance repairs sample the same unmodified pavement.
        nonlocal routes
        if routes is None:
            routes = WallGround(pavement)
        return routes

    def attempts():
        for i, tall, candidate, samples, sill in options():
            yield i, tall, candidate, None, samples, sill
        # Preserve every accepted route before cutting into the soil.
        if not unresolved or not pavement:
            return
        occupied = shapely.STRtree([front.approach for front in result.values()])
        repaired = []

        def repair_options():
            # Rough soil can hide an overlap until the flight depth is established.
            tried = set(conflicts)
            yield from rejected
            yield from shifted_options(conflicts.keys() - tried)

        for i, tall, candidate in repair_options():
            if i in decided or candidate.direct:
                continue
            fit = _fit_stair_approach(candidate, forms[i].bottom, wall_ground, route_ground())
            if fit is not None:
                yield i, tall, candidate, fit, None, None
                if i in result:
                    repaired.append(candidate.approach)

        # A rough or uphill first metre can still admit a graded walk from
        # the sill to the public edge. Preserve every already accepted stair.
        for i, tall, candidate in unresolved:
            if i in decided:
                continue
            landing, area = _walk_reservation(candidate)
            if (
                occupied.query(area, "intersects").size
                or any(area.intersects(other) for other in repaired)
                or protected.intersects(area)
            ):
                continue
            bottom = forms[i].bottom
            if not _door_clear(candidate, bottom, wall_ground):
                continue
            walk = _level_entry_walk(
                candidate, bottom, wall_ground, route_ground(), landing, area
            )
            if walk is not None:
                yield i, tall, replace(candidate, approach=area), (bottom, 0, walk), None, None
                if i in result:
                    repaired.append(area)

    occupied_cells = {}
    raised_areas = {}
    for i, tall, candidate, repair, support, sill in attempts():
        if i in decided:
            continue
        side, station = candidate.side, candidate.station
        bottom = forms[i].bottom
        floor, ramp = (), ()
        walk = risers = None
        if repair is not None:
            ground_z, risers, walk = repair
            sill = bottom if risers == 0 else None
        elif candidate.direct:
            if candidate.pave_landing:
                sill = _paving_sill(candidate, support, sill, paving_support)
            if sill is None:
                continue
            ground_z = sill
        else:
            sill = None
            if wall_ground is not None:
                unresolved.append((i, tall, candidate))
            ground_z = _entry_ground(candidate, support)
            if ground_z is None:
                if wall_ground is not None:
                    rejected.append((i, tall, candidate))
                continue
            if (
                wall_ground is not None
                and (fitted := _approach_ramp(candidate, bottom, wall_ground))
                is not None
            ):
                sill, ramp = fitted
        if sill is not None:
            cut_area = None
            if ramp:
                if occupied_entrance_ground is None:
                    occupied_entrance_ground = reserved.union(destinations)
                cut_area = forms[i].polygon.difference(occupied_entrance_ground)
            floor = _entrance_floor(
                candidate, bottom, sill, wall_ground, cut_area=cut_area
            )
            if floor is None:
                if candidate.direct or repair is not None:
                    continue
                sill, floor, ramp = None, (), ()
        min_rise = 0.015 if tall else 0.12
        if sill is None and (
            bottom - ground_z <= min_rise
            or _flight_depth(risers or int(np.ceil((bottom - ground_z) / RISER_M)))
            != candidate.depth
        ):
            continue
        if (
            sill is None
            and wall_ground is not None
            and repair is None
            and not _stoop_supported(candidate, bottom, ground_z, wall_ground)
        ):
            continue
        if wall_ground is not None:
            corners = np.asarray(
                shapely.orient_polygons(forms[i].polygon).exterior.coords
            )
            a, b = corners[side : side + 2]
            if sill is None:
                below = wall_ground.buried(a, b, bottom, bottom + DOOR_HEIGHT_M)
                if below is not None and below.intersects(
                    shapely.box(*door_opening(station, bottom))
                ):
                    continue
            elif not any(section.excavated for section in floor) and not _door_clear(
                candidate, sill, wall_ground
            ):
                continue
        # Shared paving is fine. A neighbour's flight or ramp is not a landing.
        raised = None
        if sill is None:
            raised = _entry_strip(
                candidate.point,
                candidate.axis,
                candidate.normal,
                0,
                candidate.depth,
                APPROACH_WIDTH_M,
            )
        elif ramp:
            raised = shapely.union_all([section.footprint for section in ramp])
        area = candidate.approach
        cells = tuple(_entrance_cells(area))
        nearby = {j for cell in cells for j in occupied_cells.get(cell, ())}
        if any(
            shapely.relate_pattern(area, raised_areas[j], "T********")
            or shapely.relate_pattern(raised, result[j].approach, "T********")
            for j in nearby
        ):
            offsets = conflicts.setdefault(i, {-WALK_WIDTH_M / 2, WALK_WIDTH_M / 2})
            if len(nearby) >= 2:
                offsets.update(
                    _courtyard_offsets(
                        candidate, (result[j].stairs for j in nearby if j in stoops)
                    )
                )
            continue
        if repair is not None and sill is None:
            # A repaired landing may share pavement only with another flight.
            joined = [j for j in nearby if area.intersects(result[j].approach)]
            if any(j not in stoops for j in joined):
                continue
            if joined:
                pending_shared.add(i)
        decided.add(i)
        group = forms[i].group
        if group is not None:
            siblings = grouped.setdefault(group, [])
            if any(
                np.linalg.norm(candidate.point - old_point) < SHARED_ENTRY_SPACING_M
                and candidate.normal @ old_normal > 0.5
                for old_point, old_normal in siblings
            ):
                continue
            siblings.append((candidate.point, candidate.normal))
        for cell in cells:
            occupied_cells.setdefault(cell, []).append(i)
        raised_areas[i] = raised
        result[i] = Frontage(
            side,
            station,
            ground_z,
            candidate.approach,
            low=not tall,
            stairs=raised if sill is None else None,
            walk=walk,
            risers=risers,
            sill=sill,
            floor=floor,
            ramp=ramp,
            pave_landing=candidate.pave_landing,
            public_use=_entry_use(public_frontages.get(i), candidate.point),
        )
        if sill is None:
            stoops[i] = candidate
    _upgrade_stoops(
        result,
        _walk_options(stoops, result, forms, public_frontages, preferred),
        forms,
        wall_ground,
        footways,
        reserved,
    )
    _level_stair_contacts(result, stoops, forms, wall_ground, route_ground)

    def clear_taper(index, flare):
        if reserved.intersects(flare) or destinations.intersects(flare):
            return False
        if footprints.query(flare, "intersects").size:
            return False
        cells = tuple(_entrance_cells(flare))
        nearby = {j for cell in cells for j in occupied_cells.get(cell, ())}
        return not any(
            flare.intersects(result[j].approach) for j in nearby if j != index
        )

    _shared_stair_walks(
        result, stoops, wall_ground, route_ground, pending_shared, forms, clear_taper
    )
    for i in pending_shared:
        result.pop(i, None)
    return result


def pave_entrances(meshes, fronts, *, connections=()):
    approaches = [
        *connections,
        *(front.approach for front in fronts.values() if front.needs_paving),
    ]
    excavation = shapely.union_all(
        [
            *(
                section.footprint
                for front in fronts.values()
                for section in front.floor
                if section.excavated
            ),
            *(
                front.walk.footprint
                for front in fronts.values()
                if front.walk is not None
            ),
        ]
    )
    paving = shapely.union_all(approaches)
    if paving.is_empty and excavation.is_empty:
        return excavation, paving
    for material in SOIL_MATERIALS:
        if material not in meshes:
            continue
        vertices, triangles = map(np.asarray, meshes.pop(material))
        if not len(triangles):
            continue
        vertices, triangles = cut_terrain(vertices, triangles, excavation)
        for name, points, faces in partition_triangles(
            vertices,
            triangles,
            np.zeros(len(triangles), dtype=int),
            {0: material, 1: "paving"},
            {1: paving},
        ):
            if len(faces):
                used, inverse = np.unique(faces, return_inverse=True)
                meshes.add(name, points[used], inverse.reshape(-1, 3))
    emitted = set()
    for front in fronts.values():
        if front.walk is not None and id(front.walk) not in emitted:
            emitted.add(id(front.walk))
            mesh = front.walk.mesh
            meshes.add("paving", mesh.vertices, mesh.triangles)
            vertical_faces(meshes, "retaining wall", *front.walk.retaining)
        for section in front.ramp:
            if not section.footprint.is_empty:
                slab(
                    meshes,
                    "foundation",
                    section.footprint,
                    section.elevation,
                    ENTRY_SLAB_DEPTH_M,
                    pedestrian=section.footprint,
                )
    return excavation, paving
