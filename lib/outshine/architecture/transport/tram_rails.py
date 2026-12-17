"""Embedded tram rail heads on the same fitted surfaces as their carriageways."""

from collections import defaultdict
from itertools import combinations

import numpy as np
import shapely

from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from outshine.architecture.transport.passage_pavement import triangle_weights
from outshine.architecture.transport.rail_hardware import RailRecipe
from outshine.architecture.transport.rail_parameters import (
    RAIL_CONTACT_TOLERANCE_M,
    TRAM_BED_WIDTH_M,
)
from outshine.architecture.transport.rail_turnouts import (
    TURN_CHORD_ERROR_M,
    TrackLayout,
)
from outshine.architecture.transport.road_grade_contacts import TOLERANCE_M
from outshine.geometry.mesh_buffers import (
    boundary_edge_mask,
    boundary_edges,
    vertical_faces,
)
from outshine.geometry.triangle_projection import project_triangles
from outshine.terrain.ground_surface import clip_route_areas

RAIL_HEAD_WIDTH_M = 0.072
RAIL_HEAD_SPACING_M = RailRecipe().gauge_m + RAIL_HEAD_WIDTH_M
RAIL_HEAD_RISE_M = 0.007
FLANGEWAY_WIDTH_M = 0.046
FLANGEWAY_DEPTH_M = 0.029
SWITCH_SEPARATION_M = RAIL_HEAD_WIDTH_M + FLANGEWAY_WIDTH_M + 2 * TURN_CHORD_ERROR_M
TRAM_SURFACE_OFFSETS = {
    "tram rail": RAIL_HEAD_RISE_M,
    "tram flangeway": -FLANGEWAY_DEPTH_M,
}


def track_offsets(lines, centre):
    offsets = shapely.offset_curve(
        np.asarray(lines, dtype=object)[:, None], [-centre, centre], join_style="round"
    ).ravel()
    # GEOS can split a near-straight offset at a shared vertex. Preserve gaps
    # and direction so wheel stations still follow the original axis.
    split = shapely.get_type_id(offsets) == shapely.GeometryType.MULTILINESTRING
    if split.any():
        offsets[split] = shapely.line_merge(offsets[split], directed=True)
    return offsets


def track_strips(lines, centre, width):
    offsets = track_offsets(lines, centre)
    return shapely.get_parts(shapely.buffer(offsets, width / 2, cap_style="flat"))


def rail_head_footprints(routes):
    centre = RAIL_HEAD_SPACING_M / 2
    return track_strips([line for _, line in routes], centre, RAIL_HEAD_WIDTH_M)


def _unsafe_triangles(top, cells, ground, clearance):
    deck = top.vertices[top.triangles]
    built = shapely.STRtree(shapely.polygons(deck[:, :, :2]))
    soil, plate = built.query(cells, "intersects")
    overlap = shapely.intersection(cells[soil], built.geometries[plate])
    points, owners = shapely.get_coordinates(overlap, return_index=True)
    terrain = ground[soil[owners]]
    pavement = deck[plate[owners]]
    terrain_z = np.sum(
        triangle_weights(terrain[:, :, :2], points) * terrain[:, :, 2], axis=1
    )
    deck_z = np.sum(
        triangle_weights(pavement[:, :, :2], points) * pavement[:, :, 2], axis=1
    )
    unsafe = owners[(deck_z - terrain_z) < SLAB_DEPTH + clearance - 1e-6]
    return shapely.union_all(overlap[np.unique(unsafe)])


def tram_underdeck_reservations(decks, vertices, faces, interest):
    spans = [deck for deck in decks if deck.footprint.intersects(interest)]
    if not spans:
        return ()
    ground = vertices[faces]
    index = shapely.STRtree(shapely.polygons(ground[:, :, :2]))
    clearance = LOWER_CLEARANCE["transit"] + RAIL_HEAD_RISE_M
    reserved = []
    for deck in spans:
        lower = deck.footprint.intersection(deck.lower_routes).intersection(interest)
        selected = index.query(lower, predicate="intersects")
        if not len(selected):
            reserved.append(deck.footprint)
            continue
        cells = shapely.intersection(index.geometries[selected], lower)
        if (top := getattr(deck, "top", None)) is not None:
            unsafe = _unsafe_triangles(top, cells, ground[selected], clearance)
            # Keep rounding slivers from growing to full track width during erosion.
            permitted = lower.difference(unsafe, grid_size=1e-6)
            reserved.append(deck.footprint.difference(permitted, grid_size=1e-6))
            continue
        subfaces, owners = shapely.get_parts(cells, return_index=True)
        valid = shapely.get_type_id(subfaces) == shapely.GeometryType.POLYGON
        if not valid.any():
            reserved.append(deck.footprint)
            continue
        cell_ground, _ = project_triangles(
            subfaces[valid], ground[selected[owners[valid]]]
        )
        samples = cell_ground.reshape(-1, 3, 3)
        ceiling = deck.height(samples[:, :, :2]) - SLAB_DEPTH
        unsafe = (ceiling - samples[:, :, 2] < clearance - 1e-6).any(axis=1)
        clipped = shapely.union_all(shapely.polygons(samples[unsafe, :, :2]))
        reserved.append(deck.footprint.difference(lower.difference(clipped)))
    return reserved


def _clip_axes(lines, usable):
    parts, owners = shapely.get_parts(
        shapely.intersection(lines, usable), return_index=True
    )
    # A short link between switches can be narrower than the bed is wide.
    return [
        part
        for part, owner in zip(parts, owners, strict=True)
        if part.geom_type == "LineString"
        and not part.is_empty
        and (part.length >= TRAM_BED_WIDTH_M or part.equals(lines[owner]))
    ]


def _track_joins(lines):
    # Offset the bend as a single curve so the outside rail has no open wedge.
    arms = defaultdict(list)
    for line in lines:
        coords = line.coords
        for end, inside in ((coords[0], coords[1]), (coords[-1], coords[-2])):
            arms[end].append(inside)
    for end, points in arms.items():
        if len(points) not in (2, 3):
            continue
        delta = np.subtract(points, end)
        lengths = np.linalg.norm(delta, axis=1)
        if not lengths.all():
            continue
        directions = delta / lengths[:, None]
        gap, a, b = min(
            (np.linalg.norm(directions[a] + directions[b]), a, b)
            for a, b in combinations(range(len(points)), 2)
        )
        if TURN_CHORD_ERROR_M < gap * RAIL_HEAD_SPACING_M / 2 <= SWITCH_SEPARATION_M:
            yield shapely.LineString([points[a], end, points[b]])


def _switch_grooves(layout, positions, usable, joined):
    """A movable frog interrupts only the inactive groove at the running head."""
    if positions is None:
        positions = (False,) * len(layout.turnouts)
    slots = [*_clip_axes(layout.fixed_axes, usable), *joined]
    offset = (RailRecipe().gauge_m - FLANGEWAY_WIDTH_M) / 2
    strips = []
    all_axes = slots.copy()
    for switch, branch in zip(layout.turnouts, positions, strict=True):
        if not (switch.main.intersects(usable) or switch.branch.intersects(usable)):
            continue
        active, *other = switch.flangeways(SWITCH_SEPARATION_M, branch_selected=branch)
        running = _clip_axes([active], usable)
        slots.extend(running)
        all_axes.extend(running)
        if not other or not (tail := _clip_axes(other, usable)):
            continue
        all_axes.extend(tail)
        grooves = track_strips(tail, offset, FLANGEWAY_WIDTH_M)
        if running:
            heads = shapely.union_all(
                track_strips(running, RAIL_HEAD_SPACING_M / 2, RAIL_HEAD_WIDTH_M)
            )
            grooves = shapely.difference(grooves, heads, grid_size=1e-6)
        strips.extend(grooves)
    slots.extend(_track_joins(all_axes))
    if slots:
        strips.extend(track_strips(slots, offset, FLANGEWAY_WIDTH_M))
    return strips


def _terminal_heads(routes, path, running):
    """Set the whole crossing under a stop without extending the journey."""
    index = shapely.STRtree(routes)
    for end, inside in ((0, 1), (-1, -2)):
        stop = shapely.Point(path.coords[end])
        approach = shapely.LineString([path.coords[inside], path.coords[end]])
        nearby = index.query(stop, "dwithin", TRAM_BED_WIDTH_M)
        for i in index.query(stop, "dwithin", RAIL_CONTACT_TOLERANCE_M):
            route = routes[i]
            if not route.buffer(RAIL_CONTACT_TOLERANCE_M).covers(approach):
                continue
            for j in nearby:
                other = routes[j]
                if not route.crosses(other):
                    continue
                # Two half beds overlap here. A skew crossing can extend well
                # beyond the stop along the selected rail.
                overlap = route.intersection(other.buffer(TRAM_BED_WIDTH_M))
                for part in shapely.get_parts(overlap):
                    if not part.dwithin(
                        stop, RAIL_CONTACT_TOLERANCE_M
                    ) or not part.crosses(other):
                        continue
                    heads = track_strips(
                        [part], RAIL_HEAD_SPACING_M / 2, RAIL_HEAD_WIDTH_M
                    )
                    crossing = shapely.union_all(heads).intersection(
                        other.buffer(TRAM_BED_WIDTH_M / 2)
                    )
                    if shapely.intersects(running, crossing).any():
                        yield crossing


def tram_rail_regions(routes, bed, *, switch_grooves=None, running_path=None):
    heads = track_strips(routes, RAIL_HEAD_SPACING_M / 2, RAIL_HEAD_WIDTH_M)
    if switch_grooves is None:
        grooves = track_strips(
            routes, (RailRecipe().gauge_m - FLANGEWAY_WIDTH_M) / 2, FLANGEWAY_WIDTH_M
        )
        flangeway = clip_route_areas(grooves, bed)
    else:
        flangeway = shapely.set_precision(clip_route_areas(switch_grooves, bed), 1e-6)
    if running_path is not None:
        # Set movable crossing noses on the selected itinerary only. Keep the
        # original bed and rail strips so a missing track cannot be invented.
        running = track_strips(
            [running_path], RAIL_HEAD_SPACING_M / 2, RAIL_HEAD_WIDTH_M
        )
        protected = shapely.union_all(
            [*running, *_terminal_heads(routes, running_path, running)]
        )
        flangeway = flangeway.difference(protected, grid_size=1e-6)
    rail = clip_route_areas(heads, bed).difference(flangeway, grid_size=1e-6)
    return rail, flangeway


def draw_embedded_tram_surface(meshes, name, points, faces, area, *, open_edges=None):
    rise = TRAM_SURFACE_OFFSETS[name]
    material = "rail head" if name == "tram rail" else name
    edges = points[faces[:, [[0, 1], [1, 2], [2, 0]]]].reshape(-1, 2, 3)
    rims = boundary_edges(edges, area.boundary)
    if rise < 0:
        if open_edges is not None:
            rims = rims[~boundary_edge_mask(rims, open_edges)]
        rims = rims[:, ::-1]
    vertical_faces(meshes, material, rims, rims[:, :, 2] + rise)
    used, inverse = np.unique(faces, return_inverse=True)
    xyz = points[used]
    xyz[:, 2] += rise
    meshes.add(material, xyz, inverse.reshape(-1, 3))


def _water_bridge_joins(tracks, obstacles, context):
    """Carry each fitted bridge track through the setback at its own bank."""
    for crossing, course in tracks:
        deck = crossing.footprint
        contacts = course.intersection(deck.boundary)
        for point in shapely.get_parts(contacts):
            if point.geom_type != "Point" or not context.covers(point):
                continue
            tie = point.buffer(TRAM_BED_WIDTH_M)
            # The bridge owns the far side. Keep the full clearance from
            # every other obstruction on the approach.
            local = obstacles.intersection(tie.buffer(TRAM_BED_WIDTH_M / 2))
            other = local.difference(deck.buffer(TOLERANCE_M), grid_size=1e-6)
            clear = tie.difference(other.buffer(TRAM_BED_WIDTH_M / 2))
            for part in _clip_axes([course], clear):
                if part.dwithin(point, 1e-6):
                    yield part


def _turnout_aprons(bed, protected):
    """Round compact notches at diverging track edges, keeping long medians."""
    margin = (TRAM_BED_WIDTH_M - RAIL_HEAD_SPACING_M - RAIL_HEAD_WIDTH_M) / 2
    closed = bed.buffer(margin, quad_segs=4).buffer(-margin, quad_segs=4)
    pieces = shapely.get_parts(closed.difference(bed, grid_size=1e-6))
    area = shapely.area(pieces)
    pieces = pieces[(area > TOLERANCE_M**2) & (area < TRAM_BED_WIDTH_M**2)]
    pieces = pieces[shapely.length(pieces) < 4 * TRAM_BED_WIDTH_M]
    pieces = pieces[~shapely.is_empty(shapely.buffer(pieces, -TOLERANCE_M))]
    for obstacle in protected:
        pieces = pieces[~shapely.intersects(pieces, obstacle)]
    return bed.union(shapely.union_all(pieces), grid_size=1e-6) if len(pieces) else bed


def street_tram_surfaces(
    tram,
    extent,
    pavement,
    blocked,
    decks,
    vertices,
    faces,
    *,
    water_tracks=(),
    centre_space=None,
    tunnel_footprint=None,
    journey=None,
    apron_exclusions=None,
):
    lines = tram.axes if isinstance(tram, TrackLayout) else tram
    has_turnouts = isinstance(tram, TrackLayout) and tram.turnouts
    if not lines:
        return {}
    half = TRAM_BED_WIDTH_M / 2
    interest = shapely.union_all(shapely.buffer(lines, 2 * half)).intersection(extent)
    underdecks = tram_underdeck_reservations(decks, vertices, faces, interest)
    # Keep a full accepted segment beyond the bed on either side of a window.
    # Only physical obstacles need a setback. Crop the finished strips below.
    obstacles = shapely.union_all([*blocked, *underdecks])
    domain = extent.difference(obstacles)
    context = extent.buffer(half + TRAM_BED_WIDTH_M)
    usable = context.difference(obstacles.buffer(half, quad_segs=2))
    if centre_space is not None:
        usable = usable.intersection(centre_space)
    routes = _clip_axes(lines, usable)
    joined = list(_water_bridge_joins(water_tracks, obstacles, context))
    for deck in decks:
        tracks = getattr(deck, "tram_tracks", ())
        if not tracks:
            continue
        ends = shapely.union_all(shapely.buffer(deck.ground_anchors, TRAM_BED_WIDTH_M))
        joined.extend(
            _clip_axes([track.course for track in tracks], ends.intersection(context))
        )
    routes.extend(joined)
    positions = path = None
    if journey is not None:
        path, positions = journey
        requested = path.intersection(extent)
        carried = [line.intersection(c.footprint) for c, line in water_tracks]
        if not requested.length or not shapely.union_all([*routes, *carried]).buffer(
            1e-6
        ).covers(requested):
            raise ValueError("street tram journey leaves the usable track")
    if not routes:
        return {}
    grooves = _switch_grooves(tram, positions, usable, joined) if has_turnouts else None
    routes.extend(list(_track_joins(routes)))
    strips = shapely.buffer(routes, half, cap_style="flat", join_style="round")
    formation = shapely.union_all(strips)
    if tunnel_footprint is not None:
        domain = domain.difference(tunnel_footprint, grid_size=1e-6)
    bed = clip_route_areas([formation], domain)
    rail, flangeway = tram_rail_regions(
        routes, bed, switch_grooves=grooves, running_path=path
    )
    if apron_exclusions is not None:
        concrete = _turnout_aprons(formation, apron_exclusions)
        bed = clip_route_areas([concrete], domain)
    slab = bed.difference(pavement, grid_size=1e-6)
    return {"tram rail": rail, "tram flangeway": flangeway, "tram slab": slab}


def project_rail_heads(meshes, junction, heads):
    mesh = junction.mesh
    parent = mesh.vertices[mesh.triangles]
    triangles = shapely.polygons(parent[:, :, :2])
    rail, target = shapely.STRtree(triangles).query(heads, predicate="intersects")
    cells = shapely.intersection(heads[rail], triangles[target], grid_size=1e-6)
    parts, owners = shapely.get_parts(cells, return_index=True)
    valid = (shapely.get_type_id(parts) == 3) & (shapely.area(parts) > 1e-10)
    if not valid.any():
        return
    xy, faces = project_triangles(parts[valid], parent[target[owners[valid]]])
    xy[:, 2] += RAIL_HEAD_RISE_M
    meshes.add("rail head", xy, faces)


def draw_tram_approaches(meshes, routes, junctions, embedded):
    # An approach shares the street surface. Preserve its switched heads and
    # wheel grooves, even when they diverge inside the bridge paving.
    occupied = shapely.union_all(
        [embedded[name] for name in TRAM_SURFACE_OFFSETS if name in embedded],
        grid_size=1e-6,
    )
    approaches = []
    by_span = {}
    for crossing, course in routes:
        by_span.setdefault(id(crossing.span), []).append((crossing, course))
    for group in by_span.values():
        crossing = group[0][0]
        heads = rail_head_footprints(group)
        # Beyond the tie-in the fitted street curve owns the rail alignment.
        parts = shapely.get_parts(shapely.difference(heads, occupied, grid_size=1e-6))
        approaches.extend(parts[shapely.intersects(parts, crossing.footprint)])
    index = shapely.STRtree(approaches)
    for junction in junctions:
        selected = index.query(junction.footprint, predicate="intersects")
        if len(selected):
            surface = shapely.union_all(index.geometries[selected], grid_size=1e-6)
            project_rail_heads(meshes, junction, shapely.get_parts(surface))
