"""Allocate continuous street tram tracks to an aligned road bridge deck."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.terrain.ground_surface import partition_triangles, route_area

from .bridge_approaches import road_tie_edge
from .rail_parameters import TRAM_BED_WIDTH_M
from .tram_rails import draw_embedded_tram_surface, tram_rail_regions
from .tram_routes import linked_tram_routes

CONTACT_TOLERANCE_M = 4e-6
PARALLEL_COSINE = 0.95
TRACK_ALIAS_M = 0.12


@dataclass(frozen=True, slots=True)
class RoadBridgeTram:
    course: shapely.LineString
    deck_axis: shapely.LineString


def _aligned_span(mapped, axis, corridor):
    chord = np.subtract(axis.coords[-1], axis.coords[0])
    reach = np.linalg.norm(chord)
    return (
        reach > 0
        and mapped.intersection(corridor).length > mapped.length / 2
        and abs(np.subtract(mapped.coords[-1], mapped.coords[0]) @ chord)
        >= PARALLEL_COSINE * reach * mapped.length
    )


def _deck_parts(courses, footprint, anchors):
    parts = []
    ends = tuple(edge.buffer(CONTACT_TOLERANCE_M) for edge in anchors)
    for course in courses:
        axis = course.intersection(footprint)
        if (
            axis.geom_type != "LineString"
            or axis.is_empty
            or not axis.is_simple
            or not all(end.intersects(axis.boundary) for end in ends)
            or any(end.intersects(course.boundary) for end in ends)
        ):
            return ()
        parts.append(RoadBridgeTram(course, axis))
    return tuple(parts)


def road_bridge_trams(layout, layer, network):
    if len(layout.axes) != 1 or len(layout.anchors) != 2 or layer not in network[0]:
        return layout, ()
    (axis,) = layout.axes
    corridor = layout.footprint.buffer(TRAM_BED_WIDTH_M)
    mapped = {line for line in network[0][layer] if _aligned_span(line, axis, corridor)}
    if not mapped:
        return layout, ()
    linked = {
        line: shapely.normalize(course)
        for line, course in linked_tram_routes(network, layer, corridor)
        if line in mapped
    }
    if mapped != set(linked):
        return None
    courses = sorted(set(linked.values()), key=lambda line: line.wkb)
    original_width = float(min(edge.length for edge in layout.anchors))
    width_limit = original_width + 2 * TRAM_BED_WIDTH_M
    if len(courses) * TRAM_BED_WIDTH_M > width_limit:
        return None
    wide_edges = tuple(
        road_tie_edge(extension, width_limit) for extension in layout.extensions
    )
    trial = route_area(axis, width_limit)
    parts = _deck_parts(courses, trial, wide_edges)
    if not parts:
        return None

    stations = shapely.get_coordinates([part.deck_axis for part in parts])
    offset = max(shapely.distance(axis, shapely.points(stations)))
    width = max(original_width, 2 * offset + TRAM_BED_WIDTH_M + CONTACT_TOLERANCE_M)
    if width > width_limit:
        return None
    footprint = route_area(axis, width)
    anchors = tuple(road_tie_edge(extension, width) for extension in layout.extensions)
    parts = _deck_parts(courses, footprint, anchors)
    if not parts:
        return None
    occupied = shapely.Polygon()
    end_band = shapely.union_all(shapely.buffer(anchors, CONTACT_TOLERANCE_M))
    sides = footprint.boundary.difference(end_band)
    for part in parts:
        bed = route_area(part.course, TRAM_BED_WIDTH_M).intersection(footprint)
        if (
            part.deck_axis.dwithin(sides, TRAM_BED_WIDTH_M / 2 - CONTACT_TOLERANCE_M)
            or occupied.intersection(bed).area > CONTACT_TOLERANCE_M
        ):
            return None
        occupied = occupied.union(bed)
    return layout._replace(footprint=footprint, anchors=anchors), parts


def lower_routes_without_carried_trams(
    routes, footprint, tracks, *, keep_exterior=False
):
    aliases = tuple(track.course.buffer(TRACK_ALIAS_M) for track in tracks)
    for axis, tags in routes:
        if tags.get("class") != "transit" or tags.get("subclass") != "tram":
            yield axis, tags
            continue
        for part in shapely.get_parts(axis):
            inside = part.intersection(footprint)
            if inside.length < TRAM_BED_WIDTH_M or not any(
                inside.difference(alias).length <= CONTACT_TOLERANCE_M
                for alias in aliases
            ):
                yield part, tags
            elif keep_exterior:
                for lead in shapely.get_parts(part.difference(footprint)):
                    if lead.geom_type == "LineString" and not lead.is_empty:
                        yield lead, tags


def draw_road_bridge_trams(meshes, deck):
    vertices, faces = deck.top.vertices, deck.top.triangles
    tracks = [track.course for track in deck.tram_tracks]
    rails, grooves = tram_rail_regions(tracks, deck.footprint)
    names = {0: deck.road_material, 1: "tram rail", 2: "tram flangeway"}
    areas = {1: rails, 2: grooves}
    for name, points, triangles in partition_triangles(
        vertices, faces, np.zeros(len(faces), dtype=int), names, areas
    ):
        if name == deck.road_material:
            meshes.add(name, points, triangles)
        else:
            draw_embedded_tram_surface(
                meshes,
                name,
                points,
                triangles,
                rails if name == "tram rail" else grooves,
            )
