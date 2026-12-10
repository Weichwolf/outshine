from itertools import pairwise

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.polygons import polygons
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .bridge_passages import route_sections
from .passage_pavement import MAXIMUM_GRADE
from .road_grade_contacts import pavement_edge_profile, profile_grade

CONTACT_REACH_WIDTHS = 4
CONTACT_LIMIT = 16
PROFILE_ATTEMPTS = 8


def _receiving_edges(walks, origin, width):
    reach = CONTACT_REACH_WIDTHS * width
    local = walks.intersection(shapely.Point(origin).buffer(reach + width))
    edges = []
    for part in polygons(local):
        if part.distance(shapely.Point(origin)) > CONTACT_TOLERANCE_M:
            continue
        for ring in (part.exterior, *part.interiors):
            for a, b in pairwise(np.asarray(ring.coords)):
                delta = b - a
                size = np.linalg.norm(delta)
                if size < width:
                    continue
                direction = delta / size
                near = np.clip((origin - a) @ direction, width / 2, size - width / 2)
                distance = np.linalg.norm(a + near * direction - origin)
                if distance < reach:
                    edges.append((distance, tuple(a), direction, size, near))
    yield from sorted(edges, key=lambda edge: edge[:2])[:CONTACT_LIMIT]


def _contacts(line, origin, width, ground, index, walks, occupied):
    start, following = np.asarray(line.coords)[:2]
    forward = (following - start) / np.linalg.norm(following - start)
    reach = CONTACT_REACH_WIDTHS * width
    margin = walks.buffer(CONTACT_TOLERANCE_M)
    for _, a, unit, size, near in _receiving_edges(walks, origin, width):
        outward = unit[::-1] * [1, -1]
        if outward @ forward <= 0.5:
            continue
        stations = np.unique(
            np.clip(
                near
                + np.arange(-2 * CONTACT_REACH_WIDTHS, 2 * CONTACT_REACH_WIDTHS + 1)
                * width
                / 2,
                width / 2,
                size - width / 2,
            )
        )
        for position in a + stations[:, None] * unit:
            distance = np.linalg.norm(position - origin)
            if distance > reach:
                continue
            tie = shapely.LineString(
                position + np.array([[-0.5], [0.5]]) * width * unit
            )
            if not margin.covers(tie):
                continue
            if occupied.contains(
                shapely.Point(position + outward * CONTACT_TOLERANCE_M)
            ):
                continue
            profile = pavement_edge_profile(ground, index, tie)
            if (
                profile is not None
                and (grade := profile_grade(profile)) <= MAXIMUM_GRADE
            ):
                yield position, outward, grade, distance


def realigned_walk_layouts(line, origin, width, ground, index, walks, occupied):
    """Offer full-width routes from the same paved component to a fixed far contact."""
    candidates = []
    merges = np.unique(
        np.minimum(width * np.array([4, 6, 9, 13, 18]), line.length - width)
    )
    forward = np.asarray(line.coords[-1]) - np.asarray(line.coords[0])
    for position, outward, grade, distance in _contacts(
        line, origin, width, ground, index, walks, occupied
    ):
        for station in merges[merges > width * 2]:
            tail = substring(line, station, line.length)
            for length in width * np.array([1, 2, 3]):
                lead = position + outward * length
                if (np.asarray(tail.coords[0]) - lead) @ forward <= 0:
                    continue
                guide = shapely.LineString([position, lead, *tail.coords])
                if not guide.is_simple:
                    continue
                layout = route_sections(guide, width, spread_miters=True)
                if layout is None:
                    continue
                footprint = layout[-1]
                if footprint.intersection(occupied).area > 1e-5:
                    continue
                candidates.append((grade, distance, guide.length, guide, layout))
    for _, _, _, guide, layout in sorted(candidates, key=lambda item: item[:3])[
        :PROFILE_ATTEMPTS
    ]:
        yield guide, layout
