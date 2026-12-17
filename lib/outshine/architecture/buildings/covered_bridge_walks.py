"""Resolve a mapped footway between buildings and a higher bridge outline."""

from collections import defaultdict
from dataclasses import dataclass, replace
from functools import cache

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.buildings.building_passages import BuildingPassage, WalkCover
from outshine.architecture.transport.bridge_passages import (
    CLEARANCE_M,
    PROFILE_REACH_M,
    Passage,
    PassageRoute,
    floor_mesh,
    solve_profiles,
)
from outshine.architecture.transport.passage_pavement import sample_profile
from outshine.architecture.transport.road_grade_contacts import (
    pavement_edge_profile,
    surface_index,
)
from outshine.architecture.transport.route_class import route_directions, route_storey
from outshine.geometry.route_sections import route_sections
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PASSAGE_WIDTH_M,
    at_grade_width,
    path_material,
)

ROOF_DEPTH_M = 0.45


@dataclass(frozen=True)
class CoveredBridgeWalk:
    floor: Passage
    openings: tuple[tuple[shapely.Polygon, BuildingPassage], ...]
    replaced: tuple[int, ...]
    layer: int


def walking_routes(transport):
    banks = defaultdict(dict)
    bridges = []
    for geometry, tags in transport:
        if tags.get("class") != "path" or tags.get("subclass") not in {
            "footway",
            "path",
            "pedestrian",
        }:
            continue
        if any(route_storey(tags)):
            continue
        if tags.get("foot") in {"no", "private"} or tags.get("access") in {
            "no",
            "private",
        }:
            continue
        for line in shapely.get_parts(geometry):
            if line.geom_type != "LineString" or line.is_empty:
                continue
            if tags.get("brunnel") == "bridge":
                bridges.append((id(geometry), line, tags))
            elif at_grade_width(tags):
                for point in (line.coords[0], line.coords[-1]):
                    banks[point][shapely.normalize(line)] = line
    return banks, bridges


def _bank_spans(banks, bridges):
    """Join cartographic splits between banks without choosing a turn at a fork."""
    incident = defaultdict(list)
    for i, (_, leg, tags) in enumerate(bridges):
        for end in (leg.coords[0], leg.coords[-1]):
            incident[tags.get("layer", 1), end].append(i)
    used = set()
    for i, (key, leg, tags) in enumerate(bridges):
        if i in used:
            continue
        a, b = leg.coords[0], leg.coords[-1]
        if not banks[a] and not banks[b]:
            continue
        reverse = not banks[a]
        if reverse:
            a, b = b, a
            leg = leg.reverse()
        if len(banks[a]) != 1:
            continue
        points = list(leg.coords)
        keys = {key}
        used.add(i)
        while not banks[b]:
            neighbors = incident[tags.get("layer", 1), b]
            if len(neighbors) != 2:
                break
            j = neighbors[0] if neighbors[1] == i else neighbors[1]
            next_key, part, props = bridges[j]
            backward = part.coords[-1] == b
            if (
                j in used
                or props | {"id": None} != tags | {"id": None}
                or (backward != reverse and len(route_directions(tags)) == 1)
            ):
                break
            used.add(j)
            keys.add(next_key)
            if backward:
                part = part.reverse()
            points.extend(part.coords[1:])
            i, b = j, points[-1]
        if a != b and len(banks[b]) == 1:
            if reverse:
                points.reverse()
            yield keys, shapely.LineString(points), tags


def approach_tail(end, banks, additions, buildings):
    tail = [end]
    replaced = set()
    seen = set()
    while True:
        available = {
            identity: (None, line) for identity, line in banks[end].items()
        } | additions.get(end, {})
        for identity in seen:
            available.pop(identity, None)
        if len(available) != 1:
            return None
        ((identity, (key, leg)),) = available.items()
        seen.add(identity)
        if key is not None:
            replaced.add(key)
        if leg.coords[-1] == end:
            leg = shapely.reverse(leg)
        tail.extend(list(leg.coords)[1:])
        end = tail[-1]
        if not buildings.query(shapely.Point(end), "within").size:
            return shapely.LineString(tail), replaced


def walkway_chain(axis, tails, reach):
    first, last = (substring(tail, 0, min(reach, tail.length)) for tail in tails)
    return shapely.LineString(
        [*reversed(first.coords), *axis.coords[1:], *last.coords[1:]]
    )


def covered_openings(floor, buildings, roofs, tags, width):
    panels = floor.surface.mesh.vertices[floor.surface.mesh.triangles]
    areas = shapely.polygons(panels[..., :2])
    index = shapely.STRtree(areas)
    result = []
    for footprint in buildings.geometries[
        buildings.query(floor.footprint, "intersects")
    ]:
        cut = footprint.intersection(floor.footprint)
        if cut.area <= 1e-5:
            continue
        faces = index.query(footprint, "intersects")
        points = shapely.get_coordinates(shapely.intersection(areas[faces], footprint))
        heights = floor.surface.partition_heights(points)
        if (
            not len(heights)
            or not np.isfinite(heights).all()
            or heights.max() >= roofs[footprint]
        ):
            return ()
        result.append(
            (
                footprint,
                BuildingPassage(
                    floor.route.line,
                    floor.footprint,
                    tags,
                    float(heights.min()),
                    float(heights.max()) + CLEARANCE_M,
                    vault=False,
                    cover=WalkCover(cut, floor.surface, width),
                ),
            )
        )
    return tuple(result)


def _clear_stairs(path, width, stairs):
    """Keep every mapped bend. Move only legs with a blocked walking strip."""
    if not stairs or not path.is_simple:
        return path
    points = [path.coords[0]]
    half = width / 2
    for leg in shapely.get_segments(path):
        if not leg.length:
            continue
        start, end = np.asarray(leg.coords)
        along = (end - start) / leg.length
        across = along[::-1] * [-1, 1]
        obstacles = [
            stair.footprint
            for stair in stairs
            if leg.distance(stair.footprint) < PASSAGE_WIDTH_M / 2
        ]
        if obstacles:
            offsets = shapely.get_coordinates(obstacles) - start
            lo, hi = np.min(offsets @ along), np.max(offsets @ along)
            left, right = np.min(offsets @ across), np.max(offsets @ across)
            # Leave stair crossings and ports at a bend to the connection planner.
            if (left > 0 or right < 0) and min(lo, leg.length - hi) >= 4 * width:
                margin = half + 10 * CONTACT_TOLERANCE_M
                shift = left - margin if left > 0 else right + margin
                for x, y in (
                    (lo - 4 * width, 0),
                    (lo - half, shift),
                    (hi + half, shift),
                    (hi + 4 * width, 0),
                ):
                    if 0 < x < leg.length:
                        points.append(start + x * along + y * across)
        points.append(end)
    candidate = shapely.LineString(points)
    if not candidate.is_simple or any(
        candidate.distance(stair.footprint)
        < min(half, path.distance(stair.footprint)) - CONTACT_TOLERANCE_M
        for stair in stairs
    ):
        return path
    return candidate


def _walk_candidates(axis, tails, reaches, width, stairs):
    for reach in dict.fromkeys(reaches):
        original = walkway_chain(axis, tails, reach)
        shifted = _clear_stairs(original, width, stairs)
        if shifted != original:
            yield original, shifted
        yield original, original


def covered_bridge_walks(transport, roofs, extent, terrain, *, stairs=(), water=None):
    if not roofs:
        return
    bank, bridges = walking_routes(transport)
    outlines = [
        (geometry, tags.get("layer", 1))
        for geometry, tags in transport
        if tags.get("class") == "bridge" and geometry.geom_type.endswith("Polygon")
    ]
    if not outlines or not bridges:
        return
    buildings = shapely.STRtree(list(roofs))
    deck_index = shapely.STRtree([geometry for geometry, _ in outlines])
    ground = cache(terrain)
    reserved = shapely.Polygon()
    for keys, axis, tags in _bank_spans(bank, bridges):
        if not extent.covers(axis):
            continue
        upper = [
            outlines[i][0]
            for i in deck_index.query(axis, "covered_by")
            if outlines[i][1] > tags.get("layer", 1)
        ]
        if len(upper) != 1 or not any(
            axis.intersection(g).length > axis.length / 2
            for g in buildings.geometries[buildings.query(axis, "intersects")]
        ):
            continue
        continuations = defaultdict(dict)
        for related_key, related, properties in bridges:
            if (
                axis.covers(related)
                or properties.get("layer", 1) != tags.get("layer", 1)
                or not upper[0].covers(related)
            ):
                continue
            for end in (related.coords[0], related.coords[-1]):
                continuations[end][shapely.normalize(related)] = related_key, related
        approaches = [
            approach_tail(end, bank, continuations, buildings)
            for end in (axis.coords[0], axis.coords[-1])
        ]
        if any(approach is None for approach in approaches):
            continue
        tails, other_keys = zip(*approaches, strict=True)
        local_tags = tags | {"brunnel": None, "layer": 0}
        width = at_grade_width(local_tags)
        last_reach = max(tail.length for tail in tails)
        reaches = (12.0, 24.0, 40.0, PROFILE_REACH_M, last_reach)
        for original, path in _walk_candidates(axis, tails, reaches, width, stairs):
            if buildings.query(shapely.get_point(path, [0, -1]), "intersects").size:
                continue
            layout = route_sections(path, width, spread_miters=True)
            if layout is None:
                continue
            station, sections, _, footprint = layout
            if not extent.covers(footprint) or reserved.intersects(footprint):
                continue
            if (
                water is not None
                and path != original
                and footprint.intersects(water)
                and footprint.difference(original.buffer(width / 2)).intersects(water)
            ):
                continue
            route = PassageRoute(
                path,
                station,
                sections,
                footprint,
                (),
                np.full(len(station), -np.inf),
                path_material(local_tags),
                (),
            )
            prior = sample_profile(route, ground())
            fit = solve_profiles((route,), (prior,), (), ())
            if fit is None:
                continue
            floor = floor_mesh(route, fit[0][0], prior)
            openings = covered_openings(floor, buildings, roofs, local_tags, width)
            if openings:
                yield CoveredBridgeWalk(
                    floor,
                    openings,
                    tuple(
                        sorted({*keys, id(upper[0]), *other_keys[0], *other_keys[1]})
                    ),
                    tags.get("layer", 1),
                )
                reserved = reserved.union(footprint)
                break


def seat_bridge_walks(walks, ground, forms, junctions, *, adjustable_roofs=()):
    """Tie covered floors to the final bank sections and move openings with them."""
    roofs = {form.polygon: form.top for form in forms if form.passages}
    revised = []
    replacements = {}
    for walk in walks:
        route = walk.floor.route
        profiles = []
        for section in route.sections[[0, -1]]:
            edge = shapely.LineString(section)
            patch = next((j.mesh for j in junctions if j.footprint.covers(edge)), None)
            profiles.append(
                None
                if patch is None
                else pavement_edge_profile(patch, surface_index(patch), edge)
            )
        if not any(profiles):
            revised.append(walk)
            continue
        prior = sample_profile(route, ground(), edge_profiles=profiles)
        fit = solve_profiles((route,), (prior,), (), ())
        if fit is not None and all(p in roofs for p, _ in walk.openings):
            floor = floor_mesh(route, fit[0][0], prior)
            buildings = shapely.STRtree([p for p, _ in walk.openings])
            item = walk.openings[0][1]
            openings = covered_openings(
                floor, buildings, roofs, item.properties, item.cover.width_m
            )
            if len(openings) == len(walk.openings) and all(
                a.crown_m + ROOF_DEPTH_M <= roofs[p]
                or (p in adjustable_roofs and a.crown_m <= roofs[p])
                for p, a in openings
            ):
                by_polygon = dict(openings)
                replacements.update((id(a), by_polygon[p]) for p, a in walk.openings)
                walk = replace(walk, floor=floor, openings=openings)
        revised.append(walk)
    return tuple(revised), replacements
