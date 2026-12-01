"""Fit paired cable planes and towers to an existing double deck."""

from dataclasses import dataclass
from itertools import pairwise
from types import SimpleNamespace

import numpy as np
import shapely

from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.mesh_members import circular_sweep, rectangular_member
from outshine.architecture.transport.bridge_truss import draw_box_sides, longitudinal_edges


@dataclass(frozen=True, slots=True)
class CableStayedDesign:
    axis: tuple
    spans: tuple
    tower_top: float
    tower_width: float
    deck_width: float
    panel_length: float
    stay_radius: float
    stays_per_fan: int
    start_approach: float = 0.0


def cable_stayed_design(record):
    axis = np.asarray(record["axis_lon_lat"], dtype=float)
    spans = np.asarray(record["spans_m"], dtype=float)
    tower_top, tower_width, deck_width, panel_length, stay_radius = (
        float(record[name])
        for name in (
            "tower_top_elevation_m",
            "tower_width_m",
            "deck_width_m",
            "deck_panel_m",
            "stay_radius_m",
        )
    )
    stays = record["stay_count"]
    approach = float(record.get("start_approach_m", 0.0))
    if (
        axis.shape != (2, 2)
        or not np.isfinite(axis).all()
        or np.any(abs(axis) > [180, 90])
        or np.array_equal(*axis)
        or spans.shape != (3,)
        or not np.isfinite(spans).all()
        or not np.isfinite(
            [tower_top, tower_width, deck_width, panel_length, stay_radius, approach]
        ).all()
        or min(tower_width, deck_width, panel_length, stay_radius) <= 0
        or spans.min() < 4 * tower_width
        or 2 * stay_radius >= tower_width
        or type(stays) is not int
        or stays < 8
        or stays % 8
        or not 0 <= approach <= spans[0]
    ):
        raise ValueError(
            "Cable-stayed deck needs an axis, three spans and equal stay fans"
        )
    return CableStayedDesign(
        tuple(map(tuple, axis)),
        tuple(spans),
        tower_top,
        tower_width,
        deck_width,
        panel_length,
        stay_radius,
        stays // 8,
        approach,
    )


def concrete_start_approach(design, span, project, roads):
    length = design.start_approach
    if not length or project is None:
        return None
    ends = project(*np.asarray(design.axis).T)
    travel = ends[1] - ends[0]
    run = np.linalg.norm(travel)
    if not np.isfinite(run) or run <= 0:
        return None
    along = travel / run
    cap = [
        np.array([a, b])
        for ring in shapely.get_rings(span)
        for a, b in pairwise(np.asarray(ring.coords))
        if max(abs((a - ends[0]) @ along), abs((b - ends[0]) @ along)) < 0.8
        and np.linalg.norm(b - a) >= 0.8 * design.deck_width
    ]
    if len(cap) != 1:
        return None
    edge = cap[0]
    base = shapely.Polygon(np.vstack((edge, edge[::-1] - length * along)))
    through = []
    for course in shapely.get_parts(shapely.line_merge(shapely.MultiLineString(roads))):
        part = course.intersection(base)
        if part.geom_type != "LineString" or part.length < 0.95 * length:
            continue
        stations = (shapely.get_coordinates(part) - ends[0]) @ along
        if stations.max() >= -0.8 and stations.min() <= 0.8 - length:
            through.append(part)
    if len(through) != 2 or through[0].distance(through[1]) < 0.2 * design.deck_width:
        return None
    return base, run


def _tower(meshes, upper, lower, feet, along, across, design, top, bearing):
    width = design.tower_width
    cross, travel = np.r_[across, 0.0], np.r_[along, 0.0]
    corners = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1], [0, 0]])
    sites = feet[:, None, :] + corners @ np.stack((across, 1.45 * along)) * width / 2
    ground = bearing(sites.reshape(-1, 2)).reshape(2, -1)
    road_z = upper.height(feet.mean(axis=0, keepdims=True))[0]
    if (
        not np.isfinite(ground).all()
        or max(ground.ravel()) >= road_z
        or top <= road_z + 12
    ):
        return False
    for foot, heights in zip(feet, ground, strict=True):
        rectangular_member(
            meshes,
            np.r_[foot, min(heights) - 3.0],
            np.r_[foot, top],
            cross,
            width,
            1.45 * width,
            "bridge structural concrete",
            end_section=(0.48 * width, 0.62 * width),
        )
    bottom = lower.soffit(feet) - 0.18 * width
    brace = road_z + 0.62 * (top - road_z)
    for heights, depth in ((bottom, 0.43 * width), (np.full(2, brace), 0.65 * width)):
        rectangular_member(
            meshes,
            *np.c_[feet, heights],
            travel,
            1.15 * width,
            depth,
            "bridge structural concrete",
        )
    return True


def _fan(
    meshes,
    upper,
    axis,
    station,
    foot,
    side,
    design,
    top,
    distance,
    direction,
    main,
    span,
    extent,
):
    origin, along, across = axis
    width = design.tower_width
    count = design.stays_per_fan
    start = min(2 * design.panel_length, 0.23 * distance)
    pitch = min(design.panel_length, (distance - start - width) / max(1, count - 1))
    distances = (
        start + np.arange(count) * pitch
        if main
        else np.linspace(start, distance - width, count)
    )
    bracket = max(0.35, 3 * design.stay_radius)
    centers = origin + (station + direction * distances[:, None]) * along
    inner = centers + side * (design.deck_width / 2 - 1.25 * bracket) * across
    outer = centers + side * (design.deck_width / 2 + bracket) * across
    z = upper.height(inner) - 0.32
    tips = top - np.linspace(0.55, 0.12, count) * (top - upper.height(foot[None])[0])
    travel, cross = np.r_[along, 0.0], np.r_[across, 0.0]
    overlaps = shapely.intersects(
        extent,
        shapely.linestrings(
            np.stack((outer, np.broadcast_to(foot, outer.shape)), axis=1)
        ),
    )
    for i in np.flatnonzero(overlaps):
        if not span.covers(shapely.Point(inner[i])):
            continue
        start, end = np.r_[outer[i], z[i]], np.r_[foot, tips[i]]
        tangent = (end - start) / np.linalg.norm(end - start)
        normal = cross - (cross @ tangent) * tangent
        normal /= np.linalg.norm(normal)
        circular_sweep(
            meshes,
            np.stack((start, end)),
            normal,
            design.stay_radius,
            "bridge stay jacket",
        )
        rectangular_member(
            meshes,
            np.r_[inner[i], z[i]],
            start,
            travel,
            2 * bracket,
            1.25 * bracket,
            "painted bridge steel",
        )


def draw_cable_stayed(meshes, upper, lower, extent, source, bearing):
    def add(material, vertices, faces):
        vertices, faces = crop_triangles(vertices, np.asarray(faces), extent.bounds)
        if len(faces):
            meshes.add(material, vertices, faces)

    target = SimpleNamespace(add=add)
    for design, span in upper.stayed_spans:
        ends = source.metric(*np.asarray(design.axis).T)
        length = np.linalg.norm(ends[1] - ends[0])
        if not np.isfinite(length) or abs(length / sum(design.spans) - 1) > 0.05:
            continue
        along = (ends[1] - ends[0]) / length
        across = along[::-1] * [-1, 1]
        left, main, right = np.asarray(design.spans) * length / sum(design.spans)
        reach = max(design.deck_width, np.ptp(shapely.get_coordinates(span) @ across))
        main_area = shapely.Polygon(
            ends[0]
            + np.array([left, left + main, left + main, left])[:, None] * along
            + np.array([-reach, -reach, reach, reach])[:, None] * across
        )
        rim = shapely.orient_polygons(upper.footprint).boundary.intersection(span)
        sides = longitudinal_edges(rim, along)
        draw_box_sides(
            target, upper, lower, sides.intersection(main_area), "painted bridge steel"
        )
        draw_box_sides(
            target,
            upper,
            lower,
            sides.difference(main_area),
            "bridge structural concrete",
        )
        top = design.tower_top - source.datum
        for station, outward, side_span in ((left, -1, left), (left + main, 1, right)):
            offset = design.deck_width / 2 + 0.54 * design.tower_width
            center = ends[0] + station * along
            feet = center + np.array([-offset, offset])[:, None] * across
            if shapely.dwithin(
                extent, shapely.Point(center), offset + design.tower_width
            ) and not _tower(
                target, upper, lower, feet, along, across, design, top, bearing
            ):
                continue
            for side, foot in zip((-1, 1), feet, strict=True):
                for available, direction, is_main in (
                    (side_span, outward, False),
                    (main / 2, -outward, True),
                ):
                    _fan(
                        target,
                        upper,
                        (ends[0], along, across),
                        station,
                        foot,
                        side,
                        design,
                        top,
                        available,
                        direction,
                        is_main,
                        span,
                        extent,
                    )
