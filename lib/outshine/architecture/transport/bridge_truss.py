"""Open steel side trusses for narrow, straight water crossings."""

import math
from itertools import pairwise

import numpy as np
import shapely
from shapely.affinity import affine_transform

from outshine.architecture.construction import default_surface
from outshine.architecture.transport.deck_grades import section_deck_edge
from outshine.architecture.transport.rail_parameters import BALLAST_WIDTH
from outshine.geometry.mesh_members import rectangular_member

LOWER_CHORD_M = 0.28
TRUSS_RIM_MARGIN_M = 0.04
FLOOR_BEAM_DEPTH_M = 0.28


def steel_member(meshes, start, end, transverse, size):
    surface = default_surface("bridge.steel_truss", "truss")
    rectangular_member(meshes, start, end, transverse, size, size, surface)


def longitudinal_edges(rim, along):
    return shapely.MultiLineString(
        [
            (start, end)
            for part in shapely.get_parts(rim)
            if part.geom_type == "LineString"
            for start, end in pairwise(np.asarray(part.coords))
            if abs((end - start) @ along) >= 0.8 * np.linalg.norm(end - start)
        ]
    )


def draw_box_sides(meshes, upper, lower, edges, material):
    for side in shapely.get_parts(shapely.line_merge(edges)):
        if side.geom_type != "LineString" or side.is_empty:
            continue
        xy = section_deck_edge(np.asarray(side.coords), upper.deck_grade)
        rim = np.column_stack((xy, upper.soffit(xy)))
        sole = np.column_stack((xy, lower.height(xy)))
        a = np.arange(len(xy) - 1)
        b = a + len(xy)
        faces = np.column_stack((a, b, a + 1, a + 1, b, b + 1))
        meshes.add(material, np.vstack((rim, sole)), faces.reshape(-1, 3))


def draw_open_truss(meshes, outline, span):
    width = outline.area / span.length
    if (
        not 35 <= span.length <= 100
        or not 6 <= width <= 18
        or span.length < 2.5 * width
    ):
        return False
    bays = math.ceil(span.length / 3.5)
    direction = span.direction
    lateral = np.array([-direction[1], direction[0]])
    stations = np.linspace(0.65, span.length - 0.65, bays + 1)
    centers = span.origin + stations[:, None] * direction
    border = (shapely.get_coordinates(outline) - span.origin) @ lateral
    outside = LOWER_CHORD_M / 2 + TRUSS_RIM_MARGIN_M
    sides = np.array([border.min() - outside, border.max() + outside])
    supports = centers[:, None, :] + sides[None, :, None] * lateral
    cuts = shapely.linestrings(supports)
    sections = shapely.intersection(outline, cuts)
    # Keep the deck over at least half of each cross-beam's span.
    if np.any(shapely.get_type_id(sections) != 1) or np.any(
        shapely.length(sections) < max(4, np.ptp(sides) / 2)
    ):
        return False
    floor = span.height(supports.reshape(-1, 2)).reshape(supports.shape[:2])
    beam = np.dstack((supports, floor - FLOOR_BEAM_DEPTH_M))
    for a, b in beam:
        steel_member(meshes, a, b, np.r_[direction, 0], FLOOR_BEAM_DEPTH_M)
    transverse = np.r_[lateral, 0]
    height = np.clip((span.length / bays) * 0.82, 2.7, 4.0)
    for seats, top in zip(beam.transpose(1, 0, 2), floor.T, strict=True):
        lower = np.c_[seats[:, :2], top + 0.19]
        upper = lower + [0, 0, height]
        for a, b in zip(seats, upper, strict=True):
            steel_member(meshes, a, b, transverse, 0.20)
        for i in range(bays):
            steel_member(meshes, lower[i], lower[i + 1], transverse, LOWER_CHORD_M)
            steel_member(meshes, upper[i], upper[i + 1], transverse, 0.26)
            if i < (bays + 1) // 2:
                steel_member(meshes, lower[i], upper[i + 1], transverse, 0.15)
            if i >= bays // 2 or i == 0:
                steel_member(meshes, upper[i], lower[i + 1], transverse, 0.15)
    return True


def _truss_portals(landings, first, last, offsets, chord):
    margin = chord / 2 + TRUSS_RIM_MARGIN_M
    for side in offsets:
        cut = shapely.box(first - margin, side - margin, last + margin, side + margin)
        passages = shapely.get_parts(cut.intersection(landings))
        yield tuple(
            (part.bounds[0] - margin, part.bounds[2] + margin)
            for part in passages
            if not part.is_empty
        )


def draw_through_truss(meshes, deck, bearings, extent, clearance, deck_depth, landings):
    frame = np.stack((deck.direction, deck.direction[::-1] * [-1, 1]))
    along, across = np.column_stack((frame, np.zeros(2)))
    transform = [*frame.ravel(), *(-frame @ deck.origin)]
    outline = affine_transform(deck.footprint, transform)
    landings = affine_transform(landings, transform)
    _, west, _, east = outline.bounds
    window = (
        None
        if extent is None
        else (shapely.get_coordinates(extent) - deck.origin) @ frame[0]
    )
    stations = np.unique(
        np.round([(point - deck.origin) @ frame[0] for point in bearings], 5)
    )
    for first, last in pairwise(stations):
        if window is not None and (last < window.min() or first > window.max()):
            continue
        span = last - first
        section = outline.intersection(shapely.box(first, west - 1, last, east + 1))
        if span < 2 or section.geom_type != "Polygon" or section.area <= 0:
            continue
        _, left, _, right = section.bounds
        panels = max(2, math.ceil(span / 5))
        chord = np.clip(span * 0.012, 0.22, 0.48)
        rim = chord / 2 + TRUSS_RIM_MARGIN_M
        offsets = np.array([left - rim, right + rim])
        portals = tuple(_truss_portals(landings, first, last, offsets, chord))
        stops = [
            x for side in portals for limits in side for x in limits if first < x < last
        ]
        nodes = np.unique(np.r_[np.linspace(first, last, panels + 1), stops])
        if window is not None:
            start = max(0, np.searchsorted(nodes, window.min()) - 1)
            stop = np.searchsorted(nodes, window.max(), side="right") + 1
            nodes = nodes[start:stop]
        xy = (
            deck.origin
            + nodes[:, None, None] * frame[0]
            + offsets[None, :, None] * frame[1]
        )
        level = deck.height(xy)
        low = np.dstack((xy, level - deck_depth + chord / 2))
        rise = clearance + chord + 0.15
        progress = (nodes - first) / span
        crown = 1 - abs(2 * progress - 1)
        high = np.dstack((xy, level + rise + min(0.05 * span, 2.0) * crown[:, None]))
        for i, fraction in enumerate(progress):
            steel_member(meshes, *low[i], along, chord)
            steel_member(meshes, *high[i], along, chord * 0.7)
            for side, openings in enumerate(portals):
                if not any(a < nodes[i] < b for a, b in openings):
                    steel_member(
                        meshes, low[i, side], high[i, side], across, chord * 0.75
                    )
                if i + 1 == len(nodes):
                    continue
                steel_member(meshes, low[i, side], low[i + 1, side], across, chord)
                steel_member(meshes, high[i, side], high[i + 1, side], across, chord)
                if not any(nodes[i] < b and nodes[i + 1] > a for a, b in openings):
                    a, b = (i, i + 1) if fraction < 0.5 else (i + 1, i)
                    steel_member(
                        meshes, high[a, side], low[b, side], across, chord * 0.55
                    )


def _stack_bays(length, spacing):
    bays = max(1, math.ceil(length / (1.4 * spacing)))
    return bays, length / bays


def truss_floor_recesses(outline, deck, extent, depth, *, spacing, bearings=()):
    bays, pitch = _stack_bays(deck.length, spacing)
    forward = deck.direction
    lateral = forward[::-1] * [-1, 1]
    reference = deck.footprint if deck.stack_footprint is None else deck.stack_footprint
    rim = (shapely.get_coordinates(reference) - deck.origin) @ lateral
    stringers = max(1, math.ceil(np.ptp(rim) / (3.0 * depth)))
    lateral_nodes = np.linspace(rim.min(), rim.max(), stringers + 1)
    bay_start, bay_stop = 0, bays
    if extent is not None:
        stations = (shapely.get_coordinates(extent) - deck.origin) @ forward
        bay_start = max(0, math.floor(stations.min() / pitch))
        bay_stop = min(bays, math.ceil(stations.max() / pitch))
    concrete = shapely.union_all(
        [deck.concrete_approach, *(span for _, span in deck.stayed_spans), *bearings]
    )
    allowed = outline.difference(concrete).buffer(-0.5 * depth, join_style="mitre")
    if allowed.is_empty or bay_start >= bay_stop or pitch <= 0.7 * depth:
        return shapely.Polygon()
    x = np.repeat(np.arange(bay_start, bay_stop) * pitch, stringers)
    y0 = np.tile(lateral_nodes[:-1] + 0.2 * depth, bay_stop - bay_start)
    y1 = np.tile(lateral_nodes[1:] - 0.2 * depth, bay_stop - bay_start)
    keep = y0 < y1
    cells = shapely.box(
        x[keep] + 0.35 * depth, y0[keep], x[keep] + pitch - 0.35 * depth, y1[keep]
    )
    slots = affine_transform(
        shapely.multipolygons(cells),
        [forward[0], lateral[0], forward[1], lateral[1], *deck.origin],
    )
    return allowed.intersection(slots)


def draw_double_deck_truss(meshes, outline, upper, extent, slab_depth, *, lower=None):
    separation = upper.stack_spacing
    bays, pitch = _stack_bays(upper.length, separation)
    lateral = upper.direction[::-1] * [-1, 1]
    transverse = np.r_[lateral, 0]
    first, last = 0, bays
    if extent is not None:
        window = (shapely.get_coordinates(extent) - upper.origin) @ upper.direction
        first = max(0, math.floor(window.min() / pitch) - 1)
        last = min(bays, math.ceil(window.max() / pitch) + 1)
    stations = np.clip(np.arange(first, last + 1) * pitch, 0.10, upper.length - 0.10)
    centers = upper.origin + stations[:, None] * upper.direction
    across = outline.area / upper.length * 3
    if lower is not None:
        separate = [
            shore.replaced_surface
            for shore in lower.shore_approaches
            if shore.replaced_surface is not None
        ]
        if separate:
            outline = outline.difference(shapely.union_all(separate))
    cuts = shapely.linestrings(
        centers[:, None, :] + np.array([-across, across])[None, :, None] * lateral
    )
    sections = shapely.intersection(outline, cuts)
    usable = (shapely.get_type_id(sections) == 1) & ~shapely.is_empty(sections)
    rail_space = (
        shapely.union_all(
            [
                track.axis.buffer(BALLAST_WIDTH / 2, cap_style="square")
                for track in lower.tracks
            ]
        )
        if lower is not None
        else shapely.Polygon()
    )
    for index in np.flatnonzero(usable[:-1] & usable[1:]):
        previous, following = sections[index : index + 2]
        for side in (-1, 1):
            a, b = (
                np.asarray(
                    max(
                        section.coords, key=lambda xy: side * (np.asarray(xy) @ lateral)
                    )
                )
                + side * 0.15 * lateral
                for section in (previous, following)
            )
            xy = np.stack((a, b))
            z = upper.height(xy) - slab_depth / 2
            top = np.c_[xy, z]
            bottom = np.c_[
                xy,
                z - separation
                if lower is None
                else lower.height(xy - side * 0.17 * lateral) - slab_depth / 2,
            ]
            if not rail_space.is_empty and rail_space.dwithin(
                shapely.LineString(xy), 0.25
            ):
                _clear_span_bay(meshes, top, bottom, side, transverse, rail_space)
                continue
            steel_member(meshes, top[0], top[1], transverse, 0.32)
            steel_member(meshes, bottom[0], bottom[1], transverse, 0.32)
            steel_member(meshes, bottom[0], top[0], transverse, 0.30)
            diagonal = (first + index) & 1
            steel_member(meshes, bottom[diagonal], top[1 - diagonal], transverse, 0.25)


def _clear_span_bay(meshes, top, bottom, side, transverse, rail_space):
    lateral = transverse[:2]
    along = lateral[::-1] * [1, -1]
    local = affine_transform(rail_space, [*along, *lateral, 0, 0])
    start, stop = sorted(top[:, :2] @ along)
    _, left, _, right = local.bounds
    occupied = local.intersection(shapely.box(start - 0.4, left, stop + 0.4, right))
    _, left, _, right = occupied.bounds
    outer = (right if side > 0 else left) + side * 0.4
    delta = np.maximum(0, (outer - top[:, :2] @ lateral) * side) * side
    shifts = delta[:, None] * transverse
    top_chord, bottom_chord = top + shifts, bottom + shifts
    steel_member(meshes, *top_chord, transverse, 0.52)
    steel_member(meshes, *bottom_chord, transverse, 0.52)
    for a, b, upper, lower, shift in zip(
        top, bottom, top_chord, bottom_chord, delta, strict=True
    ):
        steel_member(meshes, lower, upper, transverse, 0.44)
        if abs(shift) > 1e-3:
            steel_member(meshes, a, upper, np.r_[along, 0], 0.44)
            steel_member(meshes, b, lower, np.r_[along, 0], 0.44)


def _truss_between_towers(meshes, deck, outline, frame, stations, towers, clearance):
    first, last = stations
    length = last - first
    if length <= 0:
        return
    _, south, _, north = outline.bounds
    section = outline.intersection(shapely.box(first, south - 1, last, north + 1))
    if section.is_empty:
        return
    _, left, _, right = section.bounds
    half_width = (right - left) / 2
    if length < 2 * half_width:
        return
    bays = 2 * math.ceil(length / 22.0)
    nodes = np.linspace(first, last, bays + 1)
    chord = min(0.9, 0.07 * length / bays)
    lateral = np.array([left - chord, right + chord])
    xy = deck.origin + nodes[:, None, None] * frame[0] + lateral[:, None] * frame[1]
    pavement = deck.height(xy).max(axis=1)
    reach = np.linspace(-1, 1, bays + 1)
    mid_rise = max(clearance + chord / 2 + 0.15, length / 30)
    peak_rise = max(mid_rise, min(length / 9, 1.2 * half_width))
    top_z = pavement + mid_rise + (peak_rise - mid_rise) * reach**2
    if any(
        z + chord / 2 >= tower.top
        for z, tower in zip(top_z[[0, -1]], towers, strict=True)
    ):
        return
    top = np.dstack((xy, np.broadcast_to(top_z[:, None], xy.shape[:2])))
    bottom = np.dstack((xy, deck.height(xy) - 0.45))
    travel, across = np.column_stack((frame, np.zeros(2)))
    for i in range(bays + 1):
        steel_member(meshes, *bottom[i], travel, min(chord, 0.75))
        if i % 2 == 0:
            steel_member(meshes, *top[i], travel, chord)
        for side in range(2):
            steel_member(meshes, bottom[i, side], top[i, side], across, chord * 0.65)
            if i < bays:
                steel_member(meshes, top[i, side], top[i + 1, side], across, chord)
                steel_member(
                    meshes, bottom[i, side], bottom[i + 1, side], across, chord
                )
                a, b = (i, i + 1) if i < bays // 2 else (i + 1, i)
                steel_member(
                    meshes, top[a, side], bottom[b, side], across, chord * 0.66
                )
    for i, tower in zip((0, -1), towers, strict=True):
        legs = sorted(
            (np.asarray(leg.centroid.coords[0]) for leg in tower.legs),
            key=lambda point: point @ frame[1],
        )
        for node, leg in zip(top[i], legs, strict=True):
            steel_member(meshes, node, np.r_[leg, node[2]], travel, chord)


def draw_tower_truss(meshes, deck, towers, extent, clearance):
    if len(towers) < 2:
        return
    frame = np.stack((deck.direction, deck.direction[::-1] * [-1, 1]))
    transform = [*frame.ravel(), *(-frame @ deck.origin)]
    outline = affine_transform(deck.footprint, transform)
    anchors = [
        (
            (np.asarray(tower.outline.centroid.coords[0]) - deck.origin) @ frame[0],
            tower,
        )
        for tower in towers
    ]
    anchors.sort(key=lambda anchor: anchor[0])
    visible = (
        None
        if extent is None
        else (shapely.get_coordinates(extent) - deck.origin) @ frame[0]
    )
    for (first, west), (last, east) in pairwise(anchors):
        if visible is not None and (last < visible.min() or first > visible.max()):
            continue
        _truss_between_towers(
            meshes, deck, outline, frame, (first, last), (west, east), clearance
        )
