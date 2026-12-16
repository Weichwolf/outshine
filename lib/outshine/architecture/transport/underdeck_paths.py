"""Fit a mapped lower path and its stair landing under a fixed bridge deck."""

from dataclasses import dataclass, replace
from functools import partial

import numpy as np
import shapely
from shapely.geometry import LineString, Point
from shapely.ops import substring

from outshine.architecture.transport.bridge_passages import (
    CLEARANCE_M,
    PROFILE_REACH_M,
    Passage,
    PassageRoute,
    StairContact,
    floor_mesh,
    solve_profiles,
)
from outshine.architecture.transport.bridges import (
    SOFFIT_EDGE_MARGIN,
    STAIR_SOFFIT_THICKNESS,
    cap_mesh,
)
from outshine.architecture.transport.passage_pavement import sample_profile
from outshine.contracts import Mesh
from outshine.geometry.polygons import occupied_in
from outshine.geometry.route_sections import route_sections
from outshine.terrain.ground_surface import at_grade_width, path_material


@dataclass(frozen=True)
class UnderdeckPath:
    path: Passage
    elevations: tuple
    recess: shapely.Geometry


def walkable_paths(features, domain):
    paths = {}
    for name, geometry, tags in features:
        if name != "transportation" or tags.get("class") != "path":
            continue
        mode = tags.get("subclass")
        foot = tags.get("foot")
        if mode not in {"cycleway", "footway", "path", "pedestrian"} or foot in {
            "no",
            "private",
        }:
            continue
        if tags.get("access") in {"no", "private"} or (
            mode == "cycleway" and foot not in {"yes", "designated", "permissive"}
        ):
            continue
        width = at_grade_width(tags)
        if width is None or not geometry.intersects(domain):
            continue
        for line in shapely.get_parts(geometry):
            if line.geom_type == "LineString" and domain.intersects(line):
                key = shapely.normalize(line).wkb
                paths[key] = (line, width, path_material(tags))
    return tuple(paths.values())


def covering_sections(panels):
    return np.flatnonzero(np.r_[panels, False] | np.r_[False, panels])


def ground_end_offsets(profile, station, covered):
    first, last = station[covered[[0, -1]]]
    shape = (len(station), -1)
    end_offsets = profile.offsets.reshape(shape)[[0, -1]]
    weights = np.zeros((len(station), 2))
    weights[:, 0] = np.clip((first - station) / first, 0, 1)
    weights[:, 1] = np.clip((station - last) / (station[-1] - last), 0, 1)
    return replace(
        profile, offsets=((weights**2 * (3 - 2 * weights)) @ end_offsets).ravel()
    )


def fit_underdeck_path(path, width, material, ports, crossing, ground, domain, blocked):
    layout = route_sections(path, width, spread_miters=True)
    if layout is None:
        return None
    station, sections, cells, footprint = layout
    roof = crossing.footprint
    if not domain.covers(footprint) or occupied_in(footprint, blocked).area > 1e-5:
        return None
    cover = covering_sections(shapely.area(shapely.intersection(cells, roof)) > 1e-8)
    if len(cover) < 2 or cover[0] == 0 or cover[-1] == len(station) - 1:
        return None
    contacts = []
    pad = footprint.buffer(2e-6)
    for port in ports:
        edge = LineString(port.edge)
        nodes = covering_sections(shapely.intersects(cells, edge.buffer(2e-6)))
        if not len(nodes) or not pad.covers(edge):
            return None
        contacts.append(StairContact(None, nodes, None, edge))
    level = np.unique(np.concatenate([cover, *(c.sections for c in contacts)]))
    if level[0] == 0 or level[-1] == len(station) - 1:
        return None
    ceilings, clearance = (), ()
    if crossing.steps is None and crossing.span.crown is None:
        under_roof = roof.intersection(footprint)
        vertices, faces = cap_mesh(under_roof, crossing.span.height)
        vertices[:, 2] -= STAIR_SOFFIT_THICKNESS
        clearance = ((Mesh(vertices, faces), under_roof, CLEARANCE_M + 0.002),)
    else:
        ceiling = (
            crossing.span.height(sections[cover]).min(axis=1)
            - STAIR_SOFFIT_THICKNESS
            - CLEARANCE_M
            - 0.002
        )
        ceilings = ((0, cover, ceiling),)
    route = PassageRoute(
        path,
        station,
        sections,
        footprint,
        ceilings,
        np.full(len(station), -np.inf),
        material,
        tuple(contacts),
        clearance_ceilings=clearance,
    )
    sample = ground_end_offsets(sample_profile(route, ground), station, level)
    solution = solve_profiles(
        (route,), (sample,), (crossing,), (0.0,), fixed_decks=True
    )
    if solution is None:
        return None
    (heights,), _ = solution
    recess = footprint.buffer(SOFFIT_EDGE_MARGIN, join_style="mitre")
    return UnderdeckPath(
        floor_mesh(route, heights, sample),
        tuple(float(heights[c.sections[0]]) for c in contacts),
        recess,
    )


def matching_lower_path(paths, port):
    point = Point(port.point)
    matches = [row for row in paths if row[0].distance(point) < row[1] / 2]
    return matches[0] if len(matches) == 1 else None


def plan_underdeck_path(route, ports, crossing, ground, domain, blocked, water):
    if crossing.thickness <= STAIR_SOFFIT_THICKNESS:
        return None
    point = Point(ports[0].point)
    line, width, material = route
    axis = line.interpolate(line.project(point))
    nearby = crossing.footprint.buffer(width / 2, quad_segs=2)
    covered = [
        part
        for part in shapely.get_parts(line.intersection(nearby))
        if part.geom_type == "LineString" and part.distance(axis) < 1e-6
    ]
    if len(covered) != 1:
        return None
    ends = shapely.get_point(covered[0], (0, -1))
    start, stop = np.sort(shapely.line_locate_point(line, ends))
    bank = partial(occupied_in, occupied=blocked, extra=(water,))
    for reach in (12.0, 24.0, 36.0, 50.0, PROFILE_REACH_M):
        path = substring(line, max(0, start - reach), min(line.length, stop + reach))
        fit = fit_underdeck_path(
            path, width, material, ports, crossing, ground, domain, bank
        )
        if fit is not None and not crossing.footprint.intersection(
            fit.recess
        ).intersects(water):
            return fit
    return None


def join_underdeck_stairs(lower, stairs):
    passage = lower.path
    occupied = shapely.union_all([stair.footprint for stair in stairs])
    footprint = passage.footprint.difference(occupied, grid_size=1e-6)
    if footprint.geom_type != "Polygon":
        return None
    edges = footprint.boundary.intersection(occupied.boundary, grid_size=1e-6)
    edge_margin = edges.buffer(2e-6)
    for stair, height in zip(stairs, lower.elevations, strict=True):
        if not edge_margin.covers(LineString(stair.ports[0].edge)):
            return None
        cuts = shapely.intersection(stair.treads, passage.footprint)
        if np.any((shapely.area(cuts) > 1e-6) & (abs(stair.heights - height) > 2e-6)):
            return None
    return replace(
        passage, route=replace(passage.route, footprint=footprint), joined_edge=edges
    )
