"""Resolve a mapped footway between buildings and a higher bridge outline."""

from collections import defaultdict
from dataclasses import dataclass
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
    route_sections,
    solve_profiles,
)
from outshine.architecture.transport.passage_pavement import sample_profile
from outshine.terrain.ground_surface import at_grade_width, path_material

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


def covered_bridge_walks(transport, roofs, extent, terrain):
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
    for key, axis, tags in bridges:
        if not extent.covers(axis) or any(
            len(bank[end]) != 1 for end in (axis.coords[0], axis.coords[-1])
        ):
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
                related.equals(axis)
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
        for reach in (12.0, 24.0, 40.0, PROFILE_REACH_M, last_reach):
            path = walkway_chain(axis, tails, reach)
            if buildings.query(shapely.get_point(path, [0, -1]), "intersects").size:
                continue
            layout = route_sections(path, width, spread_miters=True)
            if layout is None:
                continue
            station, sections, _, footprint = layout
            if not extent.covers(footprint) or reserved.intersects(footprint):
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
                    tuple(sorted({key, id(upper[0]), *other_keys[0], *other_keys[1]})),
                    tags.get("layer", 1),
                )
                reserved = reserved.union(footprint)
                break
