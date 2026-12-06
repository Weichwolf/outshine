"""Fit the ground end of a footway that shares a node with a carried path."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import LineString
from shapely.ops import substring

from outshine.architecture.transport.bridge_approach import APPROACH_REACH
from outshine.architecture.transport.bridge_passages import route_sections
from outshine.architecture.transport.deck_walk_links import (
    DeckWalkLink,
    fit_walk_surface,
)
from outshine.architecture.transport.stairs import Stairway, fit_stairway
from outshine.geometry.polygons import occupied_in
from outshine.terrain.ground_surface import (
    at_grade_width,
    boundary_contact,
    path_material,
)


@dataclass(frozen=True)
class FootwayConnection:
    links: tuple[DeckWalkLink, ...]
    mouth: shapely.Geometry
    stair: Stairway | None = None

    @property
    def footprint(self):
        areas = [link.footprint for link in self.links]
        if self.stair is not None:
            areas.append(self.stair.footprint)
        return shapely.union_all(areas)


def mapped_footways(features):
    paths = defaultdict(dict)
    for name, geometry, tags in features:
        if name != "transportation" or tags.get("subclass") != "footway":
            continue
        if tags.get("foot") in {"no", "private"} or tags.get("access") in {
            "no",
            "private",
        }:
            continue
        width = at_grade_width(tags)
        if width is None:
            continue
        steps = tags.get("wheelchair") not in {"yes", "designated"} and tags.get(
            "bicycle"
        ) not in {"yes", "designated"}
        for line in shapely.get_parts(geometry):
            if line.geom_type != "LineString" or line.is_empty:
                continue
            for guide in (line, shapely.reverse(line)):
                paths[guide.coords[0]][guide.wkb] = (
                    guide,
                    width,
                    path_material(tags),
                    steps,
                )
    return paths


def branch_footprint(line, width, path, domain, occupied):
    guide = substring(line, 0, min(line.length, APPROACH_REACH))
    scope = guide.envelope.buffer(width, quad_segs=1)
    obstacle = occupied_in(scope, occupied).difference(path.footprint)
    hits = shapely.line_locate_point(
        line, shapely.points(shapely.get_coordinates(guide.intersection(obstacle)))
    )
    stop = min(line.length, APPROACH_REACH, hits.min(initial=np.inf))
    for length in stop - np.arange(17) * (width / 12):
        if length < width:
            break
        layout = route_sections(substring(line, 0, length), width, spread_miters=True)
        if layout is None:
            continue
        _, sections, _, outline = layout
        area = outline.difference(path.footprint, grid_size=1e-6)
        if (
            area.geom_type != "Polygon"
            or not domain.covers(area)
            or occupied_in(area, occupied).difference(path.footprint).area > 1e-5
        ):
            continue
        start = boundary_contact(area, path.footprint.boundary)
        end = LineString(sections[-1])
        if start.length >= 0.95 * width and area.boundary.buffer(2e-6).covers(end):
            return area, start, end, length
    return None


def footway_link(area, source, material, ground, edges, *, stair_edge=None, breaks=()):
    fit = fit_walk_surface(area, ground, ground.lattice_origin, edges, breaks=breaks)
    if fit is None:
        return None
    mesh, ground_z = fit
    boundary = tuple(edge for edge, _ in edges)
    return DeckWalkLink(
        area,
        mesh,
        ground_z,
        material,
        LineString() if stair_edge is None else stair_edge,
        LineString(),
        boundary,
        source,
        None,
    )


def stair_footway(
    line, length, width, material, area, path, ground, mouth, end, breaks
):
    ramp_height = path.surface.partition_heights
    first = shapely.line_locate_point(
        line, shapely.points(shapely.get_coordinates(mouth))
    ).max()
    lower_z = float(np.mean(ramp_height(shapely.get_coordinates(mouth))))
    upper_z = float(np.mean(ground.heights(shapely.get_coordinates(end))))
    if not np.isfinite([lower_z, upper_z]).all():
        return None
    for bottom in first + width * np.array([0.25, 0.35, 0.45]):
        for top in length - width * np.array([0.4, 0.5, 0.6]):
            if top - bottom < width:
                continue
            flight = substring(line, bottom, top)
            stair = fit_stairway(
                flight,
                width,
                lambda xy: np.linspace(lower_z, upper_z, len(xy)),
                material,
            )
            if stair is None or stair.footprint.difference(area).area > 1e-5:
                continue
            pieces = shapely.get_parts(area.difference(stair.footprint, grid_size=1e-6))
            links = []
            for port, boundary, height, corners in zip(
                stair.ports,
                (mouth, end),
                (ramp_height, ground.heights),
                (breaks, ()),
                strict=True,
            ):
                edge = LineString(port.edge)
                contact = shapely.union_all([edge, boundary])
                matches = [
                    piece
                    for piece in pieces
                    if piece.geom_type == "Polygon"
                    and piece.boundary.buffer(2e-6).covers(contact)
                ]
                if len(matches) != 1:
                    break
                level = lambda xy, z=port.elevation: np.full(len(xy), z)
                link = footway_link(
                    matches[0],
                    line,
                    material,
                    ground,
                    ((boundary, height), (edge, level)),
                    stair_edge=edge,
                    breaks=corners,
                )
                if link is None:
                    break
                links.append(link)
            if len(links) == 2:
                return FootwayConnection(tuple(links), mouth, stair)
    return None


def fit_footway(line, width, material, allow_steps, path, ground, domain, occupied):
    layout = branch_footprint(line, width, path, domain, occupied)
    if layout is None:
        return None
    area, mouth, end, length = layout
    breaks = shapely.get_parts(shapely.intersection(path.breaks, area))
    breaks = breaks[shapely.get_type_id(breaks) == 1]
    link = footway_link(
        area,
        line,
        material,
        ground,
        ((mouth, path.surface.partition_heights), (end, ground.heights)),
        breaks=breaks,
    )
    if link is not None:
        return FootwayConnection((link,), mouth)
    if allow_steps:
        return stair_footway(
            line, length, width, material, area, path, ground, mouth, end, breaks
        )
    return None


def footway_connections(mapped, path, ground, domain, occupied):
    reserved = []

    def blocked_at(scope):
        return occupied_in(scope, occupied, reserved)

    for point in path.route.line.coords:
        choices = mapped.get(point, {})
        for key in sorted(choices):
            link = fit_footway(*choices[key], path, ground, domain, blocked_at)
            if link is not None:
                reserved.append(link.footprint)
                yield link
