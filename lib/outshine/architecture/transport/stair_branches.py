"""Fit short, steep links at the exposed side of a mapped stair landing."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely

from outshine.architecture.transport.stairs import receiving_walks, stairway_from_treads
from outshine.geometry.polygons import polygonal_area
from outshine.terrain.ground_surface import (
    PASSAGE_WIDTH_M,
    at_grade_width,
    path_material,
)


@dataclass(frozen=True)
class StairApron:
    footprint: shapely.Geometry
    edge: shapely.Geometry
    elevation: float
    reach: float
    material: str

    @property
    def retaining_edge(self):
        return self.footprint.boundary.difference(self.edge, grid_size=1e-6)

    def heights(self, ground):
        distance = shapely.distance(self.edge, shapely.points(ground[:, :2]))
        falloff = np.clip(1 - distance / self.reach, 0, 1)
        weight = falloff * falloff * (3 - 2 * falloff)
        return ground[:, 2] + weight * (self.elevation - ground[:, 2])


@dataclass(frozen=True)
class TurningApron(StairApron):
    terrain: Callable

    def heights(self, ground):
        # Interpolate to the far rim. Blending against the terrain under
        # the turn would reintroduce the hollow that the landing spans.
        # Measure along the exit even behind the inside corner. Radial
        # distances there would break contact with the side of the tread.
        xy = ground[:, :2]
        a, b = np.asarray(self.edge.coords)
        across = (b - a) / self.edge.length
        station = (xy - (a + b) / 2) @ across
        run = np.abs(station) - self.reach
        z = np.full(len(xy), self.elevation, dtype=float)
        active = run > 1e-6
        if active.any():
            remaining = np.maximum(self.reach - run[active], 0)
            rim = xy[active] + np.outer(remaining * np.sign(station[active]), across)
            fraction = 1 - remaining / self.reach
            z[active] += fraction * (self.terrain(rim) - self.elevation)
        return z


def exposed_sections(stair, end, width):
    port = stair.ports[end]
    tread = stair.treads[0 if end == 0 else -1]
    perimeter = stair.footprint.boundary.buffer(2e-6)
    node = shapely.Point(port.point)
    for a, b in pairwise(np.asarray(tread.exterior.coords)):
        edge = shapely.LineString([a, b])
        if edge.length < width - 2e-6 or not perimeter.covers(edge):
            continue
        half = min(width, edge.length) / 2
        station = np.clip(edge.project(node), half, edge.length - half)
        section = shapely.line_interpolate_point(edge, [station - half, station + half])
        xy = shapely.get_coordinates(section)
        if np.linalg.norm(xy.mean(axis=0) - port.point) <= width:
            yield xy


def fit_branch(stair, end, target, elevation, width, blocked, domain, material):
    port = stair.ports[end]
    rise = abs(elevation - port.elevation)
    count = int(np.ceil(rise / 0.20))
    for section in exposed_sections(stair, end, width):
        origin = section.mean(axis=0)
        offset = target - origin
        axis = (section[1] - section[0]) / np.linalg.norm(section[1] - section[0])
        run = abs(axis[0] * offset[1] - axis[1] * offset[0])
        depth = np.clip(0.63 - 2 * rise / count, 0.27, 0.40)
        if count * depth > run:
            continue
        ticks = (run - count * depth) / 2 + (np.arange(count) + 0.5) * depth
        sections = section + np.r_[0, ticks / run, 1][:, None, None] * offset
        corners = np.concatenate((sections[:-1], sections[1:, ::-1]), axis=1)
        heights = np.linspace(port.elevation, elevation, count + 1)
        flight = stairway_from_treads(
            np.stack((origin, target)), corners, heights, material
        )
        if flight is None or not domain.covers(flight.footprint):
            continue
        if blocked.intersection(flight.footprint).area > 1e-6:
            continue
        edge = shapely.LineString(flight.ports[1].edge)
        reach = width / 2
        collar = edge.buffer(reach, quad_segs=4).difference(
            flight.footprint, grid_size=1e-6
        )
        if not domain.covers(collar) or collar.intersects(blocked):
            continue
        yield flight, StairApron(collar, edge, elevation, reach, material)


def local_stair_branches(features, stairs, domain, blocked, height):
    ports = defaultdict(list)
    for stair in stairs:
        for end, port in enumerate(stair.ports):
            ports[port.point].append((stair, end))
    if not ports:
        return [], [], set()
    blocked = blocked.union(shapely.union_all([s.footprint for s in stairs]))
    flights, aprons = [], []
    consumed = set()
    for name, geom, tags in features:
        width = at_grade_width(tags)
        if (
            name != "transportation"
            or tags.get("subclass") != "footway"
            or width is None
        ):
            continue
        for line in shapely.get_parts(geom):
            if line.geom_type != "LineString" or len(line.coords) != 2:
                continue
            run = line.length
            if not width <= run <= width * 4:
                continue
            ends = [ports.get(point, ()) for point in line.coords]
            if sorted(map(len, ends)) != [0, 1]:
                continue
            source = 0 if ends[0] else 1
            [(stair, end)] = ends[source]
            target = np.asarray(line.coords[1 - source])
            elevation = float(height(target[None])[0])
            if abs(elevation - stair.ports[end].elevation) <= 0.12 * run:
                continue
            candidate = next(
                fit_branch(
                    stair,
                    end,
                    target,
                    elevation,
                    width,
                    blocked,
                    domain,
                    path_material(tags),
                ),
                None,
            )
            if candidate is not None:
                flight, apron = candidate
                flights.append(flight)
                aprons.append(apron)
                consumed.add(shapely.normalize(line))
                blocked = shapely.union_all(
                    [blocked, flight.footprint, apron.footprint]
                )
    return flights, aprons, consumed


def receiving_aprons(features, stairs, domain, blocked, joined, replaced, *, height):
    """Meet a remaining walk across the full end edge of a ground stair."""
    ports = {port.point: (port, stair) for stair in stairs for port in stair.ports}
    if not ports:
        return
    obstacles = shapely.STRtree(shapely.get_parts(blocked))
    occupied = shapely.Polygon()
    for point, walk, material, direction in receiving_walks(features, ports, replaced):
        port, stair = ports[point]
        edge = shapely.LineString(port.edge)
        if joined.intersection(edge, grid_size=1e-6).length > 1e-6:
            continue
        # Both ports are wound with the flight to the right.
        delta = port.edge[1] - port.edge[0]
        offset = delta[::-1] * [-0.5, 0.5]
        cap = shapely.Polygon(np.vstack((port.edge, port.edge[::-1] + offset)))
        if direction is None and not walk.covers(cap):
            # Without a shared node require continuous pavement under the cap.
            continue
        reach = edge.length / 2
        turning = direction is not None and direction @ offset <= 0
        if turning:
            sides = zip(port.edge, port.edge + offset, strict=True)
            if not any(
                walk.intersection(shapely.LineString(pair)).length >= PASSAGE_WIDTH_M
                for pair in sides
            ):
                continue
            # Keep the turning space level. A separate polygon forces a
            # mesh edge before the fall back to the transverse path.
            wing = cap.buffer(reach, join_style="mitre").intersection(
                walk, grid_size=1e-6
            )
        else:
            wing = edge.buffer(reach).intersection(walk, grid_size=1e-6)
            if direction is not None:
                # Taper the exposed corner between the full stair seam and
                # the outgoing pavement, retaining their entire overlap.
                overlap = cap.intersection(walk, grid_size=1e-6)
                cap = shapely.convex_hull(shapely.GeometryCollection([edge, overlap]))
        # Both clipping the walk and snapping its union with the cap can
        # leave linework. Only the paved area belongs in the stair cut.
        paved = cap.union(polygonal_area(wing), grid_size=1e-6)
        outline = polygonal_area(paved).difference(stair.footprint, grid_size=1e-6)
        if (
            outline.geom_type != "Polygon"
            or not domain.covers(outline)
            or occupied.intersection(outline).area > 1e-6
        ):
            continue
        nearby = obstacles.geometries[obstacles.query(outline)]
        if np.any(shapely.area(shapely.intersection(nearby, outline)) > 1e-6):
            continue
        if turning:
            cap = shapely.set_precision(cap, 1e-6)
            ramp = outline.difference(cap, grid_size=1e-6)
            if ramp.geom_type != "Polygon" or ramp.is_empty:
                continue
            yield TurningApron(cap, edge, port.elevation, reach, material, height)
            yield TurningApron(ramp, edge, port.elevation, reach, material, height)
        else:
            yield StairApron(outline, edge, port.elevation, reach, material)
        del ports[point]
        occupied = occupied.union(outline)
