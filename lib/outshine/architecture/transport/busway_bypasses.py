"""Consolidate parallel one-way bus approaches with their boarding access."""

from collections import defaultdict, deque

import shapely
from shapely.geometry import mapping, shape

from outshine.terrain.ground_surface import BUS_LANE_WIDTH_M, at_grade_width, route_area

from .access_selection import (
    AccessOmission,
    building_index,
    line_vertices,
    tile_cell_metres,
)
from .rail_parameters import BALLAST_WIDTH
from .route_graph import NON_PUBLIC, ROADS, _attributes

SURFACE_STREET = ("land", 0, "", "", False)
STREETS = frozenset({"primary", "secondary", "tertiary", "minor"})
MAXIMUM_APPROACH_PARTS = 16
MAXIMUM_LOCAL_VERTICES = 128
GEOMETRY_TOLERANCE = 1e-6
BUS_RESTRICTIONS = frozenset(
    {
        "maxheight",
        "maxwidth",
        "maxlength",
        "maxweight",
        "access:conditional",
        "bus:conditional",
        "psv:conditional",
        "motor_vehicle:conditional",
    }
)


def _one_way_rows(features):
    busways, streets = {}, {}
    for index, row in enumerate(features):
        tags = row["properties"]
        kind = tags.get("class")
        if not row.get("id") or row["geometry"]["type"] != "LineString":
            continue
        if kind not in STREETS and kind != "busway":
            continue
        attributes = _attributes(tags)
        if attributes.domain != SURFACE_STREET or len(attributes.directions) != 1:
            continue
        if tags.get("bus") in NON_PUBLIC or tags.get("psv") in NON_PUBLIC:
            continue
        if tags.keys() & BUS_RESTRICTIONS:
            continue
        line = shape(row["geometry"])
        if not line.is_simple or line.is_ring or line.length == 0:
            continue
        if attributes.directions == (-1,):
            line = line.reverse()
        if kind == "busway" and attributes.public_modes <= {"bus"}:
            busways[index] = line
        elif (
            kind in STREETS
            and "motor" in attributes.public_modes
            and (width := at_grade_width(tags)) is not None
            and width >= BUS_LANE_WIDTH_M
        ):
            streets[index] = (line, width)
    return busways, streets


def _bus_courses(ways):
    starts, ends = defaultdict(list), defaultdict(list)
    for index, line in ways.items():
        starts[line.coords[0]].append(index)
        ends[line.coords[-1]].append(index)
    for first, line in ways.items():
        if line.coords[0] in ends or len(starts[line.coords[0]]) != 1:
            continue
        group = [first]
        points = list(line.coords)
        while len(group) <= MAXIMUM_APPROACH_PARTS:
            end = points[-1]
            if len(ends[end]) != 1:
                break
            if end not in starts:
                merged = shapely.LineString(points)
                if merged.is_simple and not merged.is_ring:
                    yield tuple(group), merged
                break
            if len(starts[end]) != 1:
                break
            (next_index,) = starts[end]
            group.append(next_index)
            points.extend(ways[next_index].coords[1:])


def _street_course(bus, available):
    outgoing, incoming = defaultdict(set), defaultdict(set)
    for index, line in available:
        for a, b in zip(line.coords[:-1], line.coords[1:], strict=True):
            outgoing[a].add((b, index))
            incoming[b].add(a)
        if len(outgoing) + len(incoming) > 2 * MAXIMUM_LOCAL_VERTICES:
            return None

    start, stop = bus.coords[0], bus.coords[-1]
    reaches_stop, pending = {stop}, deque([stop])
    while pending:
        fresh = incoming[pending.popleft()] - reaches_stop
        pending.extend(fresh)
        reaches_stop.update(fresh)
    if start not in reaches_stop:
        return None

    points, streets = [start], set()
    seen = {start}
    while points[-1] != stop:
        choices = [(end, i) for end, i in outgoing[points[-1]] if end in reaches_stop]
        if len(choices) != 1:
            return None
        ((end, owner),) = choices
        if end in seen:
            return None
        points.append(end)
        seen.add(end)
        streets.add(owner)
    return shapely.LineString(points), streets


def _boarding_platforms(bus, pavement, platforms, lane, blocked, features, owners):
    changed = {}
    for i in sorted(platforms.query(bus, "dwithin", distance=lane / 2 + 1)):
        platform = platforms.geometries[i]
        tags = features[owners[i]]["properties"]
        if (
            platform.geom_type != "Polygon"
            or not platform.is_valid
            or tags.get("layer", 0)
            or tags.get("brunnel")
        ):
            return None
        edge = pavement.boundary.intersection(platform.buffer(lane))
        if edge.length < 2 * lane:
            return None
        outline = platform.union(edge).convex_hull.difference(pavement)
        added = outline.difference(platform)
        if (
            outline.geom_type != "Polygon"
            or not outline.buffer(GEOMETRY_TOLERANCE).covers(platform)
            or not platform.buffer(lane + GEOMETRY_TOLERANCE).covers(added)
            or any(
                added.intersection(blocked.geometries[j]).area > GEOMETRY_TOLERANCE
                for j in blocked.query(added, "intersects")
            )
        ):
            return None
        changed[i] = outline
    return changed


def _blocks_other_traffic(platform, features, selected, cell_m):
    for i, row in enumerate(features):
        tags = row["properties"]
        if i in selected or tags.get("class") not in ROADS:
            continue
        if (width := at_grade_width(tags)) is None:
            continue
        geometry = shape(row["geometry"])
        reach = width / (2 * cell_m)
        if (
            geometry.dwithin(platform, reach)
            and platform.intersection(route_area(geometry, 2 * reach)).area
            > GEOMETRY_TOLERANCE
        ):
            return True
    return False


def select_busway_bypasses(data, tile):
    transport = data.get("transportation")
    if transport is None:
        return data, ()
    features, extent = transport["features"], transport["extent"]
    if not any(row["properties"].get("class") == "busway" for row in features):
        return data, ()
    busways, streets = _one_way_rows(features)
    if not busways or not streets:
        return data, ()

    cell_m = tile_cell_metres(tile, extent)
    lane = BUS_LANE_WIDTH_M / cell_m
    core = shapely.box(lane, lane, extent - lane, extent - lane)
    street_ids = tuple(streets)
    street_index = shapely.STRtree([streets[i][0] for i in street_ids])
    platform_ids = tuple(
        i
        for i, row in enumerate(features)
        if row["properties"].get("subclass") == "platform"
    )
    platforms = shapely.STRtree([shape(features[i]["geometry"]) for i in platform_ids])
    buildings = building_index(data, extent)
    water = data.get("water", {"features": (), "extent": extent})
    water_scale = extent / water["extent"]
    protected = shapely.STRtree(
        [
            *buildings.geometries,
            *(
                route_area(shape(row["geometry"]), BALLAST_WIDTH / cell_m)
                for row in features
                if row["properties"].get("class") in {"rail", "transit"}
            ),
            *shapely.transform(
                [shape(row["geometry"]) for row in water["features"]],
                lambda xy: xy * water_scale,
            ),
        ]
    )
    omitted, receivers, boarding, decisions = set(), set(), {}, []
    for group, bus in _bus_courses(busways):
        area = bus.buffer(lane / 2, cap_style="flat")
        if not core.covers(bus) or buildings.query(area, "intersects").size:
            continue
        nearby = street_index.query(bus, "dwithin", distance=4 * lane)
        corridor = bus.buffer(4 * lane)
        trial = _street_course(
            bus,
            (
                (street_ids[i], street_index.geometries[i])
                for i in nearby
                if corridor.covers(street_index.geometries[i])
            ),
        )
        if trial is None:
            continue
        street, owners = trial
        if (
            street.length > bus.length
            or not core.covers(street)
            or not street.buffer(4 * lane).covers(bus)
        ):
            continue
        interior = set(bus.coords[1:-1])
        if any(
            interior.intersection(line_vertices(row))
            for i, row in enumerate(features)
            if i not in group
        ):
            continue
        width = min(streets[i][1] for i in owners) / cell_m
        pavement = route_area(street, width)
        additions = _boarding_platforms(
            bus, pavement, platforms, lane, protected, features, platform_ids
        )
        if additions is None or any(platform_ids[i] in boarding for i in additions):
            continue
        extra_platform = shapely.union_all(
            [
                outline.difference(platforms.geometries[i])
                for i, outline in additions.items()
            ]
        )
        if not extra_platform.is_empty and (
            not core.covers(extra_platform)
            or _blocks_other_traffic(
                extra_platform, features, owners | set(group), cell_m
            )
        ):
            continue
        omitted.update(group)
        receivers.update(owners)
        boarding.update({platform_ids[i]: outline for i, outline in additions.items()})
        source_ids = tuple(sorted({features[i]["id"] for i in owners}))
        decisions.extend(
            AccessOmission(
                tile,
                features[i]["id"],
                tuple(line_vertices(features[i])),
                "bus approach shared with its one-way street",
                source_ids,
            )
            for i in group
        )

    if not omitted:
        return data, ()
    planned = []
    for i, row in enumerate(features):
        if i in omitted:
            continue
        if i in receivers:
            row = row | {"properties": row["properties"] | {"bus": "yes"}}
        if i in boarding:
            row = row | {"geometry": mapping(boarding[i])}
        planned.append(row)
    return data | {"transportation": transport | {"features": planned}}, tuple(
        decisions
    )
