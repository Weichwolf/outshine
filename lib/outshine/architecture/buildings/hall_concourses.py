"""Fit a covered concourse between a shared stair foot and an island outline."""

from dataclasses import dataclass, replace
from functools import cached_property

import numpy as np
import shapely

from outshine.architecture.transport.footway_joins import public_footway
from outshine.architecture.transport.platform_sources import platform_outlines
from outshine.architecture.transport.rail_parameters import PLATFORM_REACH_M
from outshine.geometry.polygons import polygons
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import path_width

from .building_passages import GROUND_CEILING_M, JOIN_TOLERANCE_M, BuildingPassage


@dataclass(frozen=True)
class HallConcourse:
    main: shapely.Polygon
    edge: shapely.Geometry
    elevation: float
    outline: shapely.Polygon
    source_way: int
    source_layer: int
    axis: shapely.LineString
    ceiling: float
    material: str = "paving"
    link: BuildingPassage | None = None
    walk_index: int | None = None

    @cached_property
    def footprint(self):
        if self.link is None:
            return self.main
        return self.main.union(self.link.corridor, grid_size=1e-6)

    @property
    def retaining_edge(self):
        return self.footprint.boundary.difference(self.edge, grid_size=1e-6)

    def walk_guides(self, start, finish):
        """Suggest the turn into the corridor from either direction."""
        if self.link:
            for point, target in ((start, finish), (finish, start)):
                if self.link.corridor.covers(shapely.Point(target)):
                    yield shapely.LineString([point, *self.link.route.coords])

    def heights(self, ground):
        return np.full(len(ground), self.elevation)


def _spines(transport, ports, layer, outline):
    # Require an actual walk from a stair, running beside the island and
    # connected to it by a mapped cross walk on the same pedestrian level.
    paths = [
        (line, path_width(tags))
        for geom, tags in transport
        if public_footway(tags)
        and tags.get("level") in (layer, str(layer))
        and tags.get("layer") in (None, layer)
        and not tags.get("brunnel")
        for line in shapely.get_parts(geom)
        if line.geom_type == "LineString" and not line.is_empty
    ]
    for line, width in paths:
        for port in ports:
            coords = np.asarray(line.coords)
            if np.linalg.norm(coords[-1] - port.point) < CONTACT_TOLERANCE_M:
                coords = coords[::-1]
            if np.linalg.norm(coords[0] - port.point) > CONTACT_TOLERANCE_M:
                continue
            if not outline.dwithin(shapely.Point(port.point), PLATFORM_REACH_M):
                continue
            for end in range(2, len(coords)):
                spine = shapely.LineString(coords[: end + 1])
                run = shapely.LineString(coords[1 : end + 1])
                if run.is_closed or not run.is_simple:
                    continue
                if not run.buffer(4 * width, cap_style="square").covers(outline):
                    continue
                if (
                    not outline.buffer(PLATFORM_REACH_M).covers(run)
                    or run.length < outline.length / 3
                ):
                    continue
                if any(
                    cross.intersects(outline) and cross.intersects(run)
                    for cross, _ in paths
                    if cross is not line
                ):
                    yield spine, width
                break


def _floor(ports, axis, width, outline):
    # Join both full stair edges, keeping the small longitudinal stagger
    # between the two bottom treads. Leave the remaining stair sides intact.
    a, b = (port.edge for port in ports)
    if np.linalg.norm(a[0] - b.mean(0)) < np.linalg.norm(a[1] - b.mean(0)):
        a = a[::-1]
    if np.linalg.norm(b[1] - a.mean(0)) < np.linalg.norm(b[0] - a.mean(0)):
        b = b[::-1]
    edge = shapely.LineString(np.vstack((a, b)))
    body = shapely.LineString(axis.coords[1:]).buffer(width / 2, cap_style="square")
    area = shapely.union_all([outline, body, edge]).convex_hull
    # Replace the hull chord at the stair with the exact tread boundaries.
    ring = shapely.get_coordinates(area)[:-1]
    for order in (ring, ring[::-1]):
        start = np.linalg.norm(order - a[0], axis=1).argmin()
        points = np.roll(order, -start, axis=0)
        if not np.array_equal(points[0], a[0]):
            continue
        finish = np.linalg.norm(points - b[1], axis=1).argmin()
        if not np.array_equal(points[finish], b[1]) or finish > 3:
            continue
        floor = shapely.Polygon(np.vstack((a, b, points[finish + 1 :])))
        if floor.is_valid and floor.covers(outline) and floor.covers(body):
            return shapely.set_precision(floor, 1e-6)


def opening_piers(polygon, opening):
    """Cut all passages at once so shared facades retain no narrow slivers."""
    piers = tuple(polygons(polygon.difference(opening)))
    if piers and all(not p.buffer(-JOIN_TOLERANCE_M / 2).is_empty for p in piers):
        return piers
    return ()


def hall_concourse(transport, form, hall, stairs, reserved):
    ports = [min(s.ports, key=lambda p: p.elevation) for s in stairs]
    level = ports[0].elevation
    if (
        ports[1].elevation != level
        or hall.crown_m - level < GROUND_CEILING_M
        or form.station is not None
    ):
        return None
    for geom, tags in transport:
        layer = tags.get("layer")
        if (
            tags.get("subclass") != "platform"
            or not isinstance(layer, int)
            or layer <= 0
            or not tags.get("id")
            or tags.get("brunnel")
            or tags.get("level") not in (None, layer, str(layer))
            or tags.get("access") in ("no", "private")
        ):
            continue
        for outline in platform_outlines(geom):
            if not form.polygon.contains(outline) or outline.interiors:
                continue
            if any(
                t.get("subclass") in {"rail", "light_rail", "subway", "tram"}
                and t.get("layer", 0) == layer
                and g.dwithin(outline, PLATFORM_REACH_M)
                for g, t in transport
            ):
                continue
            for spine, width in _spines(transport, ports, layer, outline):
                area = _floor(ports, spine, width, outline)
                if (
                    area is None
                    or not form.polygon.contains(area)
                    or reserved.intersects(area)
                ):
                    continue
                if any(
                    area.intersects(p.corridor) for p in form.passages if p is not hall
                ):
                    continue
                if any(area.intersection(s.footprint).area > 1e-8 for s in stairs):
                    continue
                edge = shapely.union_all([shapely.LineString(p.edge) for p in ports])
                corridor = hall.corridor.union(area, grid_size=1e-6)
                if corridor.geom_type != "Polygon" or corridor.interiors:
                    continue
                revised = replace(hall, corridor=corridor)
                passages = tuple(revised if p is hall else p for p in form.passages)
                opening = shapely.union_all([p.corridor for p in passages])
                piers = opening_piers(form.polygon, opening)
                if not piers:
                    continue
                return (
                    HallConcourse(
                        area,
                        edge,
                        level,
                        outline,
                        tags["id"],
                        layer,
                        spine,
                        hall.crown_m,
                    ),
                    revised,
                    replace(form, passages=passages, corridor=opening, piers=piers),
                )


def _side_links(transport, floor):
    """Follow a public branch through a corridor to another indoor walk."""
    level = floor.source_layer
    paths = []
    corridors = []
    for geom, tags in transport:
        if tags.get("brunnel") or tags.get("layer") not in (None, level):
            continue
        if tags.get("subclass") == "corridor":
            if not public_footway(tags, subclass="corridor"):
                continue
            if tags.get("level") not in (None, level, str(level)):
                continue
            target = corridors
        elif public_footway(tags) and tags.get("level") in (level, str(level)):
            target = paths
        else:
            continue
        for line in shapely.get_parts(geom):
            if line.geom_type == "LineString" and line.length > 0:
                target.append((line, tags))

    start = floor.axis.coords[-1]
    nodes = {
        xy
        for line, tags in paths
        if tags.get("indoor") in (1, "yes")
        for xy in line.coords
    }
    for path, props in paths:
        if start not in (path.coords[0], path.coords[-1]):
            continue
        branch = path if path.coords[0] == start else path.reverse()
        for corridor, tags in corridors:
            if corridor.coords[-1] == branch.coords[-1]:
                corridor = corridor.reverse()
            if (
                corridor.coords[0] != branch.coords[-1]
                or corridor.coords[-1] not in nodes
            ):
                continue
            route = shapely.LineString([*branch.coords, *corridor.coords[1:]])
            if route.is_closed or not route.is_simple:
                continue
            # Preserve both mapped widths. Keep a single mitred bend when
            # they agree, otherwise overlap the end landings at the joint.
            a, b = path_width(props) / 2, path_width(tags) / 2
            if a == b:
                strip = route.buffer(a, cap_style="square", join_style="mitre")
            else:
                strip = branch.buffer(a, cap_style="square", join_style="mitre").union(
                    corridor.buffer(b, cap_style="square", join_style="mitre")
                )
            yield BuildingPassage(
                route,
                strip,
                tags,
                floor.elevation,
                floor.ceiling,
                vault=False,
                ground_branches=(route,),
                floor_lighting=True,
            )


def connect_hall(
    transport, floor, opening, host, neighbours, reserved, extent, *, rejected=()
):
    """Fit all openings together. Leave the fitted hall intact on any conflict."""
    for link in _side_links(transport, floor):
        strip = link.corridor
        if (
            strip in rejected
            or not extent.covers(strip)
            or reserved.intersects(strip)
            or strip.intersects(floor.edge)
        ):
            continue
        blocks = [b for b in neighbours if b.polygon.intersects(strip)]
        if not any(
            b.polygon.contains(shapely.Point(link.route.coords[-1])) for b in blocks
        ):
            continue
        if not blocks or not shapely.union_all(
            [host.polygon, *(b.polygon for b in blocks)]
        ).covers(strip):
            continue
        if any(
            b.station is not None
            or b.minimum_height
            or b.passages
            or b.top <= floor.ceiling
            or b.bottom >= floor.ceiling
            or (b.foundation is not None and b.foundation.sole_m > floor.elevation)
            for b in blocks
        ):
            continue
        if any(strip.intersects(p.corridor) for p in host.passages if p is not opening):
            continue
        joined = replace(floor, link=link)
        if joined.footprint.geom_type != "Polygon" or joined.footprint.interiors:
            continue
        revised = replace(
            opening, corridor=opening.corridor.union(strip, grid_size=1e-6)
        )
        updates = {}
        for block in [host, *blocks]:
            passages = (
                tuple(revised if p is opening else p for p in host.passages)
                if block is host
                else (link,)
            )
            # Subtract the through cut once. Clipping to the block first can
            # leave a thin, full-height wall at an oblique shared facade.
            cut = shapely.union_all([p.corridor for p in passages])
            piers = opening_piers(block.polygon, cut)
            if not piers:
                break
            updates[block.polygon] = replace(
                block,
                corridor=cut,
                piers=piers,
                passages=passages,
                soffit=max(p.crown_m for p in passages),
            )
        else:
            return joined, revised, updates
    return floor, opening, {host.polygon: host}
