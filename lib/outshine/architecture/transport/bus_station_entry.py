from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.polygons import polygonal_area, polygons
from outshine.terrain.ground_surface import indexed_surface_elevations, route_area

from .bridge_junctions import patch_mesh
from .bus_access_routes import walk_observations
from .bus_platforms import PEDESTRIAN_HEADROOM_M
from .bus_station_access import (
    LANDING_RUN_M,
    SLAB_DEPTH_M,
    WALK_WIDTH_M,
    BusConcourse,
    _aisle_supports,
    draw_bus_concourse,
    stair_landing,
)
from .heights import HeightBudget, fit_surface_heights
from .passage_pavement import MAXIMUM_GRADE
from .road_grade_contacts import pavement_edge_profile, surface_index
from .route_graph import NON_PUBLIC
from .stairs import fit_stairway_with_rest
from .surface import close_surface

PORT_TOLERANCE_M = 2e-6
ENTRY_REACH_M = 1.4
PUBLIC_WALK_WIDTH_M = 3.4
CLEAR_AISLE_RADIUS_M = 0.60


@dataclass(frozen=True)
class BusStationEntry:
    floor: BusConcourse
    apron: Mesh
    apron_footprint: shapely.Polygon
    doorway: shapely.LineString
    street_seam: shapely.LineString
    upper_contacts: tuple[shapely.LineString, ...]

    def clearances(self):
        return (
            self.floor.clearances(),
            ClearanceCut(
                self.apron.vertices[self.apron.triangles], PEDESTRIAN_HEADROOM_M
            ),
        )


def _lower_steps(observations, upper, layer):
    groups = {}
    paths = [walk for walk in observations if not walk.stairs and walk.layer < layer]
    for stair in observations:
        if not stair.stairs or stair.layer != layer:
            continue
        a, b = (shapely.Point(stair.line.coords[i]) for i in (0, -1))
        if upper.footprint.covers(a) == upper.footprint.covers(b):
            continue
        line = stair.line.reverse() if upper.footprint.covers(a) else stair.line
        toe = line.coords[0]
        leads = [
            walk for walk in paths if toe in (walk.line.coords[0], walk.line.coords[-1])
        ]
        if len(leads) == 1:
            groups.setdefault(leads[0], []).append((stair, line))
    candidates = [
        (walk, tuple(sorted(steps, key=lambda item: item[1].coords[0])))
        for walk, steps in groups.items()
        if len(steps) == 2 and len({line.coords[0] for _, line in steps}) == 2
    ]
    return candidates[0] if len(candidates) == 1 else None


def _ground_walks(features, area):
    for name, geometry, tags in features:
        if (
            name != "transportation"
            or tags.get("class") != "path"
            or tags.get("subclass") not in {"footway", "pedestrian", "path"}
            or tags.get("layer")
            or tags.get("level")
            or tags.get("indoor")
            or tags.get("brunnel")
            or tags.get("foot") in NON_PUBLIC
            or tags.get("access") in NON_PUBLIC
            or not geometry.intersects(area)
        ):
            continue
        for part in shapely.get_parts(geometry):
            if part.geom_type == "LineString" and part.is_simple:
                yield shapely.normalize(part)


def _door_candidates(observations, lead, area, features):
    surrounding = tuple(set(_ground_walks(features, area.buffer(ENTRY_REACH_M + 2))))
    candidates = []
    for walk in observations:
        if (
            walk.stairs
            or walk.layer != lead.layer
            or walk == lead
            or not area.buffer(PORT_TOLERANCE_M).covers(walk.line)
        ):
            continue
        for direction in (walk.line, walk.line.reverse()):
            point = shapely.Point(direction.coords[0])
            if not point.dwithin(area.boundary, PORT_TOLERANCE_M):
                continue
            for street in surrounding:
                gap = street.distance(point)
                if gap <= ENTRY_REACH_M:
                    candidates.append((gap, walk, direction, street))
    return sorted(
        candidates, key=lambda row: (row[0], row[1].way, row[2].wkb, row[3].wkb)
    )


def _fit_apron(footprint, inside, outer, level, sidewalk, index, height):
    doorway, seam = shapely.LineString(inside), shapely.LineString(outer)
    profile = pavement_edge_profile(sidewalk, index, seam)
    if profile is None:
        return None
    reference = shapely.get_coordinates(profile, include_z=True)
    axis = (outer[1] - outer[0]) / seam.length
    span = np.linalg.norm(np.mean(outer - inside, axis=0))
    along = np.mean(outer - inside, axis=0) / span
    knots = (reference[:, :2] - outer[0]) @ axis

    def prior(xy):
        position = (xy - outer[0]) @ axis
        move = np.clip(1 + (xy - outer[0]) @ along / span, 0, 1)
        target = np.interp(position, knots, reference[:, 2])
        return level + move * (target - level)

    panels = index.geometries[index.query(footprint, "intersects")]
    breaks = shapely.get_parts(
        shapely.intersection(shapely.boundary(panels), footprint)
    )
    initial = patch_mesh(footprint, prior, inside[0], 0.30, breaks=breaks)
    xy = initial.vertices[:, :2]
    points = shapely.points(xy)
    exterior = shapely.distance(points, seam)
    start = shapely.dwithin(points, doorway, PORT_TOLERANCE_M)
    finish = exterior <= PORT_TOLERANCE_M
    pins = {
        **{i: level for i in np.flatnonzero(start)},
        **{
            i: float(z)
            for i, z in zip(np.flatnonzero(finish), prior(xy[finish]), strict=True)
        },
    }
    existing = height(xy)
    minimum = existing + 0.003 * np.clip(exterior / 0.30, 0, 1)
    ranges = {
        i: (float(z), float(max(z, initial.vertices[i, 2]) + 0.15))
        for i, z in enumerate(minimum)
        if np.isfinite(z) and i not in pins
    }
    if start.sum() < 2 or finish.sum() < 2 or (existing[start] > level + 2e-6).any():
        return None
    frame = np.broadcast_to(np.eye(2) / MAXIMUM_GRADE, (len(initial.triangles), 2, 2))
    return fit_surface_heights(
        initial,
        frame,
        budget=HeightBudget(time_limit_s=0.5),
        fixed=pins,
        ranges=ranges,
        area_weighted=True,
    ).mesh


def _apron(way, street, sidewalk, index, height, road, upper):
    door = shapely.Point(way.coords[0])
    inner = shapely.get_coordinates(way.interpolate(0.8))[0]
    at = street.project(door)
    stations = np.array([at - 0.4, at + 0.4, at - 0.8, at + 0.8, at - 1.2, at + 1.2])
    for station in stations[(stations > 0) & (stations < street.length)]:
        seat = shapely.get_coordinates(street.interpolate(station))[0]
        outward = seat - inner
        distance = np.linalg.norm(outward)
        if distance <= 1e-6:
            continue
        side = outward[::-1] * [-1, 1] / distance
        axis = np.outer(np.array([-WALK_WIDTH_M / 2, WALK_WIDTH_M / 2]), side)
        outer, inside = seat + axis, inner + axis
        heights = height(outer)
        if not np.isfinite(heights).all():
            continue
        level = min(
            float(np.mean(heights)),
            upper.elevation - SLAB_DEPTH_M - PEDESTRIAN_HEADROOM_M - 0.03,
        )
        area = shapely.Polygon([inside[0], outer[0], outer[-1], inside[-1]])
        if not area.is_valid or area.intersection(road).area > 1e-6:
            continue
        apron = _fit_apron(area, inside, outer, level, sidewalk, index, height)
        if apron is not None:
            return (
                level,
                apron,
                area,
                shapely.LineString(inside),
                shapely.LineString(outer),
            )
    return None


def _seat_stair(line, upper, level):
    rim = shapely.LineString(upper.footprint.exterior)
    contact = line.intersection(rim)
    if contact.geom_type != "Point" or contact.is_empty:
        return None
    station = line.project(contact)
    if station <= LANDING_RUN_M:
        return None
    mark = rim.project(contact)
    seat = substring(rim, mark - WALK_WIDTH_M / 2, mark + WALK_WIDTH_M / 2)
    if seat.geom_type != "LineString" or len(seat.coords) != 2:
        return None
    flight = fit_stairway_with_rest(
        substring(line, 0, station - LANDING_RUN_M),
        WALK_WIDTH_M,
        level,
        upper.elevation,
        "station terrazzo",
        rest_depth=1.6,
        max_risers=17,
    )
    if flight is None:
        return None
    landing = stair_landing(
        flight, shapely.get_coordinates(seat), np.full(2, upper.elevation)
    )
    if landing is None:
        return None
    mesh, outline = landing
    footprint = flight.footprint.union(outline, grid_size=1e-6)
    if footprint.intersection(upper.footprint).area > 1e-6:
        return None
    return flight, mesh, footprint, seat


def _clear_aisle(floor, mouths):
    for region in polygons(floor.buffer(-CLEAR_AISLE_RADIUS_M)):
        if all(
            region.distance(edge.centroid) <= CLEAR_AISLE_RADIUS_M + 0.06
            for edge in mouths
        ):
            return True
    return False


def _fit_entry(
    walk, way, street, lead, steps, site, area_claims, upper, ground, seating, road
):
    arrival = _apron(way, street, *seating, road, upper)
    if arrival is None:
        return None
    level, apron, approach, doorway, seam = arrival
    ports = [_seat_stair(line, upper, level) for _, line in steps]
    if any(port is None for port in ports):
        return None
    stairs, landings, passages, mouths = zip(*ports, strict=True)
    link = shapely.shortest_line(walk.line, lead.line)
    if not site.buffer(PORT_TOLERANCE_M).covers(link):
        return None
    bearings = shapely.union_all([pier for pier, _ in upper.supports])
    outline = shapely.union_all(
        [route_area(axis, PUBLIC_WALK_WIDTH_M) for axis in (walk.line, lead.line, link)]
        + [
            shapely.union_all(
                [
                    shapely.Point(stair.ports[0].point).buffer(PUBLIC_WALK_WIDTH_M / 2)
                    for stair in stairs
                ]
            )
        ]
    ).intersection(site.buffer(0.80))
    footprint = polygonal_area(
        outline.difference(
            shapely.union_all([approach, bearings.buffer(0.10), *passages]),
            grid_size=1e-6,
        )
    )
    portals = (doorway, *(shapely.LineString(stair.ports[0].edge) for stair in stairs))
    if (
        footprint.geom_type != "Polygon"
        or not all(
            footprint.boundary.buffer(PORT_TOLERANCE_M).covers(edge) for edge in portals
        )
        or not _clear_aisle(footprint, portals)
        or np.max(ground(shapely.get_coordinates(shapely.segmentize(footprint, 0.5))))
        > level
    ):
        return None
    blocked = shapely.union_all([road, bearings])
    piers = []
    for axis in (walk.line, link, lead.line):
        if axis.length < 0.5:
            continue
        supports = _aisle_supports(axis, footprint, ground, blocked, level)
        if not supports:
            return None
        piers.extend(supports)
        blocked = shapely.union_all([blocked, *(pier for pier, _ in supports)])
    claims = [
        (walk.way, walk.layer, footprint),
        (lead.way, lead.layer, footprint),
        *area_claims,
    ]
    claims.extend(
        (stair.way, stair.layer, area)
        for (stair, _), area in zip(steps, passages, strict=True)
    )
    floor = BusConcourse(
        footprint,
        level,
        (walk.line, link, lead.line),
        stairs,
        landings,
        shapely.Polygon(),
        mouths,
        (),
        tuple(piers),
        tuple(claims),
    )
    return BusStationEntry(floor, apron, approach, doorway, seam, mouths)


def plan_bus_station_entry(features, deck, upper, ground, sidewalk, road):
    observations, areas = walk_observations(features, deck.footprint)
    layer = upper.claims[0][1]
    steps = _lower_steps(observations, upper, layer)
    if steps is None:
        return None
    lead, linked = steps
    area_claims = areas.get(lead.layer, ())
    site = shapely.union_all([polygon for _, _, polygon in area_claims])
    if not site.buffer(PORT_TOLERANCE_M).covers(lead.line):
        return None
    seating = (
        sidewalk,
        surface_index(sidewalk),
        indexed_surface_elevations((sidewalk.vertices, sidewalk.triangles)),
    )
    for _, walk, way, street in _door_candidates(observations, lead, site, features):
        used_areas = tuple(
            claim
            for claim in area_claims
            if claim[2].intersects(lead.line) or claim[2].intersects(walk.line)
        )
        used_site = shapely.union_all([polygon for _, _, polygon in used_areas])
        entry = _fit_entry(
            walk,
            way,
            street,
            lead,
            linked,
            used_site,
            used_areas,
            upper,
            ground,
            seating,
            road,
        )
        if entry is not None:
            return entry
    return None


def draw_bus_station_entry(meshes, entry):
    draw_bus_concourse(meshes, entry.floor, connections=(entry.doorway,))
    mesh = entry.apron
    solid = close_surface(mesh, SLAB_DEPTH_M)
    meshes.add("station terrazzo", mesh.vertices, mesh.triangles)
    meshes.add("bridge deck", solid.vertices, solid.triangles[len(mesh.triangles) :])
