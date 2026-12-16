"""Fit a covered concourse between a shared stair foot and an island outline."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.architecture.transport.footway_joins import public_footway
from outshine.architecture.transport.platform_sources import platform_outlines
from outshine.architecture.transport.rail_parameters import PLATFORM_REACH_M
from outshine.geometry.polygons import polygons
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import path_width

from .building_passages import GROUND_CEILING_M, JOIN_TOLERANCE_M


@dataclass(frozen=True)
class HallConcourse:
    footprint: shapely.Polygon
    edge: shapely.Geometry
    elevation: float
    outline: shapely.Polygon
    source_way: int
    source_layer: int
    axis: shapely.LineString
    ceiling: float
    material: str = "paving"

    @property
    def retaining_edge(self):
        return self.footprint.boundary.difference(self.edge, grid_size=1e-6)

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
                piers = tuple(polygons(form.polygon.difference(opening)))
                if not piers or any(
                    p.buffer(-JOIN_TOLERANCE_M / 2).is_empty for p in piers
                ):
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
