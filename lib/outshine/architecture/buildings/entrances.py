"""Choose accessible entrances and fit their connections to solved terrain."""

from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely

from outshine.architecture.buildings.building_envelope import exposed_wall
from outshine.architecture.buildings.facade import BAY_PITCH_M
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.route_graph import NON_PUBLIC
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    SOIL_MATERIALS,
    at_grade_width,
    indexed_surface_elevations,
    partition_triangles,
    route_area,
)

DOOR_WIDTH_M = 1.35
DOOR_HEIGHT_M = 2.24
APPROACH_WIDTH_M = 2.05
WALK_WIDTH_M = 1.55
PATH_OVERLAP_M = 0.45
SUPPORT_SAMPLE_M = 0.25
LANDING_DEPTH_M = 0.72
TREAD_DEPTH_M = 0.30
APPROACH_DEPTH_M = LANDING_DEPTH_M + 3 * TREAD_DEPTH_M
SHARED_ENTRY_SPACING_M = 21.0
STREET_STOREY_M = 3.35
LOW_FRONT_MAX_HEIGHT_M = 5.4
WALK_MATERIALS = ("sidewalk", "unpaved path", "paving")


@dataclass(frozen=True)
class Frontage:
    side: int
    station: float
    ground: float
    approach: shapely.Polygon
    low: bool


@dataclass(frozen=True, slots=True)
class EntryCandidate:
    score: float
    side: int
    station: float
    point: np.ndarray
    axis: np.ndarray
    normal: np.ndarray
    approach: shapely.Polygon
    tie: np.ndarray


def edge_frame(a, b):
    span = b - a
    length = np.linalg.norm(span)
    axis = span / length
    return length, axis, axis[::-1] * [1, -1]


def has_street_storey(form):
    height = form.top - form.bottom
    return bool(
        form.foundation
        and (height >= 6.4 or (form.group is not None and height >= 4.4))
    )


def _entry_candidates(form, paths, obstacles, reserved, neighbours, tall):
    polygon = shapely.orient_polygons(form.polygon)
    candidates = []
    for side, (a, b) in enumerate(pairwise(np.asarray(polygon.exterior.coords))):
        if np.linalg.norm(b - a) < 3.2:
            continue
        length, axis, normal = edge_frame(a, b)
        if tall:
            pitch = length / max(1, round(length / BAY_PITCH_M))
            stations = np.arange(pitch / 2, length, pitch)
            visible = exposed_wall(
                a, b, form.bottom, form.bottom + STREET_STOREY_M, neighbours
            )
        else:
            stations = np.clip(np.array([0.5, 0.25, 0.75]) * length, 1.4, length - 1.4)
            visible = None
        for u in stations:
            if visible is not None and not visible.covers(
                shapely.box(
                    u - 0.78, form.bottom, u + 0.78, form.bottom + DOOR_HEIGHT_M + 0.15
                )
            ):
                continue
            point = a + axis * u
            centre = shapely.Point(point)
            nearby = paths.query(centre, "dwithin", 18.0)
            if not len(nearby):
                continue
            across = axis * (APPROACH_WIDTH_M / 2)
            start = point + 0.02 * normal
            end = point + APPROACH_DEPTH_M * normal
            apron = shapely.Polygon(
                [start - across, start + across, end + across, end - across]
            )
            if (
                any(part.intersects(apron) for part in (polygon, reserved))
                or obstacles.query(apron, "intersects").size
            ):
                continue
            if paths.query(apron, "intersects").size:
                continue
            for index in nearby:
                route = paths.geometries[index]
                connector = shapely.shortest_line(centre, route)
                delta = shapely.get_coordinates(connector)[-1] - point
                distance = np.linalg.norm(delta)
                if distance < 2.35 or delta @ normal < 0.55 * distance:
                    continue
                tie = point + delta * (1 + PATH_OVERLAP_M / distance)
                access = shapely.LineString([end - 0.35 * normal, tie])
                along = tie - end
                lateral = along[::-1] * [-1, 1] / np.linalg.norm(along)
                edge = shapely.LineString(
                    tie + np.outer([-0.5, 0.5], lateral * WALK_WIDTH_M)
                )
                if not route.covers(edge):
                    continue
                approach = apron.union(route_area(access, WALK_WIDTH_M))
                if polygon.intersects(approach) or reserved.intersects(approach):
                    continue
                if obstacles.query(approach, "intersects").size:
                    continue
                score = distance + abs(u - length / 2) * 0.20
                candidates.append(
                    EntryCandidate(score, side, u, point, axis, normal, approach, tie)
                )
    return candidates


def _surface_areas(mesh):
    if not len(mesh[1]):
        return []
    vertices, faces = map(np.asarray, mesh)
    panels = shapely.polygons(vertices[faces, :2])
    return panels[shapely.area(panels) > CONTACT_TOLERANCE_M**2]


def _entry_ground(candidate, support):
    end = candidate.point + candidate.normal * APPROACH_DEPTH_M
    landing = end + np.outer([-0.5, 0, 0.5], candidate.axis * APPROACH_WIDTH_M)
    delta = candidate.tie - end
    length = np.linalg.norm(delta)
    sections = np.linspace(0.0, 1.0, 1 + int(np.ceil(length / SUPPORT_SAMPLE_M)))
    across = delta[::-1] * [-1, 1] / length
    walk = end + np.outer(sections, delta)
    strip = walk[:, None, :] + np.outer([-0.45, 0.0, 0.45], across * WALK_WIDTH_M)
    points = np.vstack((landing, strip.reshape(-1, 2)))
    z = np.maximum.reduce([sample(points) for sample in support])
    if not np.isfinite(z).all() or np.ptp(z[:3]) >= 0.18:
        return None
    heights = z[3:].reshape(-1, 3)
    grade = np.abs(np.diff(heights, axis=0)) * (len(sections) - 1) / length
    if np.any(grade > MAXIMUM_GRADE + CONTACT_TOLERANCE_M):
        return None
    return float(z[:3].max())


def frontages(forms, neighbours, features, water, ground, pavement, wall_ground=None):
    eligible = [
        (index, form, tall)
        for index, (form, nearby) in enumerate(zip(forms, neighbours, strict=True))
        for tall in (has_street_storey(form),)
        if form.foundation
        and not form.passages
        and (
            (tall and form.polygon.area >= 90)
            or (
                not tall
                and not nearby
                and form.foundation.apron_m > 0
                and 3.15 <= form.top - form.bottom <= LOW_FRONT_MAX_HEIGHT_M
                and form.polygon.area >= 180
            )
        )
    ]
    if not eligible:
        return {}
    transport = [
        (shape, tags) for layer, shape, tags in features if layer == "transportation"
    ]
    restrictions = shapely.union_all(
        [
            route_area(shape, width)
            for shape, tags in transport
            if tags.get("class") == "path"
            and (
                tags.get("subclass") in {"steps", "bridleway"}
                or tags.get("foot") in NON_PUBLIC
                or tags.get("access") in NON_PUBLIC
            )
            and (width := at_grade_width(tags))
        ]
    )
    walkways = tuple(pavement[name] for name in WALK_MATERIALS if name in pavement)
    destinations = shapely.union_all(
        [panel for mesh in walkways for panel in _surface_areas(mesh)]
    )
    paths = shapely.STRtree(
        list(shapely.get_parts(destinations.difference(restrictions)))
    )
    if not len(paths.geometries):
        return {}
    reserved = shapely.union_all(
        [
            water,
            *(
                _surface_areas(ground["rail ballast"])
                if "rail ballast" in ground
                else ()
            ),
            *(
                panel
                for name in CARRIAGEWAY_MATERIALS
                if name in pavement
                for panel in _surface_areas(pavement[name])
            ),
        ]
    )
    footprints = shapely.STRtree([form.polygon for form in forms])
    matches = []
    for index, form, tall in eligible:
        nearby = footprints.query(form.polygon, "dwithin", 20.0)
        barriers = shapely.STRtree(footprints.geometries[nearby[nearby != index]])
        matches.extend(
            (index, tall, row)
            for row in _entry_candidates(
                form, paths, barriers, reserved, neighbours[index], tall
            )
        )
    if not matches:
        return {}
    support = [
        indexed_surface_elevations(mesh)
        for mesh in (
            *walkways,
            *(ground[name] for name in SOIL_MATERIALS if name in ground),
        )
        if len(mesh[1])
    ]
    if not support:
        return {}
    grouped = {}
    result = {}
    decided = set()
    for i, tall, candidate in sorted(
        matches, key=lambda row: (row[2].score, row[0], row[2].side, row[2].station)
    ):
        if i in decided:
            continue
        side, station = candidate.side, candidate.station
        ground_z = _entry_ground(candidate, support)
        if ground_z is None:
            continue
        min_rise = 0.015 if tall else 0.12
        if not min_rise < forms[i].bottom - ground_z <= 0.61:
            continue
        if wall_ground is not None:
            bottom = forms[i].bottom
            corners = np.asarray(
                shapely.orient_polygons(forms[i].polygon).exterior.coords
            )
            a, b = corners[side : side + 2]
            below = wall_ground.buried(a, b, bottom, bottom + DOOR_HEIGHT_M)
            half = DOOR_WIDTH_M / 2
            opening = shapely.box(
                station - half, bottom, station + half, bottom + DOOR_HEIGHT_M
            )
            if below is not None and below.intersects(opening):
                continue
        decided.add(i)
        group = forms[i].group
        if group is not None:
            siblings = grouped.setdefault(group, [])
            if any(
                np.linalg.norm(candidate.point - old_point) < SHARED_ENTRY_SPACING_M
                and candidate.normal @ old_normal > 0.5
                for old_point, old_normal in siblings
            ):
                continue
            siblings.append((candidate.point, candidate.normal))
        result[i] = Frontage(side, station, ground_z, candidate.approach, low=not tall)
    return result


def pave_entrances(meshes, fronts):
    if not fronts:
        return
    paving = shapely.union_all([front.approach for front in fronts.values()])
    for material in SOIL_MATERIALS:
        if material not in meshes:
            continue
        vertices, triangles = map(np.asarray, meshes.pop(material))
        if not len(triangles):
            continue
        for name, points, faces in partition_triangles(
            vertices,
            triangles,
            np.zeros(len(triangles), dtype=int),
            {0: material, 1: "paving"},
            {1: paving},
        ):
            if len(faces):
                used, inverse = np.unique(faces, return_inverse=True)
                meshes.add(name, points[used], inverse.reshape(-1, 3))
