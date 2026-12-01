"""Resolve mapped station footways whose terminal stairs prove an upper level."""

from collections import defaultdict
from dataclasses import replace

import numpy as np
import shapely

from outshine.terrain.ground_surface import polygons
from outshine.architecture.transport.bridge_passages import route_sections
from outshine.architecture.transport.pedestrian_overpasses import (
    DECK_DEPTH_M,
    WIDTH_M,
    PedestrianOverpass,
    _source_paths,
)
from outshine.architecture.transport.route_graph import NON_PUBLIC
from outshine.architecture.transport.stair_branches import StairApron
from outshine.architecture.transport.stairs import fit_stairway_with_rest
from outshine.architecture.transport.viaducts import LOWER_CLEARANCE

from .station_walks import (
    JOIN_RUN_M,
    MAXIMUM_FLIGHT_RISERS,
    PLAN_TOLERANCE_M2,
    fit_platform_flight,
)

CONCOURSE_WIDTH_M = 3.6


def _walks(features):
    walks = set()
    for layer, shape, tags in features:
        if (
            layer != "transportation"
            or tags.get("class") != "path"
            or tags.get("subclass") not in {"footway", "pedestrian", "path"}
            or tags.get("brunnel")
            or tags.get("layer")
            or tags.get("level")
            or tags.get("indoor")
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or not shape.geom_type.endswith("LineString")
        ):
            continue
        for part in shapely.get_parts(shapely.set_precision(shape, 1e-6)):
            if not part.is_empty and part.is_simple and not part.is_ring:
                walks.add(shapely.normalize(part))
    return sorted(walks, key=lambda path: path.wkb)


def _endpoints(paths):
    links = defaultdict(list)
    for path in paths:
        links[path.coords[0]].append(path)
        links[path.coords[-1]].append(path)
    return links


def _components(paths):
    ends = _endpoints(paths)
    seen = set()
    for seed in paths:
        if seed in seen:
            continue
        pending, component = [seed], []
        while pending:
            path = pending.pop()
            if path in seen:
                continue
            seen.add(path)
            component.append(path)
            pending.extend((*ends[path.coords[0]], *ends[path.coords[-1]]))
        yield component


def _ground_flight(path, top, ground, material, depth):
    point = np.asarray(path.coords[0]).reshape(1, 2)
    bottom = float(ground(point)[0])
    return (
        fit_stairway_with_rest(
            path,
            WIDTH_M,
            bottom,
            top,
            material,
            rest_depth=depth,
            max_risers=MAXIMUM_FLIGHT_RISERS,
        )
        if top - bottom > 0.10
        else None
    )


def _ground_apron(stair):
    port = stair.ports[0]
    direction = stair.sections[1].mean(axis=0) - port.point
    direction /= np.linalg.norm(direction)
    footprint = shapely.set_precision(
        shapely.Polygon(np.r_[port.edge, port.edge[::-1] - JOIN_RUN_M * direction]),
        1e-6,
    )
    return StairApron(
        footprint,
        shapely.LineString(port.edge),
        port.elevation,
        JOIN_RUN_M,
        stair.material,
    )


def _joined_floor(paths, ends, contacts):
    parts = []
    for path in paths:
        guide = route_sections(path, CONCOURSE_WIDTH_M, spread_miters=True)
        if guide is None:
            return None
        _, sections, _, _ = guide
        for index in (0, -1):
            point = path.coords[index]
            if point in contacts:
                edge = contacts[point]
                side = sections[index, 0] - np.asarray(point)
                sections[index] = edge if (edge[0] - edge[1]) @ side > 0 else edge[::-1]
        shape = shapely.Polygon(np.r_[sections[:, 0], sections[::-1, 1]])
        if not shape.is_valid or shape.is_empty:
            return None
        parts.append(shape)
    parts.extend(
        shapely.Point(point).buffer(CONCOURSE_WIDTH_M / 2, quad_segs=3)
        for point, paths_at_point in ends.items()
        if len(paths_at_point) > 1
    )
    footprint = shapely.union_all(parts, grid_size=1e-6)
    return footprint if footprint.geom_type == "Polygon" else None


def _fit_concourse(
    paths,
    mapped_steps,
    lower_paths,
    platforms,
    roof,
    hall,
    rails,
    blocked,
    ground,
):
    ends = _endpoints(paths)
    terminals = [point for point, ways in ends.items() if len(ways) == 1]
    if not terminals or any(
        len(mapped_steps.get(point, ())) != 1 for point in terminals
    ):
        return None
    top = hall.ceiling + DECK_DEPTH_M
    reserved = shapely.union_all([rails, blocked], grid_size=1e-6)
    fitted, contacts, flights, used_platforms = [], {}, [], set()
    aprons, entrances = [], []
    platforms = list(platforms)
    for point in terminals:
        path = shapely.reverse(next(iter(mapped_steps[point].values())))
        toe = shapely.Point(path.coords[0])
        material = "paving"
        if any(p.footprint.dwithin(toe, WIDTH_M / 2) for p in platforms):
            fit = fit_platform_flight(path, platforms, top, material, reserved, rails)
            if fit is None:
                return None
            stair, index, platform = fit
            platforms[index] = platform
            used_platforms.add(index)
        else:
            onward = [
                walk
                for walk in lower_paths.get(path.coords[0], ())
                if not roof.covers(walk)
            ]
            if len(onward) != 1:
                return None
            opening = (
                onward[0]
                .buffer(WIDTH_M / 2, cap_style="flat")
                .intersection(roof.buffer(0.05))
            )
            if not opening.is_empty and (
                opening.intersection(reserved).area > PLAN_TOLERANCE_M2
                or hall.ceiling - ground(shapely.get_coordinates(opening)).max()
                < LOWER_CLEARANCE["path"]
            ):
                return None
            stair = _ground_flight(path, top, ground, material, JOIN_RUN_M)
            if (
                stair is None
                or stair.footprint.intersection(reserved).area > PLAN_TOLERANCE_M2
            ):
                return None
            apron = _ground_apron(stair)
            if apron.footprint.intersection(reserved).area > PLAN_TOLERANCE_M2:
                return None
            reserved = reserved.union(apron.footprint, grid_size=1e-6)
            aprons.append(apron)
            entrances.append(opening)
        fitted.append(stair)
        contacts[point] = stair.ports[-1].edge
        flights.append(shapely.normalize(path))
        reserved = shapely.union_all([reserved, stair.footprint], grid_size=1e-6)
    if len(used_platforms) < 2 or not aprons:
        return None
    footprint = _joined_floor(paths, ends, contacts)
    if (
        footprint is None
        or not roof.buffer(2e-6).covers(footprint)
        or footprint.intersection(blocked).area > PLAN_TOLERANCE_M2
        or any(
            footprint.intersection(s.footprint).area > PLAN_TOLERANCE_M2 for s in fitted
        )
        or any(
            shapely.LineString(edge).difference(footprint.boundary.buffer(2e-6)).length
            > 1e-5
            for edge in contacts.values()
        )
    ):
        return None
    wells = shapely.union_all([walk.footprint for walk in fitted], grid_size=1e-6)
    openings = shapely.union_all(
        [hall.openings, wells, *entrances, *(apron.footprint for apron in aprons)],
        grid_size=1e-6,
    )
    clear = shapely.union_all(
        list(polygons(roof.intersection(openings, grid_size=1e-6)))
    )
    deck = PedestrianOverpass(
        footprint,
        top,
        1,
        "paving",
        shapely.MultiLineString(paths),
        tuple(flights),
        tuple(fitted),
        rails,
        (),
    )
    return (
        deck,
        replace(
            hall,
            openings=openings,
            roof=clear,
            concourse=footprint,
            stairwells=wells,
            upper_ceiling=top + LOWER_CLEARANCE["path"],
        ),
        platforms,
        aprons,
    )


def plan_station_concourses(
    features, extent, platforms, halls, formations, structures, reserved, ground
):
    if (
        len(platforms) < 2
        or not formations
        or not any(h.approach_space is not None for h in halls.values())
    ):
        return (), platforms, ()
    walks = _walks(features)
    ends = _endpoints(walks)
    _, steps = _source_paths(features, extent)
    rails = shapely.union_all([bed.footprint for bed in formations], grid_size=1e-6)
    axes = [
        axis
        for bed in formations
        for axis in bed.running_axes or (shapely.LineString(bed.centreline),)
    ]
    blocked = shapely.union_all(
        [*reserved, *(p for p in structures if p not in halls)], grid_size=1e-6
    )
    decks, aprons = [], []
    for roof, hall in halls.items():
        if hall.approach_space is None or hall.concourse is not None:
            continue
        interior = [path for path in walks if roof.buffer(2e-6).covers(path)]
        cells = shapely.node(shapely.MultiLineString(interior))
        for paths in _components(shapely.get_parts(cells)):
            network = shapely.MultiLineString(paths)
            if sum(axis.crosses(network) for axis in axes) < 2:
                continue
            fit = _fit_concourse(
                paths, steps, ends, platforms, roof, hall, rails, blocked, ground
            )
            if fit is not None and all(
                extent.covers(apron.footprint) for apron in fit[3]
            ):
                deck, halls[roof], platforms, landings = fit
                decks.append(deck)
                aprons.extend(landings)
                break
    return tuple(decks), tuple(platforms), tuple(aprons)
