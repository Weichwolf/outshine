from dataclasses import dataclass

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.route_sections import route_sections, section_strip
from outshine.terrain.ground_surface import indexed_surface_elevations

from .bridges import cap_mesh
from .bus_platforms import PEDESTRIAN_HEADROOM_M
from .bus_station_access import SLAB_DEPTH_M, WALK_WIDTH_M
from .heights import _face_gradients
from .passage_pavement import MAXIMUM_GRADE
from .pedestrian_apron import fit_pedestrian_apron
from .platform_surfaces import (
    PLATFORM_NOSING_WIDTH_M,
    PLATFORM_WARNING_WIDTH_M,
    draw_elevated_platform,
)
from .road_grade_contacts import pavement_edge_profile, surface_index
from .viaducts import viaduct_columns

LANDING_WIDTH_M = 1.60
REAR_RIM_M = 0.30
PIT_DEPTH_M = 0.45
SHAFT_HALF_DEPTH_M = 1.35
SHAFT_HALF_WIDTH_M = 1.30
MAX_GALLERY_GRADE = 0.045
MAX_CROSSFALL = 0.02
HOLD_LIMIT_M = 2.0
TOLERANCE_M = 2e-6


@dataclass(frozen=True, slots=True)
class BoardingLanding:
    area: shapely.Polygon
    ramp: Mesh
    ramp_area: shapely.Polygon
    door: shapely.LineString
    seam: shapely.LineString
    elevation: float


@dataclass(frozen=True, slots=True)
class BoardingLift:
    source_way: int
    shaft: shapely.Polygon
    foundation: float
    lower: float
    lower_door: shapely.LineString
    upper: BoardingLanding
    gallery: Mesh
    gallery_area: shapely.Polygon
    axis: shapely.LineString
    entry_seam: shapely.LineString


def _dock(centre, along, out, platform, deck, surface, index, level, boarding):
    half = LANDING_WIDTH_M / 2
    door = centre - SHAFT_HALF_WIDTH_M * out + np.outer([-half, half], along)
    end = door - LANDING_WIDTH_M * out
    flat = shapely.Polygon(np.r_[door, end[::-1]])
    pads = shapely.get_coordinates(shapely.segmentize(flat, 0.45))
    minimum = float(deck.height(pads).max()) + 0.03
    room = platform.footprint.buffer(TOLERANCE_M)
    passage = WALK_WIDTH_M + PLATFORM_NOSING_WIDTH_M + PLATFORM_WARNING_WIDTH_M
    for side in (1, -1):
        i = int(side > 0)
        neck = np.array([door[i], end[i]])
        for run in (1.2, 1.5, 0.9, 1.8, 2.1):
            outer = neck + side * run * along
            apron = shapely.Polygon(np.r_[neck, outer[::-1]])
            if not room.covers(flat) or not room.covers(apron):
                continue
            if min(flat.distance(boarding), apron.distance(boarding)) < passage:
                continue
            seam = shapely.LineString(outer)
            profile = pavement_edge_profile(surface, index, seam)
            if profile is None:
                continue
            predicted = float(level(outer).mean())
            heights = {
                minimum,
                *(predicted + d for d in (0, -0.015, 0.015, -0.04, 0.04)),
            }
            for z in sorted(heights, key=lambda h: (abs(h - predicted), h)):
                if z < minimum:
                    continue
                ramp = fit_pedestrian_apron(
                    apron, neck, outer, z, surface, index, deck.soffit
                )
                if (
                    ramp is None
                    or (
                        ramp.vertices[:, 2]
                        < deck.height(ramp.vertices[:, :2]) - TOLERANCE_M
                    ).any()
                ):
                    continue
                gradient = _face_gradients(
                    ramp.vertices[:, :2], ramp.triangles, ramp.vertices[:, 2]
                )
                if (
                    np.max(abs(gradient @ along)) <= MAXIMUM_GRADE + 1e-8
                    and np.max(abs(gradient @ out)) <= MAX_CROSSFALL + 1e-8
                ):
                    return BoardingLanding(
                        flat, ramp, apron, shapely.LineString(door), seam, z
                    )
    return None


def _gallery(axis, entry, target):
    initial = entry.floor.elevation
    length = axis.length
    inside = axis.intersection(entry.floor.footprint)
    entry_extent = shapely.line_locate_point(
        axis, shapely.points(shapely.get_coordinates(inside))
    )
    first = max(HOLD_LIMIT_M, entry_extent.max(initial=0) + WALK_WIDTH_M / 2)
    rests = np.array([0.0, first, length - HOLD_LIMIT_M, length])
    profile = axis
    if abs(target - initial) > TOLERANCE_M:
        corners = shapely.get_coordinates(axis)
        bends = np.cumsum(np.linalg.norm(np.diff(corners, axis=0), axis=1))[:-1]
        rests = np.r_[rests[:2], (bends[:, None] + [-1.7, 1.7]).ravel(), rests[2:]]
        if (np.diff(rests) <= 0).any():
            return None
        profile = shapely.LineString(
            shapely.get_coordinates(
                shapely.line_interpolate_point(axis, np.sort(np.r_[rests, bends]))
            )
        )
    if (np.diff(rests) <= 0).any():
        return None
    fitted = route_sections(
        profile, WALK_WIDTH_M, spread_miters=True, maximum_step_m=2.0
    )
    if fitted is None:
        return None
    station, sections, _, area = fitted
    run = np.diff(rests)[1::2]
    travel = np.repeat(np.r_[0, run.cumsum()], 2) / run.sum()
    z = initial + (target - initial) * np.interp(station, rests, travel)
    vertices, faces = section_strip(sections, (0.0, 0.5, 1.0), z[:, None])
    gradient = _face_gradients(vertices[:, :2], faces, vertices[:, 2])
    if np.max(np.linalg.norm(gradient, axis=1)) > MAX_GALLERY_GRADE + 1e-8:
        return None
    return Mesh(vertices, faces), area


def _departures(entry, along):
    aisle = entry.floor.footprint.buffer(-WALK_WIDTH_M / 2 - 0.10)
    if aisle.is_empty:
        return ()
    points = shapely.get_coordinates(aisle)
    origin = np.asarray(entry.doorway.centroid.coords[0])
    across = along[::-1] * [-1, 1]
    local = points - origin
    stations = local @ along
    lateral = 1 + np.max(abs(local @ across))
    starts = []
    for at in np.arange(stations.min(), stations.max() + 0.5, 1.0):
        line = shapely.LineString(
            origin + at * along + np.outer([-lateral, lateral], across)
        )
        for part in shapely.get_parts(aisle.intersection(line)):
            if part.geom_type == "LineString" and not part.is_empty:
                starts.extend(np.asarray(part.coords)[[0, -1]])
    return starts


def _branches(starts, end, along, out, entry, deck, shaft, ground, blocked, target):
    scope = deck.footprint.buffer(2.0)
    for start in starts:
        distance = (end - start) @ along
        if distance < 3.0 or abs((end - start) @ out) < 0.30:
            continue
        for turn in (0.20, 0.35, 0.50, 0.65, 0.80):
            first = start + distance * turn * along
            second = first + ((end - first) @ out) * out
            axis = shapely.LineString([start, first, second, end])
            if axis.length <= 2 * HOLD_LIMIT_M:
                continue
            band = axis.buffer(WALK_WIDTH_M / 2, cap_style="flat", join_style="mitre")
            if (
                not band.is_valid
                or not scope.covers(band)
                or band.intersection(shaft).area > TOLERANCE_M
            ):
                continue
            area = band.difference(entry.floor.footprint)
            if area.is_empty or area.intersection(blocked).area > TOLERANCE_M:
                continue
            xy = shapely.get_coordinates(shapely.segmentize(area, 0.60))
            points = shapely.points(xy)
            at = shapely.line_locate_point(axis, points)
            fraction = np.clip(
                (at - HOLD_LIMIT_M) / (axis.length - 2 * HOLD_LIMIT_M), 0, 1
            )
            z = entry.floor.elevation + (target - entry.floor.elevation) * fraction
            if (ground(xy) + SLAB_DEPTH_M > z).any():
                continue
            inside = deck.footprint.covers(points)
            if (
                deck.soffit(xy[inside]) < z[inside] + PEDESTRIAN_HEADROOM_M + 0.05
            ).any():
                continue
            yield axis


def guard_opening(mouth, elevation):
    ends = np.asarray(mouth.coords)[[0, -1]]
    tangent = (ends[1] - ends[0]) / np.linalg.norm(ends[1] - ends[0])
    reach = shapely.LineString(ends + np.outer([-0.025, 0.025], tangent))
    area = reach.buffer(0.14, cap_style="flat")
    vertices, faces = cap_mesh(
        area, lambda points: np.full(len(points), elevation - 0.20)
    )
    return ClearanceCut(vertices[faces], PEDESTRIAN_HEADROOM_M)


def _gallery_clear(mesh, materials, opening):
    volume = ClearanceCut(
        mesh.vertices[mesh.triangles] + [0, 0, 0.002],
        PEDESTRIAN_HEADROOM_M - 0.002,
    )
    for material, (vertices, faces) in materials.items():
        if not len(faces):
            continue
        vertices, faces = np.asarray(vertices), np.asarray(faces)
        if material == "bridge metal":
            vertices, faces = opening.subtract(vertices, faces)
        if volume.intersects_surface(vertices, faces):
            return False
    return True


def _fit_lift(platform, deck, entry, ground, obstacles, materials):
    along = platform.direction.copy()
    entrance = np.asarray(entry.doorway.centroid.coords[0])
    if (platform.origin - entrance) @ along < 0:
        along *= -1
    boarding = shapely.union_all(platform.boarding_edges)
    out = along[::-1] * [-1, 1]
    if (np.asarray(boarding.centroid.coords[0]) - platform.origin) @ out > 0:
        out *= -1
    starts = _departures(entry, along)
    if not starts:
        return None
    finishes = MeshBuffers()
    draw_elevated_platform(finishes, platform, deck.height)
    surface = Mesh(*map(np.asarray, finishes["station terrazzo"]))
    index = surface_index(surface)
    level = indexed_surface_elevations((surface.vertices, surface.triangles))
    interior = deck.footprint.buffer(-REAR_RIM_M)
    shaft_blockers = deck.pavement.union(obstacles)
    for at in (-4.0, -2.5, -5.5, -1.0, 0.0, 1.0, 2.0, 3.0, 4.0):
        seat = platform.origin + at * along
        section = shapely.LineString([seat, seat + 12 * out])
        edge = deck.footprint.intersection(section)
        if edge.is_empty:
            continue
        width = np.max((shapely.get_coordinates(edge) - seat) @ out)
        for offset in (-2.7, -2.4, -2.1, -1.8, -1.5, -3.0):
            centre = seat + (width + offset) * out
            ends = centre + np.outer([-SHAFT_HALF_DEPTH_M, SHAFT_HALF_DEPTH_M], along)
            edges = ends[:, None] + np.outer(
                [-SHAFT_HALF_WIDTH_M, SHAFT_HALF_WIDTH_M], out
            )
            shaft = shapely.Polygon(np.r_[edges[0], edges[1, ::-1]])
            if not interior.covers(shaft) or shaft_blockers.intersects(shaft):
                continue
            upper = _dock(
                centre, along, out, platform, deck, surface, index, level, boarding
            )
            if upper is None:
                continue
            target = min(
                entry.floor.elevation,
                deck.soffit(ends[:1])[0] - PEDESTRIAN_HEADROOM_M - 0.30,
            )
            foundation = (
                float(ground(shapely.get_coordinates(shaft)).min()) - PIT_DEPTH_M
            )
            if target <= foundation or upper.elevation - target <= 2.5:
                continue
            routes = _branches(
                starts,
                ends[0],
                along,
                out,
                entry,
                deck,
                shaft,
                ground,
                obstacles,
                target,
            )
            for axis in sorted(routes, key=lambda line: line.length)[:8]:
                fitted = _gallery(axis, entry, target)
                if fitted is None:
                    continue
                mesh, area = fitted
                mouth = entry.floor.footprint.boundary.intersection(area)
                if (
                    mouth.geom_type != "LineString"
                    or mouth.length < WALK_WIDTH_M - 0.01
                ):
                    continue
                if _gallery_clear(
                    mesh, materials, guard_opening(mouth, entry.floor.elevation)
                ):
                    return BoardingLift(
                        platform.source_way,
                        shaft,
                        foundation,
                        float(target),
                        shapely.LineString(edges[0]),
                        upper,
                        mesh,
                        area,
                        axis,
                        mouth,
                    )
    return None


def plan_boarding_lifts(deck, entry, platforms, ground, occupied, road, materials):
    if len(platforms) < 2:
        return ()
    obstacles = shapely.union_all(
        [
            occupied,
            road,
            *(pier for pier, _ in entry.floor.supports),
            *(area for _, area in viaduct_columns(deck)),
            *(stairs.footprint for stairs in entry.floor.stairs),
        ]
    )
    reservation = obstacles
    result = []
    for platform in sorted(platforms, key=lambda item: item.source_way):
        lift = _fit_lift(platform, deck, entry, ground, reservation, materials)
        if lift is None:
            return ()
        result.append(lift)
        reservation = shapely.union_all(
            [
                reservation,
                lift.shaft,
                lift.gallery_area.difference(entry.floor.footprint),
            ]
        )
    return tuple(result)
