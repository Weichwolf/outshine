"""Partition terrain along vector shorelines, roads and paths."""

from contextlib import suppress
from dataclasses import dataclass
from itertools import islice, pairwise
from math import isfinite

import numpy as np
import shapely
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

from outshine.architecture.transport.footway_joins import (
    footway_joins,
    footway_turns,
    public_footway,
)
from outshine.architecture.transport.roadside_walks import fit_roadside_walks
from outshine.architecture.transport.route_class import (
    NON_PUBLIC,
    closed_service_road,
    route_class,
    route_directions,
    route_storey,
)
from outshine.geometry import triangle_projection
from outshine.geometry.cut_cells import crossing_cells
from outshine.geometry.cut_nodes import CutRings, first_edges
from outshine.geometry.cut_samples import CutSamples
from outshine.geometry.face_windows import face_window_filter, scan_window_faces
from outshine.geometry.mesh_buffers import face_polygons, grouped_rows
from outshine.geometry.point_grid import PointGrid
from outshine.geometry.polygons import simple_parts
from outshine.geometry.segment_crossings import (
    crossing_mask,
    first_containing_parts,
    grid_crossings,
    line_margin_distance,
    line_segments,
    surface_part_kernel,
    triangle_parents,
)
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M, incident_triangles
from outshine.materials.channel_bank import CHANNEL_BANK
from outshine.sources.vector_geometry import metric_tile_features

PASSAGE_WIDTH_M = 0.80
MAX_SEAM_PROBE_M = 1e-9
MIN_SUPPORT_AREA_M2 = 1e-10
BUS_LANE_WIDTH_M = 3.4
ROAD_WIDTH = {
    "motorway": 7.5,
    "trunk": 7.0,
    "primary": 7.0,
    "secondary": 6.5,
    "tertiary": 6.0,
    "minor": 5.5,
    "service": 3.4,
    "busway": BUS_LANE_WIDTH_M,
    "raceway": 5.5,
    "track": 2.5,
    "path": 1.8,
}
MARKED_GROUND_LANE_WIDTH_M = {"motorway": 3.75, "trunk": 3.0}
MOTORCYCLE_LANE_WIDTH_M = 1.25
CARRIAGEWAY_MATERIALS = ("road", "unpaved road")
PAVED_WALK_MATERIALS = ("sidewalk", "paving")
WALK_MATERIALS = ("sidewalk", "unpaved path", "paving")
ROUTE_MATERIALS = ("road", "sidewalk", "paving", "unpaved path", "unpaved road")
SOIL_MATERIALS = ("ground", "forest floor", "grass", "meadow", CHANNEL_BANK)
TRAIL_SHOULDER_M = 0.42
TRAIL_LITTER_REACH_M = 0.68
MINERAL_TRAIL_SHOULDER_M = 0.54
MEADOW_MARGIN_M = 2.4
DIRT_ROAD_SHOULDER_M = 0.82
DIRT_ROAD_CENTRE_M = (1.60, 2.45)
ROAD_TAPER_RATIO = 4.0
ROAD_AXIS_SNAP_M = 2e-6
MINIMUM_CARRIED_AXIS_OVERLAP_M = 0.001
UNPAVED_SURFACES = {
    "unpaved",
    "compacted",
    "fine_gravel",
    "gravel",
    "ground",
    "dirt",
    "earth",
    "sand",
    "pebblestone",
}
_TRACK_SURFACE_PRIORS = {"grade1": None, "grade2": "compacted"}


def route_strips(axes, widths):
    """Flat-ended carriageways for a single axis or an aligned batch."""
    return shapely.buffer(axes, widths / 2, cap_style="flat", join_style="round", quad_segs=2)


def route_area(geom, width):
    if geom.is_empty:
        return geom
    if geom.geom_type.endswith("LineString"):
        return route_strips(geom, width)
    return shapely.make_valid(geom)


def mapped_lane_count(props):
    value = str(props.get("lanes", ""))
    return int(value) if value.isdecimal() else 0


def _mapped_width(props):
    value = props.get("width")
    if value is None:
        return None
    try:
        width = float(str(value).strip().removesuffix(" m"))
    except ValueError:
        return None
    return width if isfinite(width) and width > 0 else None


def path_width(props):
    return _mapped_width(props) or ROAD_WIDTH["path"]


def default_road_width(props):
    kind = route_class(props)
    width = ROAD_WIDTH.get(kind)
    return width * len(route_directions(props)) if kind == "busway" else width


def mapped_carriageway_width(props):
    kind = route_class(props)
    if kind == "path" or kind not in ROAD_WIDTH:
        return None
    if (width := _mapped_width(props)) is not None:
        return width
    count = mapped_lane_count(props)
    if count and kind == "busway":
        return BUS_LANE_WIDTH_M * count
    if not count or kind not in {"primary", "secondary", "tertiary", "minor"}:
        return None
    if (
        kind == "minor"
        and props.get("motorcar") == "no"
        and props.get("motorcycle") == "yes"
        and not any(
            props.get(mode) in {"yes", "designated"} for mode in ("bus", "hgv", "psv")
        )
    ):
        return count * MOTORCYCLE_LANE_WIDTH_M
    return count * ROAD_WIDTH[kind] / 2


def marked_ground_carriageway_width(props):
    lane_width = MARKED_GROUND_LANE_WIDTH_M.get(route_class(props))
    if (
        lane_width is None
        or props.get("layer", 0) != 0
        or props.get("brunnel") not in (None, "", "ford")
        or props.get("oneway") not in (1, -1, "yes", "1", "-1")
    ):
        return None
    count = mapped_lane_count(props)
    return lane_width * count if count else None


def at_grade_width(props):
    structure = props.get("brunnel")
    if (
        not any(route_storey(props))
        and (not structure or structure == "ford")
        and props.get("layer", 0) == 0
    ):
        kind = route_class(props)
        if kind == "path":
            return path_width(props)
        return (
            mapped_carriageway_width(props)
            or marked_ground_carriageway_width(props)
            or default_road_width(props)
        )
    return None


def carriageway_surface(props):
    """Resolve a render surface with explicit mapping taking precedence."""
    surface = props.get("surface")
    if surface is None and props.get("class") == "track":
        return _TRACK_SURFACE_PRIORS.get(props.get("tracktype"), "unpaved")
    return surface


def path_material(props):
    surface = props.get("surface")
    kind = props.get("subclass")
    if (
        surface in {"paving_stones", "sett", "cobblestone"}
        or (surface == "paved" and kind in {"pedestrian", "steps"})
        or (surface is None and kind == "pedestrian")
    ):
        return "paving"
    if surface in UNPAVED_SURFACES or (surface is None and kind == "path"):
        return "unpaved path"
    return "sidewalk"


def carriageway_material(props):
    return "unpaved road" if carriageway_surface(props) in UNPAVED_SURFACES else "road"


def clip_route_areas(areas, domain, *, grid_size=None, regional=False):
    # Local windows share a larger route plan for junctions and setbacks.
    # Once those are fixed, only overlapping envelopes can affect the clip.
    # Snapping on a precision grid can move disjoint edges into the window.
    if not regional and len(areas) >= 64 and grid_size is None and not shapely.get_precision(domain):
        shapes = np.asarray(areas, dtype=object)
        if not shapely.get_precision(shapes).any():
            west, south, east, north = domain.bounds
            left, bottom, right, top = shapely.bounds(shapes).T
            areas = shapes[(right >= west) & (left <= east) & (top >= south) & (bottom <= north)]
    # Regional tiles contain many disconnected street networks. Keep
    # precision-controlled overlays on their original union path.
    if regional and len(areas) >= 64 and grid_size is None and shapely.geos_version >= (3, 12, 0):
        shapes = np.asarray(areas, dtype=object)
        if not shapely.get_precision(shapes).any():
            with suppress(shapely.errors.GEOSException):
                surface = shapely.disjoint_subset_union_all(shapes)
                # A collapsed path end can leave a line among hundreds of
                # disjoint polygons. Keep the overlay on the polygon path
                # instead of noding a mixed collection for the whole tile.
                if surface.geom_type == "GeometryCollection":
                    parts = shapely.get_parts(surface)
                    areas_only = parts[shapely.get_dimensions(parts) == 2]
                    if np.all(shapely.get_type_id(areas_only) == shapely.GeometryType.POLYGON):
                        surface = shapely.multipolygons(areas_only)
                return clip_route_surface(surface, domain, regional=True)
    surface = shapely.union_all(areas, grid_size=grid_size)
    return clip_route_surface(surface, domain, grid_size=grid_size, regional=regional)


def clip_route_surface(surface, domain, *, grid_size=None, regional=False):
    """Clip an already dissolved material, discarding point and line contacts."""
    if (
        regional and grid_size is None and surface.geom_type == "MultiPolygon"
        and len(surface.geoms) >= 64 and domain.geom_type == "Polygon"
        and not shapely.get_precision(surface) and not shapely.get_precision(domain)
    ):
        # A dissolved network has disjoint interiors. Preserve whole islands
        # and clip only components reaching the boundary of the window.
        parts = shapely.get_parts(surface)
        inside = shapely.contains_properly(domain, parts)
        if inside.any() and not shapely.get_precision(parts).any():
            if inside.all():
                return surface
            with suppress(shapely.errors.GEOSException):
                parts[~inside] = shapely.intersection(parts[~inside], domain)
                pieces = simple_parts(parts)
                areal = shapely.get_type_id(pieces) == shapely.GeometryType.POLYGON
                polygons = pieces[areal & ~shapely.is_empty(pieces)]
                return polygons[0] if len(polygons) == 1 else shapely.multipolygons(polygons)
    clipped = surface.intersection(domain, grid_size=grid_size)
    if clipped.geom_type in ("Polygon", "MultiPolygon"):
        return clipped
    parts = shapely.get_parts(clipped)
    areal = parts[shapely.get_dimensions(parts) == 2]
    return (
        shapely.union_all(areal, grid_size=grid_size)
        if len(areal)
        else shapely.Polygon()
    )


def forest_trail_edges(path, woodland, reserved):
    return shared_edges(
        path,
        woodland.difference(path),
        reserved.buffer(2 * TRAIL_LITTER_REACH_M, quad_segs=2),
    )


def shared_edges(area, neighbour, reserved):
    # The overlay may place an intersection a few ulps off the input edge.
    contact = neighbour.buffer(1e-4, quad_segs=2)
    edge = area.boundary.intersection(contact)
    if edge.is_empty:
        return edge
    parts = shapely.get_parts(edge.difference(reserved))
    return shapely.union_all(parts[(shapely.get_dimensions(parts) == 1)])


def walk_terrain_edges(walks, extent, excluded):
    if walks.is_empty:
        return walks
    reserved = shapely.union_all([extent.boundary, *excluded])
    return walks.boundary.difference(
        reserved.buffer(ROAD_WIDTH["path"] / 4, quad_segs=4)
    )


def trim_walk_terrain_edges(edges, fitted):
    """Remove former soil margins inside joined pavement, retaining its outer rim."""
    if edges is None:
        return None
    interior = shapely.union_all(fitted, grid_size=1e-6).buffer(-CONTACT_TOLERANCE_M)
    trimmed = edges.difference(interior)
    return None if trimmed.is_empty else trimmed


def stair_soil_edges(walls, walks, soils):
    """Recover actual soil contacts along landings and their adjoining shoulders."""
    if not walls:
        return None
    rims = np.concatenate([rim for rim, _ in walls])
    heights = np.repeat([z for _, z in walls], [len(rim) for rim, _ in walls])
    lines = shapely.linestrings(rims[:, :, :2])
    index = shapely.STRtree(lines)
    raised = (abs(rims[:, :, 2] - heights[:, None]) > CONTACT_TOLERANCE_M).any(axis=1)
    walls_above_soil = shapely.STRtree(lines[raised])
    candidates = []
    for points, faces in walks:
        sides = points[faces][:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2, 3)
        centres = shapely.points(sides[:, :, :2].mean(axis=1))
        near, _ = index.query_nearest(
            centres, max_distance=ROAD_WIDTH["path"] / 2, all_matches=False
        )
        # A lower walk can share the soil edge underneath a projecting landing.
        hidden, _ = walls_above_soil.query(
            centres[near], "dwithin", distance=CONTACT_TOLERANCE_M
        )
        candidates.append(sides[np.delete(near, hidden)])
    edges = np.concatenate(candidates)
    matched = np.zeros(len(edges), dtype=bool)
    for indices, _ in incident_triangles(edges, soils):
        matched[indices] = True
    if matched.any():
        return shapely.union_all(
            shapely.linestrings(edges[matched, :, :2]), grid_size=1e-6
        )
    return None


def boundary_contact(footprint, boundary):
    edges = shapely.linestrings(list(pairwise(footprint.exterior.coords)))
    matches = shapely.dwithin(shapely.centroid(edges), boundary, 2e-6)
    return shapely.union_all(edges[matches & (shapely.length(edges) > 2e-6)])


def margin_weights(edge, vertices, width):
    xy = np.asarray(vertices)[:, :2]
    distance = line_margin_distance(edge, xy, width)
    return np.clip(1 - distance / width, 0, 1).astype("f4")


def dirt_road_weights(edge, vertices):
    distance = shapely.distance(shapely.points(np.asarray(vertices)[:, :2]), edge)
    shoulder = np.clip(1 - distance / DIRT_ROAD_SHOULDER_M, 0, 1)
    low, high = DIRT_ROAD_CENTRE_M
    centre = 0.64 * np.clip((distance - low) / (high - low), 0, 1)
    return np.maximum(shoulder, centre).astype("f4")


def carriageway_footprint(roads):
    return roads["road"].union(roads.get("unpaved road", shapely.Polygon()))


def _route_nodes(routes):
    nodes = {}
    if not routes:
        return nodes
    lines = np.asarray([axis for _, axis, _, _ in routes])
    xy = shapely.get_coordinates(lines)
    sizes = shapely.get_num_coordinates(lines)
    ends = sizes.cumsum()
    starts = ends - sizes
    tips = xy[np.column_stack((starts, starts + 1, ends - 1, ends - 2))].tolist()
    for i, (a, b, c, d) in enumerate(tips):
        nodes.setdefault(tuple(a), []).append((i, tuple(b)))
        nodes.setdefault(tuple(c), []).append((i, tuple(d)))
    return nodes


def _road_transitions(routes):
    """Taper a width change along the narrower arm without moving the shared node."""
    for point, arms in _route_nodes(routes).items():
        if len(arms) != 2:
            continue
        (i, a), (j, b) = sorted(arms, key=lambda arm: routes[arm[0]][2])
        material, _, narrow, _ = routes[i]
        wide = routes[j][2]
        if narrow == wide:
            continue
        centre = np.asarray(point)
        outgoing, incoming = np.asarray([a, b]) - centre
        if outgoing @ incoming >= 0:
            continue
        length = np.linalg.norm(outgoing)
        outgoing /= length
        incoming /= np.linalg.norm(incoming)
        shoulder = min((wide - narrow) / 2, length / ROAD_TAPER_RATIO)
        reach = shoulder * ROAD_TAPER_RATIO
        end = centre + reach * outgoing
        start_side = incoming[::-1] * [-1, 1] * (narrow / 2 + shoulder)
        end_side = outgoing[::-1] * [-1, 1] * (narrow / 2)
        section = shapely.MultiPoint(
            [centre + start_side, centre - start_side, end + end_side, end - end_side]
        )
        yield material, section.convex_hull


def _paved_walk_joins(paths, nodes, footprints, eligible, domain):
    """Round shared bends within the narrowest arm, leaving road crossings to their solver."""
    centres, radii, finishes = [], [], []
    for point, neighbours in nodes.items():
        if len(neighbours) < 2:
            continue
        arms = [
            (other, paths[i][0], paths[i][2])
            for i, other in neighbours
            if paths[i][0] in PAVED_WALK_MATERIALS and paths[i][3] is None
        ]
        if len(arms) < 2:
            continue
        x, y = point
        (u, v), _, _ = arms[0]
        if all((u - x) * (b - y) == (v - y) * (a - x) for (a, b), _, _ in arms[1:]):
            continue
        centres.append(point)
        radii.append(min(width for _, _, width in arms) / 2)
        finishes.append(
            "sidewalk" if any(m == "sidewalk" for _, m, _ in arms) else "paving"
        )
    joins = (
        list(shapely.buffer(shapely.points(centres), radii, quad_segs=4))
        if centres
        else []
    )
    for turn in footway_turns(paths, nodes, eligible, domain.bounds):
        finishes.append("sidewalk")
        joins.append(turn)
    for join in footway_joins(paths, nodes, eligible):
        finishes.append("sidewalk")
        joins.append(join)
    if not joins:
        return
    roads = [area for name in CARRIAGEWAY_MATERIALS for area in footprints[name]]
    if roads:
        index = shapely.STRtree(roads)
        for i, road in index.query(joins, predicate="intersects").T:
            joins[i] = joins[i].difference(roads[road])
    for finish, join in zip(finishes, joins, strict=True):
        if not join.is_empty:
            yield finish, join


def _transverse_arm(axis, tip, outer, length):
    # Advance more across the road than along it.
    advance = shapely.distance(outer, axis) - shapely.distance(tip, axis)
    return (advance > 0) & (2 * advance**2 > length**2)


def _shared_approach(tip, arms, paths):
    """Check the common reach without mistaking a short through link for a copy."""
    segments = [shapely.LineString([tip, other]) for _, other in arms]
    reach = min(shapely.length(segments))
    ends = shapely.line_interpolate_point(segments, reach)
    width = min(paths[path][2] for path, _ in arms)
    return shapely.minimum_bounding_radius(shapely.multipoints(ends)) <= width / 4


def _terminal_cuts(paths, nodes, carriageways, restricted, cutouts):
    """Clip transverse approaches even when overlapping tiles repeat an endpoint."""
    roads = carriageways + restricted
    if not nodes or not roads:
        return
    axes = np.asarray([axis for axis, _ in roads])
    points = list(nodes)
    tips = shapely.points(points)
    branches = list(nodes.values())
    index = shapely.STRtree([area for _, area in roads])
    hits, lanes = index.query(tips, predicate="within")
    if not len(hits):
        return
    street_ends = {
        tuple(end)
        for side in (0, -1)
        for end in shapely.get_coordinates(shapely.get_point(axes[:len(carriageways)], side)).tolist()
    }
    # Classify each shared endpoint once, even at overlapping streets.
    terminal = np.zeros(len(points), dtype=bool)
    for i in np.unique(hits):
        arms = branches[i]
        terminal[i] = len(arms) == 1 or _shared_approach(tips[i], arms, paths)

    def candidates():
        for i, road in zip(hits, lanes, strict=True):
            junction = road < len(carriageways) and points[i] in street_ends
            if terminal[i] or junction:
                for path, other in branches[i]:
                    yield i, road, path, other, junction

    pending = candidates()
    while batch := tuple(islice(pending, 512)):
        node, road, path, neighbour, junction = zip(*batch, strict=True)
        node, road = np.asarray(node), np.asarray(road)
        tip, axis = tips[node], axes[road]
        width = np.asarray([paths[i][2] for i in path])
        # A side street can end just short of the through axis at a shared node.
        at_axis = junction & shapely.dwithin(tip, axis, width / 2)
        previous = shapely.points(neighbour)
        transverse = _transverse_arm(axis, tip, previous, shapely.distance(tip, previous))
        use = at_axis | (transverse & terminal[node])
        use &= ~shapely.covers(index.geometries[road], previous)
        if not use.any():
            continue
        coords = np.stack((np.asarray(neighbour)[use], shapely.get_coordinates(tip[use])), axis=1)
        ends = shapely.linestrings(coords)
        strips = shapely.buffer(ends, width[use] / 2, cap_style="square", quad_segs=16)
        cuts = shapely.intersection(strips, index.geometries[road[use]])
        for arm, cut in zip(np.asarray(path)[use], cuts, strict=True):
            cutouts.setdefault(arm, []).append(cut)


def _walk_crossing(paths, nodes, path, axis, area, *, clipped=None, cache=None):
    """Follow the crossing across material splits until it exits the carriageway."""
    # Several starting arms can reach the same junction. Only the geometry
    # belongs to the carriageway. Acceptance and visit order belong to each trace.
    pieces, cuts = ({}, {}) if cache is None else cache
    pending = [(path, None)]
    visited = set()
    remaining = {}
    while pending:
        index, exit_node = pending.pop()
        contact = axis
        if exit_node is not None:
            end, contact, arms = exit_node
            # Visit each incoming arm at this tip once. Consume the stack
            # lazily so a nested return keeps the original depth-first order.
            if end not in remaining:
                # A closed arm contributes two adjacent entries to the node.
                remaining[end] = list(dict.fromkeys(i for i, _ in arms))
            choices = remaining[end]
            if not choices or (len(choices) == 1 and choices[-1] == index):
                continue
            # Leave the incoming arm available for a return from another arm.
            pending.append((index, exit_node))
            index = choices.pop(-2 if choices[-1] == index else -1)
        _, line, width, _ = paths[index]
        if index not in pieces:
            segment = clipped if index == path and clipped is not None else line.intersection(area)
            pieces[index] = shapely.get_parts(segment)
        for part in pieces[index]:
            key = index, part
            if key in visited or part.geom_type != "LineString" or not part.intersects(contact):
                continue
            coords = part.coords
            ends = coords[0], coords[-1]
            if contact is not axis:
                outer = ends[1] if ends[0] == contact.coords[0] else ends[0]
                if not _transverse_arm(axis, contact, shapely.Point(outer), part.length):
                    continue
            visited.add(key)
            if key not in cuts:
                cut = part.buffer(width / 2, cap_style="square", quad_segs=2).intersection(area)
                exits = []
                for end in ends:
                    arms = nodes.get(end, ())
                    if len(arms) >= 2:
                        tip = shapely.Point(end)
                        if area.contains(tip):
                            exits.append((end, tip, arms))
                cuts[key] = cut, exits
            cut, exits = cuts[key]
            yield index, cut
            for exit_node in exits:
                pending.append((index, exit_node))


def _crossing_cuts(paths, nodes, lines, widths, axes, areas):
    index = shapely.STRtree(axes)
    walks, roads = index.query(lines, predicate="intersects")
    areas = np.asarray(areas)
    for start in range(0, len(walks), 512):
        path = walks[start:start + 512]
        road = roads[start:start + 512]
        segments = shapely.intersection(lines[path], areas[road])
        # A clipped walk can enter the same street more than once. Keep
        # each intersecting piece, in overlay order, until a shared tip
        # inside the street requires tracing the adjoining arms.
        parts, owner = shapely.get_parts(segments, return_index=True)
        active = shapely.get_type_id(parts) == shapely.GeometryType.LINESTRING
        active &= shapely.intersects(parts, index.geometries[road[owner]])
        parts, owner = parts[active], owner[active]
        trace = np.zeros(len(path), dtype=bool)
        for end in (0, -1):
            tips = shapely.get_point(parts, end)
            shared = np.flatnonzero([
                len(nodes.get(tuple(xy), ())) >= 2 for xy in shapely.get_coordinates(tips).tolist()
            ])
            rows = owner[shared]
            trace[rows[shapely.contains(areas[road[rows]], tips[shared])]] = True
        direct = ~trace[owner]
        rows = owner[direct]
        strips = shapely.buffer(parts[direct], widths[path[rows]] / 2, cap_style="square", quad_segs=2)
        cuts = shapely.intersection(strips, areas[road[rows]])
        offsets = np.r_[0, np.bincount(rows, minlength=len(path)).cumsum()]
        # Release shared geometry at the end of this batch of crossing pairs.
        by_lane = {}
        for i, (walk, lane) in enumerate(zip(path, road, strict=True)):
            if trace[i]:
                cache = by_lane.setdefault(lane, ({}, {}))
                yield from _walk_crossing(
                    paths, nodes, walk, axes[lane], areas[lane], clipped=segments[i], cache=cache,
                )
            else:
                for j in range(offsets[i], offsets[i + 1]):
                    yield walk, cuts[j]


def _walk_cut_unions(groups):
    """Dissolve each arm independently without padding rare high-degree junctions."""
    if len(groups) < 32:
        return [shapely.union_all(parts, grid_size=1e-6) for parts in groups]
    cuts = np.empty(len(groups), dtype=object)
    sizes = np.fromiter(map(len, groups), dtype=np.intp, count=len(groups))
    for _, rows in grouped_rows(sizes):
        cuts[rows] = shapely.union_all([groups[i] for i in rows], axis=1, grid_size=1e-6)
    return cuts


def _path_footprints(paths, nodes, carriageways, restricted):
    if not paths:
        return
    lines = np.asarray([line for _, line, _, _ in paths])
    widths = np.asarray([width for _, _, width, _ in paths], dtype=float)
    cutouts = {}
    if carriageways:
        axes, areas = zip(*carriageways, strict=True)
        for arm, cut in _crossing_cuts(paths, nodes, lines, widths, axes, areas):
            cutouts.setdefault(arm, []).append(cut)
    _terminal_cuts(paths, nodes, carriageways, restricted, cutouts)
    strips = route_strips(lines, widths)
    for index, (_, _, _, blocked) in enumerate(paths):
        if blocked is not None:
            strips[index] = strips[index].difference(blocked, grid_size=1e-6)
    if cutouts:
        rows = np.asarray(list(cutouts))
        cuts = _walk_cut_unions(list(cutouts.values()))
        strips[rows] = shapely.difference(strips[rows], cuts, grid_size=1e-6)
    for (material, *_), strip in zip(paths, strips, strict=True):
        yield material, strip


def _closed_service_omissions(services, carriageways, paths):
    if not services or not carriageways or not paths:
        return set()
    roads = shapely.STRtree([area for _, area in carriageways])
    walks = shapely.STRtree([line for _, line, _, _ in paths])
    areas = [route_area(axis, width) for axis, width in services]
    omitted = set()
    for index, ((axis, width), area) in enumerate(zip(services, areas, strict=True)):
        first, last = shapely.get_point(axis, [0, -1])
        shared = set(roads.query(first, "covered_by")).intersection(
            roads.query(last, "covered_by")
        )
        if not shared or set(roads.query(area, "intersects")) - shared:
            continue
        nearby = walks.query(area, "intersects")
        if any(
            material in PAVED_WALK_MATERIALS
            and area.intersection(
                line if blocked is None else line.difference(blocked)
            ).length > width
            for material, line, _, blocked in (paths[i] for i in nearby)
        ):
            omitted.add(index)
    if not omitted:
        return set()
    removed = shapely.STRtree([areas[i] for i in sorted(omitted)])
    retained = [i for i in range(len(services)) if i not in omitted]
    remaining = shapely.STRtree([areas[i] for i in retained])
    axes = {services[i][0] for i in omitted}
    for i in retained:
        axis, _ = services[i]
        ends = shapely.get_point(axis, [0, -1])
        if (
            removed.query(ends, "covered_by").size
            and not len(roads.query(areas[i], "intersects"))
            and len(remaining.query(areas[i], "intersects")) == 1
        ):
            axes.add(axis)
    return axes


@dataclass(frozen=True, slots=True)
class GroundRouteReplacement:
    source: int | str | shapely.LineString
    axis: shapely.LineString


def ground_route_source(axis, tags):
    return tags.get("id") or shapely.normalize(axis)


def _carried_axis_strips(replacements):
    by_source = {}
    for carried in replacements:
        by_source.setdefault(carried.source, []).append(carried.axis)
    return {
        source: shapely.union_all(axes).buffer(ROAD_AXIS_SNAP_M, cap_style="flat")
        for source, axes in by_source.items()
    }


def _ground_route_parts(axis, carried_axis_strips):
    if carried_axis_strips is None or not axis.intersects(carried_axis_strips):
        return (axis,)
    coincident = tuple(
        piece
        for piece in shapely.get_parts(axis.intersection(carried_axis_strips))
        if piece.geom_type == "LineString"
        and piece.length >= MINIMUM_CARRIED_AXIS_OVERLAP_M
    )
    if not coincident:
        return (axis,)
    taken = shapely.union_all(coincident).buffer(ROAD_AXIS_SNAP_M, cap_style="flat")
    return tuple(
        part for part in shapely.get_parts(axis.difference(taken)) if not part.is_empty
    )


def _unreplaced_route_axes(axis, tags, strips):
    if not strips:
        return (axis,)
    sources = tags.get("seam_source_ids") or (ground_route_source(axis, tags),)
    matching = [strips[source] for source in sources if source in strips]
    if not matching:
        return (axis,)
    strip = matching[0] if len(matching) == 1 else shapely.union_all(matching)
    return _ground_route_parts(axis, strip)


def ground_route_parts(carried_road_axes=None, carried_routes=()):
    carried_strips = (
        carried_road_axes.buffer(ROAD_AXIS_SNAP_M, cap_style="flat")
        if carried_road_axes is not None else None
    )
    replacements = _carried_axis_strips(carried_routes)

    def retained(axis, tags, *, carriageway):
        axes = _unreplaced_route_axes(axis, tags, replacements)
        if not carriageway:
            return axes
        return tuple(
            piece for axis in axes for piece in _ground_route_parts(axis, carried_strips)
        )

    return retained


def _merged_surfaces(axes, width):
    merged = shapely.line_merge(shapely.MultiLineString(axes))
    parts = shapely.get_parts(merged)
    return list(zip(parts, route_strips(parts, width), strict=True))


def _plaza_surfaces(plazas, streets):
    """Keep the carriageway between two exterior approaches to a plaza."""
    if not plazas or not streets:
        yield from plazas
        return
    corridors = [
        (axis, width)
        for width, lines in streets.items()
        for axis in shapely.get_parts(shapely.line_merge(shapely.MultiLineString(lines)))
    ]
    index = shapely.STRtree([axis for axis, _ in corridors])
    for material, plaza in plazas:
        cuts = []
        for i in index.query(plaza, predicate="crosses"):
            axis, width = corridors[i]
            if plaza.intersects(axis.boundary):
                continue
            cuts.append(route_area(axis, width))
        yield material, plaza.difference(shapely.union_all(cuts)) if cuts else plaza


def _route_mask(surface, mask):
    """Keep whole mask components touching any route envelope, including holes."""
    if (
        mask.geom_type != "MultiPolygon" or len(mask.geoms) < 16
        or surface.is_empty or shapely.get_precision(surface) or shapely.get_precision(mask)
    ):
        return mask
    parts = shapely.get_parts(mask)
    left, bottom, right, top = shapely.bounds(parts).T
    x0, y0, x1, y1 = surface.bounds
    keep = (left <= x1) & (right >= x0) & (bottom <= y1) & (top >= y0)
    # Separate tracks can span the entire tile. Avoid overlaying the streets
    # between them. Bound even a worst-case stack of overlapping envelopes.
    count = shapely.get_num_geometries(surface)
    if count > 1 and 1 < keep.sum() <= (1 << 19) // count:
        rows = np.flatnonzero(keep)
        hits, _ = shapely.STRtree(shapely.get_parts(surface)).query(parts[rows])
        keep[:] = False
        keep[rows[hits]] = True
    return mask if keep.all() else shapely.multipolygons(parts[keep])


def _walk_overlay(first, second, *, cut_first):
    """Share one contact search between the combined footprint and the lower-priority cut."""
    if (
        first.geom_type != "MultiPolygon" or len(first.geoms) < 64
        or second.geom_type not in ("Polygon", "MultiPolygon") or second.is_empty
        or shapely.get_precision(first) or shapely.get_precision(second)
        or len(first.geoms) * shapely.get_num_geometries(second) > 1 << 20
    ):
        cut = first.difference(second) if cut_first else second.difference(_route_mask(second, first))
        return first.union(second), cut
    a, b = shapely.get_parts(first), shapely.get_parts(second)
    i, j = shapely.STRtree(b).query(a, predicate="intersects")
    left, right = np.zeros(len(a), bool), np.zeros(len(b), bool)
    left[i] = right[j] = True
    first_hits, second_hits = shapely.multipolygons(a[left]), shapely.multipolygons(b[right])
    isolated = a[~left]
    merged = shapely.get_parts(first_hits.union(second_hits))
    combined = shapely.multipolygons(np.concatenate((isolated, b[~right], merged)))
    if not cut_first:
        # Keep the unpaved components in input order. Only the paved
        # components already selected for the union can cut them.
        return combined, second.difference(first_hits)
    # Isolated walks survive intact, including any holes around plazas.
    cut = shapely.get_parts(first_hits.difference(second_hits))
    return combined, shapely.multipolygons(np.concatenate((isolated, cut)))


def _below_route_scale(width, focal, distance):
    return width * focal < 0.85 * distance


def at_grade_routes(
    features,
    domain,
    *,
    focal=None,
    regional=False,
    replaced_paths=(),
    road_widths=None,
    carried_road_axes=None,
    carried_routes=(),
    walk_cuts=None,
    walk_exclusion=None,
    sand_area=None,
):
    footprints = {name: [] for name in ROUTE_MATERIALS}
    plazas = []
    streets = {}
    road_axes, paths = {}, []
    eligible = set()
    retained_routes = ground_route_parts(carried_road_axes, carried_routes)
    regional = regional or focal is not None
    origin = shapely.Point(0, 0) if focal is not None else None
    for geom, props in features:
        kind = route_class(props)
        width = at_grade_width(props)
        if width is None:
            continue
        linear = type(geom) in (shapely.LineString, shapely.MultiLineString)
        blocked = (
            walk_cuts.get((props.get("id"), geom))
            if walk_cuts and kind == "path"
            else None
        )
        if (
            replaced_paths
            and props.get("subclass") in {"footway", "steps"}
            and linear
        ):
            kept = [
                part
                for part in shapely.get_parts(geom)
                if shapely.normalize(
                    shapely.set_precision(part, 1e-6)
                    if props.get("subclass") == "steps"
                    else part
                )
                not in replaced_paths
            ]
            if not kept:
                continue
            geom = shapely.union_all(kept)
            linear = type(geom) in (shapely.LineString, shapely.MultiLineString)
        if (
            focal is not None
            and linear
            and _below_route_scale(width, focal, geom.distance(origin))
        ):
            continue
        material = (
            path_material(props) if kind == "path" else carriageway_material(props)
        )
        if linear:
            if (
                sand_area is not None
                and kind == "path"
                and props.get("subclass") == "footway"
                and not props.get("surface")
                and props.get("footway") not in {"sidewalk", "crossing"}
                and not props.get("brunnel")
            ):
                # Walking across sand does not require a separately fitted
                # tread. Keep the mapped route usable over the natural support.
                blocked = sand_area if blocked is None else blocked.union(sand_area)
            parts = (geom,) if type(geom) is shapely.LineString else shapely.get_parts(geom)
            for part in parts:
                if part.is_empty:
                    continue
                axes = retained_routes(part, props, carriageway=material in CARRIAGEWAY_MATERIALS)
                if material in CARRIAGEWAY_MATERIALS:
                    adjusted = (
                        road_widths.get(shapely.normalize(part), width)
                        if road_widths
                        else width
                    )
                    if (
                        kind not in {"service", "track"}
                        and props.get("class") == kind
                        and all(
                            props.get(key) not in NON_PUBLIC
                            for key in ("access", "vehicle", "motor_vehicle")
                        )
                    ):
                        streets.setdefault(adjusted, []).extend(axes)
                    usable, closed = road_axes.setdefault((material, adjusted), ([], []))
                    (closed if closed_service_road(props) else usable).extend(axes)
                else:
                    if (
                        material == "sidewalk"
                        and blocked is None
                        and public_footway(props)
                        and len(axes) == 1
                        and axes[0] == part
                    ):
                        eligible.add(len(paths))
                    paths.extend((material, axis, width, blocked) for axis in axes)
            continue
        area = route_area(geom, width)
        if blocked is not None:
            area = area.difference(blocked, grid_size=1e-6)
        if kind == "path" and props.get("subclass") == "pedestrian":
            plazas.extend((material, part) for part in shapely.get_parts(area))
        else:
            footprints[material].append(area)
    for material, area in _plaza_surfaces(plazas, streets):
        footprints[material].append(area)
    carriageways = []
    open_surfaces = {}
    for key, (usable, _) in road_axes.items():
        _, width = key
        surfaces = _merged_surfaces(usable, width)
        open_surfaces[key] = surfaces
        carriageways.extend(surfaces)
    closed_services = [
        (axis, width)
        for (_, width), (_, closed) in road_axes.items()
        for axis in closed
    ]
    omitted = _closed_service_omissions(closed_services, carriageways, paths)
    road_parts = []
    for key, (usable, closed) in road_axes.items():
        material, width = key
        retained = [axis for axis in closed if axis not in omitted]
        if retained:
            surfaces = _merged_surfaces((*usable, *retained), width)
        else:
            surfaces = open_surfaces[key]
        footprints[material].extend(area for _, area in surfaces)
        road_parts.extend((material, axis, width, None) for axis, _ in surfaces)
    for material, join in _road_transitions(road_parts):
        footprints[material].append(join)
    restricted = [
        (axis, route_area(axis, width))
        for axis, width in closed_services if axis not in omitted
    ]
    nodes = _route_nodes(paths)
    relocated = fit_roadside_walks(paths, nodes, eligible, open_surfaces)
    if relocated:
        for i, replacement in relocated.items():
            paths[i] = replacement
        nodes = _route_nodes(paths)
    for material, footprint in _path_footprints(paths, nodes, carriageways, restricted):
        footprints[material].append(footprint)
    for material, join in _paved_walk_joins(paths, nodes, footprints, eligible, domain):
        footprints[material].append(join)
    roads, paths, paving, unpaved, unpaved_roads = (
        clip_route_areas(footprints[name], domain, regional=regional)
        for name in ROUTE_MATERIALS
    )
    if walk_exclusion is not None:
        paths = paths.difference(walk_exclusion)
        paving = paving.difference(walk_exclusion)
        unpaved = unpaved.difference(walk_exclusion)
    if not regional:
        sidewalk = paths.difference(paving)
        hard_paths = paths.union(paving)
        reserved = hard_paths.union(unpaved)
        unpaved = unpaved.difference(hard_paths)
    else:
        hard_paths, sidewalk = _walk_overlay(paths, paving, cut_first=True)
        reserved, unpaved = _walk_overlay(hard_paths, unpaved, cut_first=False)
    # Short dirt roads need only nearby components of the paved network.
    # Select before union so unrelated crossings never enter the overlay.
    if not unpaved_roads.is_empty:
        blockers, road_mask = reserved, roads
        if regional:
            blockers = _route_mask(unpaved_roads, reserved)
            road_mask = _route_mask(unpaved_roads, roads)
        unpaved_roads = unpaved_roads.difference(blockers.union(road_mask))
    return {
        "road": roads.difference(reserved),
        "sidewalk": sidewalk,
        "paving": paving,
        "unpaved path": unpaved,
        "unpaved road": unpaved_roads,
    }


def metric_at_grade_features(group, nw, se, *, focal=None):
    """Project on-grade features, retaining whole ways at the requested scale."""
    selected, widths = [], []
    for feature in group.get("features", ()):
        width = at_grade_width(feature["properties"])
        if width is not None:
            selected.append(feature)
            widths.append(width)
    if not selected:
        return
    features = metric_tile_features(selected, group["extent"], nw, se)
    if focal is None:
        for geom, feature in features:
            yield geom, feature["properties"]
        return

    origin = shapely.Point(0, 0)
    for start in range(0, len(selected), 256):
        batch = list(islice(features, 256))
        axes = [geom for geom, _ in batch]
        distance = shapely.distance(axes, origin)
        small = _below_route_scale(np.asarray(widths[start:start + len(batch)]), focal, distance)
        for (geom, feature), skip in zip(batch, small, strict=True):
            if not skip or type(geom) not in (shapely.LineString, shapely.MultiLineString):
                yield geom, feature["properties"]


def _plane_heights(triangles, xy):
    origin, east, north = triangles.transpose(1, 0, 2)
    east = east - origin
    north = north - origin
    delta = xy - origin[:, :2]
    det = east[:, 0] * north[:, 1] - east[:, 1] * north[:, 0]
    weight_east = (delta[:, 0] * north[:, 1] - delta[:, 1] * north[:, 0]) / det
    weight_north = (east[:, 0] * delta[:, 1] - east[:, 1] * delta[:, 0]) / det
    return origin[:, 2] + east[:, 2] * weight_east + north[:, 2] * weight_north


def _grid_heights(vertices, triangles, grid):
    """Query a fixed stand against each ground layer without indexing every triangle."""
    if vertices.dtype != np.float64 or len(triangles) > 1 << 18:
        return None
    xy = grid.xy
    i, j, k = triangles.T
    x, y = vertices[:, :2].T
    bounds = []
    for axis in (x, y):
        a, b, c = axis[i], axis[j], axis[k]
        bounds.append((np.minimum(np.minimum(a, b), c), np.maximum(np.maximum(a, b), c)))
    lower, upper = (np.column_stack(pair) for pair in zip(*bounds, strict=True))
    pairs = grid.pairs(lower - MAX_SEAM_PROBE_M, upper + MAX_SEAM_PROBE_M)
    if pairs is None:
        return None
    faces, sites = pairs
    result = np.full(len(xy), -np.inf)
    if not len(sites):
        return result

    # Resolve strict interiors in either winding. For points near a side or
    # a collapsed facet replay all their candidate faces, including seam probes.
    panels = vertices[triangles[faces]]
    a, b, c = (panels[:, :, :2] - xy[sites, None]).transpose(1, 2, 0)

    def cross(u, v):
        return u[0] * v[1] - u[1] * v[0]

    u, v, w = cross(a, b), cross(b, c), cross(c, a)
    low, high = np.minimum(np.minimum(u, v), w), np.maximum(np.maximum(u, v), w)
    scale = max(1., abs(a).max(), abs(b).max(), abs(c).max())
    # The three signed double areas sum to the face's double area. Bound
    # both roundoff in their products and movement of a seam probe.
    tolerance = (
        2 * MIN_SUPPORT_AREA_M2 + 64 * np.finfo(float).eps * scale**2
        + 4 * MAX_SEAM_PROBE_M * scale
    )
    inside = (low > tolerance) | (high < -tolerance)
    np.maximum.at(result, sites[inside], _plane_heights(panels[inside], xy[sites[inside]]))
    uncertain = ~(inside | ((low < -tolerance) & (high > tolerance)))
    if uncertain.any():
        check = np.zeros(len(xy), dtype=bool)
        check[sites[uncertain]] = True
        selected = np.unique(faces[check[sites]])
        result[check] = indexed_surface_elevations((vertices, triangles[selected]))(xy[check])
    return result


def _fitted_seam_probes(index, points, radius):
    """Find opposing supports even when a narrow joint runs obliquely."""
    disk = shapely.Point(0, 0).buffer(radius)
    probes = np.repeat(points[:, None], 2, axis=1)
    for pair, xy in zip(probes, points, strict=True):
        faces = index.query(shapely.Point(xy), "dwithin", distance=radius)
        local = shapely.transform(
            index.geometries[faces], lambda p, origin=xy: p - origin
        )
        patch = shapely.union_all(shapely.intersection(local, disk))
        # Every offset in this overlap has paving at its reflection too.
        overlap = patch.intersection(shapely.transform(patch, np.negative))
        if overlap.area > 0:
            offset = np.asarray(overlap.representative_point().coords[0])
            pair[:] = xy + offset, xy - offset
    return probes


def indexed_surface_elevations(mesh, *, local_probes=False, fitted_seams=False):
    vertices, faces = mesh
    triangles = np.asarray(vertices)[np.asarray(faces)]
    footprints = face_polygons(triangles[..., :2])
    valid = shapely.area(footprints) > MIN_SUPPORT_AREA_M2
    triangles = triangles[valid]
    index = shapely.STRtree(footprints[valid])
    probe_limit = CONTACT_TOLERANCE_M / 2 if fitted_seams else MAX_SEAM_PROBE_M

    def covered(xy, points, ceiling):
        site, triangle = index.query(points, predicate="covered_by")
        heights = np.full(len(xy), -np.inf)
        if not len(site):
            return heights
        z = _plane_heights(triangles[triangle], xy[site])
        if ceiling is not None:
            below = z <= np.broadcast_to(ceiling, (len(xy),))[site]
            site, z = site[below], z[below]
        np.maximum.at(heights, site, z)
        return heights

    def sample(xy, *, ceiling=None):
        xy = np.asarray(xy)
        # Short entrance strips often miss an entire material layer. Include
        # the seam probes so that both sides of a roundoff gap remain eligible.
        if local_probes and 16 <= len(xy) <= 256:
            x, y = np.asarray(xy, dtype=float).T
            bounds = shapely.box(
                x.min() - probe_limit, y.min() - probe_limit,
                x.max() + probe_limit, y.max() + probe_limit,
            )
            if not index.query(bounds).size:
                return np.full(len(xy), -np.inf)
        sites = shapely.points(xy)
        heights = covered(xy, sites, ceiling)
        missing = np.flatnonzero(heights == -np.inf)
        if not len(missing):
            return heights

        # Snapped paving can separate by more than floating-point roundoff.
        # Bound the entire span between matching, opposite supports.
        points = np.asarray(xy[missing], dtype=float)
        if fitted_seams:
            radius = np.full(len(points), probe_limit)
        else:
            scale = np.maximum(1.0, np.max(np.abs(points), axis=1))
            radius = np.minimum(64 * np.spacing(scale), probe_limit)
        near, _ = index.query(sites[missing], "dwithin", distance=radius)
        possible = np.flatnonzero(np.bincount(near) >= 2)
        if not len(possible):
            return heights
        ids = missing[possible]
        if fitted_seams:
            probes = _fitted_seam_probes(index, points[possible], probe_limit)
        else:
            offsets = np.array([[1, 0], [-1, 0], [0, 1], [0, -1]])
            probes = xy[ids, None] + radius[possible, None, None] * offsets
        limits = None
        if ceiling is not None:
            limits = np.repeat(np.broadcast_to(ceiling, (len(xy),))[ids], probes.shape[1])
        probes = probes.reshape(-1, 2)
        pairs = covered(probes, shapely.points(probes), limits).reshape(len(ids), -1, 2)
        valid = np.isfinite(pairs).all(axis=2)
        a, b = pairs[valid].T
        match = abs(a - b) <= CONTACT_TOLERANCE_M
        np.maximum.at(heights, ids[np.nonzero(valid)[0][match]], (a[match] + b[match]) / 2)
        return heights

    return sample


def surface_elevations(mesh, xy):
    vertices, triangles = mesh
    if not len(triangles) or not len(xy):
        return np.full(len(xy), -np.inf)
    if len(triangles) >= 4096 and np.isfinite(xy).all():
        triangles = _ground_candidates(vertices, np.asarray(triangles), xy)
    return indexed_surface_elevations((vertices, triangles))(xy)


def excavate_soil(meshes, area):
    """Clip only soil triangles, retaining the surrounding grade and courtyard islands."""
    for material in SOIL_MATERIALS:
        if material in meshes:
            vertices, faces = meshes[material]
            meshes[material] = cut_terrain(np.asarray(vertices), np.asarray(faces), area)


def cut_terrain(vertices, faces, area):
    if area.is_empty or not len(faces):
        return vertices, faces
    nearby = scan_window_faces(vertices, faces, area.bounds)
    # Distant entrances can share one excavation. Avoid constructing
    # polygons for all terrain between the individual cuts.
    if (
        len(nearby) >= 4096 and len(vertices) <= 12 * len(nearby)
        and faces.shape[1] == 3 and shapely.get_num_geometries(area) > 1
    ):
        bounds = shapely.bounds(shapely.get_parts(area))
        if np.isfinite(bounds).all():
            touches = face_window_filter(bounds[:, :2], bounds[:, 2:])
            nearby = nearby[touches(vertices, faces[nearby])]
    cells = face_polygons(vertices[faces[nearby], :2])
    if len(cells) >= 128:
        shapely.prepare(area)
    touched = shapely.intersects(area, cells)
    if not touched.any():
        return vertices, faces
    removed = nearby[touched]
    remaining = shapely.difference(cells[touched], area)
    points, replacement = triangle_projection.project_triangles(
        remaining, vertices[faces[removed]]
    )
    unchanged = np.ones(len(faces), dtype=bool)
    unchanged[removed] = False
    return np.vstack((vertices, points)), np.vstack(
        (faces[unchanged], replacement + len(vertices))
    )


def replace_terrain_patch(vertices, faces, patch_vertices, patch_faces, *, footprint=None):
    if not len(patch_faces):
        return vertices, faces
    if footprint is None:
        footprint = shapely.union_all(face_polygons(patch_vertices[patch_faces, :2]))
    ground, remaining = cut_terrain(vertices, faces, footprint)
    return np.vstack((ground, patch_vertices)), np.vstack(
        (remaining, patch_faces + len(ground))
    )


def grassland_material(properties):
    if properties.get("class") == "grass":
        return "meadow" if properties.get("subclass") == "meadow" else "grass"
    return None


def surface_labels(points, base, footprints, *, cover_base=None):
    labels = base.copy()
    keys = np.asarray(tuple(footprints), dtype=labels.dtype)
    parts, owners = shapely.get_parts(tuple(footprints.values()), return_index=True)
    result = first_containing_parts(points, parts)
    priority = np.full(len(points), len(keys), dtype=int)
    pending = None
    if result is not None:
        hits = result >= 0
        priority[hits] = owners[result[hits]]
        pending = np.flatnonzero(result == -2)
    if pending is None or len(pending):
        # The GPU defers uncertain boundary predicates to the exact search.
        subset = points if pending is None else np.asarray(points)[pending]
        if isinstance(subset, np.ndarray) and subset.ndim == 2:
            subset = shapely.points(subset)
        matched, sample = shapely.STRtree(subset).query(parts, predicate="contains")
        if result is not None:
            sample = pending[sample]
        np.minimum.at(priority, sample, owners[matched])
    selected = priority < len(keys)
    if cover_base is not None:
        selected &= base == cover_base
    labels[selected] = keys[priority[selected]]
    return labels


def _label_centres(xy, base, footprints, cover_base):
    """Index runs of nearby triangle centres instead of individual points."""
    if not len(xy) or not footprints:
        return base
    width = 32
    parts, owners = shapely.get_parts(tuple(footprints.values()), return_index=True)
    if len(xy) < 1024 or len(parts) * width > len(xy):
        return surface_labels(shapely.points(xy), base, footprints, cover_base=cover_base)

    starts = np.arange(0, len(xy), width)
    low = np.minimum.reduceat(xy, starts, axis=0)
    high = np.maximum.reduceat(xy, starts, axis=0)
    blocks = shapely.STRtree(shapely.box(*low.T, *high.T))
    keys = tuple(footprints)
    offsets = np.arange(width)
    labels = base.copy()
    # Unordered meshes can give blocks very wide envelopes. Bound the
    # extra scans before switching to the individual point index.
    remaining = 8 * len(starts)
    # Write the highest priority footprint last. Test eligibility against
    # the original material even where several footprints overlap.
    for part, owner in zip(parts[::-1], owners[::-1], strict=True):
        hits = blocks.query(part)
        if not len(hits):
            continue
        remaining -= len(hits)
        if remaining < 0:
            return surface_labels(shapely.points(xy), base, footprints, cover_base=cover_base)
        rows = (starts[hits, None] + offsets).ravel()
        rows = rows[rows < len(xy)]
        if cover_base is not None:
            rows = rows[base[rows] == cover_base]
        inside = shapely.contains_xy(part, xy[rows, 0], xy[rows, 1])
        labels[rows[inside]] = keys[owner]
    return labels


def terrain_triangles(quads):
    return quads[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)


def _ground_candidates(vertices, triangles, xy):
    """Discard triangle boxes that cannot contain a sample or its seam probes."""
    if len(xy) == 1:
        # A single newly visible root has no extent for a sample grid.
        point = np.asarray(xy[0], dtype=float)
        bounds = point - MAX_SEAM_PROBE_M, point + MAX_SEAM_PROBE_M
        return triangles[scan_window_faces(np.asarray(vertices), triangles, bounds)]
    # A summed-area table gives constant-time box queries even for long faces.
    # Resolution only affects the cost of the subsequent exact triangle test.
    side = int(np.clip(4 * np.sqrt(len(xy)), 32, 1024))
    xy = np.asarray(xy, dtype=float)
    lower = xy.min(axis=0)
    scale = side / np.maximum(xy.max(axis=0) - lower, 1e-6)

    def cell(points):
        return np.clip((points - lower) * scale, 0, side).astype(np.intp).T

    occupied = np.zeros((side + 2, side + 2), dtype=np.int32)
    occupied[tuple(cell(xy) + 1)] = 1
    occupied.cumsum(axis=0, out=occupied)
    occupied.cumsum(axis=1, out=occupied)
    a, b, c = np.asarray(vertices, dtype=float)[triangles.T, :2]
    west, south = cell(np.minimum(np.minimum(a, b), c) - MAX_SEAM_PROBE_M)
    east, north = cell(np.maximum(np.maximum(a, b), c) + MAX_SEAM_PROBE_M) + 1
    count = (
        occupied[east, north] - occupied[west, north]
        - occupied[east, south] + occupied[west, south]
    )
    return triangles[count > 0]


def ground_heights(meshes, xy):
    height = np.full(len(xy), -np.inf)
    if not len(xy):
        return height
    xy = np.asarray(xy)
    grid = None
    for vertices, faces in meshes:
        if len(faces):
            faces = np.asarray(faces)
            triangles = terrain_triangles(faces) if faces.shape[1] == 4 else faces
            sampled = None
            if len(xy) >= 128 and xy.dtype == np.float64 and len(triangles) >= 512:
                if grid is None and np.isfinite(xy).all():
                    grid = PointGrid(xy)
                if grid is not None:
                    sampled = _grid_heights(np.asarray(vertices), triangles, grid)
            if sampled is None:
                sampled = surface_elevations((vertices, triangles), xy)
            np.maximum(height, sampled, out=height)
    return height


def partition_ground(vertices, quads, base, names, footprints, *, breaks=()):
    yield from partition_triangles(
        vertices,
        terrain_triangles(quads),
        np.repeat(base, 2),
        names,
        footprints,
        breaks=breaks,
    )


def _crossing_faces(xy, edges, *, triangles=None):
    lines = line_segments(edges)
    indexed = triangles is not None
    if triangles is not None and len(xy) > 2 * len(triangles):
        # A small crop can still reference a whole tile of vertices.
        xy, triangles = xy[triangles], None
    crossing = grid_crossings(xy, lines, triangles=triangles)
    if crossing is not None:
        return crossing, None if indexed else shapely.polygons(xy[crossing])
    if triangles is not None:
        xy = xy[triangles]
    segments = shapely.linestrings(lines)
    # Sparse boundaries can reject whole blocks before we construct triangle polygons.
    block_size = 64
    candidates = slice(None)
    if len(segments) * block_size < len(xy):
        starts = np.arange(0, len(xy), block_size)
        flat = xy.reshape(-1, 2)
        low = np.minimum.reduceat(flat, 3 * starts, axis=0)
        high = np.maximum.reduceat(flat, 3 * starts, axis=0)
        blocks = shapely.box(*low.T, *high.T)
        touched, _ = shapely.STRtree(segments).query(blocks, predicate="intersects")
        active = np.zeros(len(blocks), dtype=bool)
        active[touched] = True
        candidates = np.flatnonzero(np.repeat(active, block_size)[: len(xy)])
    selected = xy[candidates]
    if len(selected) >= 8192 and 0 < len(lines) <= len(selected) // 3 and xy.dtype == np.float64:
        hits = crossing_mask(selected, lines, segments)
        if hits is not None:
            crossing = np.zeros(len(xy), dtype=bool)
            crossing[candidates] = hits
            return crossing, None if indexed else shapely.polygons(selected[hits])
    areas = shapely.polygons(selected)
    _, touched = shapely.STRtree(areas).query(segments, predicate="intersects")
    hits = np.zeros(len(areas), dtype=bool)
    hits[touched] = True
    crossing = np.zeros(len(xy), dtype=bool)
    crossing[candidates] = hits
    return crossing, areas[hits]


def _cut_boundaries(ground, faces, vertex_count):
    """Trim repeated edge runs without rotating or splitting triangle rings."""
    def full():
        xy = ground[:, [0, 1, 2, 0], :2].reshape(-1, 2)
        return CutRings(xy, np.full(len(faces), 4, dtype=np.intp))

    if len(faces) < 512 or vertex_count > 3_000_000_000 or faces.min() < 0:
        return full()
    faces = faces.astype(np.int64, copy=False)
    end = faces[:, [1, 2, 0]]
    # Keep the first occurrence in its original direction. Remove only
    # prefixes and suffixes so GEOS visits the remaining edges in order.
    keep = first_edges(faces, end, vertex_count)
    if np.count_nonzero(keep) > 0.9 * keep.size:
        return full()
    mask = keep.reshape(-1, 3) @ np.array([1, 2, 4], dtype=np.uint8)
    # Bit 0 starts at corner 0, bit 1 at corner 1 and bit 2 at corner 2.
    # Keep the middle edge of mask 5 to avoid rotating a closed line.
    sizes = np.array([0, 2, 2, 3, 2, 4, 3, 4])[mask]
    first_corner = np.array([0, 0, 1, 0, 2, 0, 1, 0])[mask]
    rows = np.repeat(np.arange(len(faces)), sizes)
    corners = (np.arange(len(rows)) + (first_corner + sizes - sizes.cumsum())[rows]) % 3
    return CutRings(ground[rows, corners, :2], sizes[mask != 0])


def _face_components(faces, vertex_count):
    """Connect each incident triangle to one representative per vertex."""
    count = len(faces)
    via = np.empty(vertex_count, dtype=np.int32)
    rows = np.arange(count, dtype=np.int32)
    via[faces] = rows[:, None]
    # Three links per face suffice even when many faces meet at one vertex.
    graph = csr_matrix((
        np.ones(faces.size, dtype=bool), via[faces].ravel(),
        np.arange(0, faces.size + 1, 3, dtype=np.int32),
    ), shape=(count, count))
    size, groups = connected_components(graph, directed=False)
    representatives = np.empty(size, dtype=np.int32)
    representatives[groups] = rows
    return representatives, groups


def _corner_membership(vertices, corners, base, footprint, cover_base):
    """Share one membership bit per distinct first corner of eligible uncut faces."""
    if surface_part_kernel.get() is None:
        return None
    eligible = None if cover_base is None else base == cover_base
    members = np.zeros(len(vertices), dtype=bool)
    members[corners if eligible is None else corners[eligible]] = True
    rows = np.flatnonzero(members)
    xy = vertices[rows, :2]
    result = first_containing_parts(xy, shapely.get_parts(footprint))
    if result is None:
        return None
    members[rows] = result >= 0
    pending = result == -2
    if pending.any():
        members[rows[pending]] = shapely.contains_xy(footprint, *xy[pending].T)
    inside = members[corners]
    if eligible is not None:
        inside &= eligible
    return inside


def _fixed_labels(vertices, faces, base, footprints, cover_base, edges):
    if not len(faces) or not footprints:
        return base
    groups = None
    if (
        len(faces) >= 2048 and vertices.dtype == np.float64 and not shapely.get_precision(edges)
        and len(vertices) <= 4 * faces.size and faces.size < np.iinfo(np.int32).max
    ):
        # Every face touching a boundary was removed, including vertex
        # contacts. Membership is constant across each remaining component.
        if len(footprints) == 1 and len(faces) >= 65536 and len(vertices) <= len(faces):
            label, footprint = next(iter(footprints.items()))
            inside = _corner_membership(vertices, faces[:, 0], base, footprint, cover_base)
            if inside is not None:
                base[inside] = label
                return base
        rows, groups = _face_components(faces, len(vertices))
        faces = faces[rows]
    xy = vertices[faces, :2]
    centres = xy.mean(axis=1)
    if len(footprints) == 1:
        label, footprint = next(iter(footprints.items()))
        inside = shapely.contains_xy(footprint, *centres.T)
        if groups is not None:
            inside = inside[groups]
        if cover_base is not None:
            inside &= base == cover_base
        base[inside] = label
        return base
    if groups is None:
        return _label_centres(centres, base, footprints, cover_base)
    # A component can contain several original materials. Resolve priority
    # once, then apply the winning footprint only to eligible faces.
    indexed = dict(enumerate(footprints.values()))
    owner = _label_centres(centres, np.full(len(centres), -1), indexed, None)[groups]
    covered = owner >= 0
    if cover_base is not None:
        covered &= base == cover_base
    base[covered] = np.asarray(tuple(footprints))[owner[covered]]
    return base


def _partition_edges(footprints, breaks, regional):
    shapes = [*shapely.boundary(list(footprints.values())), *breaks]
    # Face selection only needs the original segments. Node regional linework
    # once with the terrain rings on the common micron grid. Fixed precision
    # and mixed collections still need their original overlay semantics.
    if regional and shapes and not shapely.get_precision(shapes).any():
        lines = shapely.get_parts(shapes)
        if (len(lines) and not shapely.get_precision(lines).any()
                and np.all(shapely.get_type_id(lines) == shapely.GeometryType.LINESTRING)):
            return shapely.multilinestrings(lines)
    return shapely.union_all(shapes)


def partition_triangles(
    vertices, triangles, base, names, footprints, *, breaks=(), cover_base=None, cut_cache=None, regional=False,
):
    edges = _partition_edges(footprints, breaks, regional)
    crossing, source = _crossing_faces(vertices[:, :2], edges, triangles=triangles)
    fixed_faces = triangles[~crossing]
    fixed = _fixed_labels(vertices, fixed_faces, base[~crossing], footprints, cover_base, edges)
    for label, rows in grouped_rows(fixed):
        yield names[label], vertices, fixed_faces[rows]
    if not crossing.any():
        return

    cut = triangles[crossing]
    ground, materials = vertices[cut], base[crossing]
    rings = _cut_boundaries(ground, cut, len(vertices))
    parts = _split_crossings(ground, materials, footprints, cover_base, source, rings, edges)
    if cut_cache is not None:
        parts = cut_cache(ground, materials, rings, edges, parts)
    for label, points, faces in parts:
        yield names[label], points, faces


def _split_crossings(ground, materials, footprints, cover_base, source, rings, edges):
    # A micron grid makes coincident edges stable during noding.
    grid = 1e-6
    cells = crossing_cells(rings, edges, grid, compact=True)
    samples = cells.points if isinstance(cells, CutSamples) else shapely.point_on_surface(cells)
    cell, parent = triangle_parents(ground, source, samples)
    labels = surface_labels(
        samples[cell], materials[parent], footprints, cover_base=cover_base,
    )
    # Keep large surfaces streaming. Small islands and individual basins
    # share one triangulation and projection pass in material order.
    order = np.argsort(labels, kind="stable")
    keys = labels[order]
    ends = np.r_[np.flatnonzero(keys[:-1] != keys[1:]) + 1, len(keys)]
    start = group = 0
    while start < len(keys):
        last = np.searchsorted(ends, start + 8192)
        stops = ends[group:last + 1]
        rows = order[start:stops[-1]]
        meshes = triangle_projection.project_groups(
            cells, ground[parent[rows]], np.diff(np.r_[start, stops]), rows=cell[rows],
            corner_tolerance=0.500001 * grid,
        )
        for stop, mesh in zip(stops, meshes, strict=True):
            yield keys[stop - 1], *mesh
        start, group = stops[-1], last + 1
