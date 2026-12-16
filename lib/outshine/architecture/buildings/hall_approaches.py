"""Screen mapped continuations of a covered hall against fitted boarding surfaces."""

from dataclasses import dataclass, replace
from math import inf

import numpy as np
import shapely

from outshine.architecture.transport.footway_joins import public_footway
from outshine.architecture.transport.grade_bounds import ContactBound, contact_bound
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.walk_clearance import (
    WALK_HEADROOM_M,
    HeadroomConflict,
    headroom_conflicts,
)
from outshine.architecture.transport.walk_graph import (
    local_walk_graph,
    walk_coordinates,
    walk_tree,
)
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import PASSAGE_WIDTH_M

from .boarding_pads import MAXIMUM_CROSSFALL
from .hall_concourses import HallConcourse
from .surface_platforms import SurfacePlatform


@dataclass(frozen=True, slots=True, eq=False)
class HallApproach:
    platform: SurfacePlatform
    axis: shapely.LineString
    contact: tuple[float, float, float] | None
    bound: ContactBound | None
    obstructions: tuple[HeadroomConflict, ...] = ()
    platform_obstructions: tuple[HeadroomConflict, ...] = ()

    @property
    def status(self):
        if self.bound is not None and self.bound.deficit_mm > 0:
            return "fixed strip excluded"
        if self.obstructions or self.platform_obstructions:
            return "retained surface obstructs strip"
        return "unresolved"


@dataclass(frozen=True, slots=True, eq=False)
class HallSearch:
    hall: HallConcourse
    approaches: tuple[HallApproach, ...]
    reason: str | None = None
    width: float = PASSAGE_WIDTH_M
    maximum_grade: float = MAXIMUM_GRADE
    maximum_crossfall: float = MAXIMUM_CROSSFALL
    headroom: float = WALK_HEADROOM_M


def _graph(transport, layer, extent):
    lines = []
    for geometry, tags in transport:
        if (
            tags.get("level") not in (layer, str(layer))
            or tags.get("layer") not in (None, layer)
            or tags.get("brunnel")
            or not (public_footway(tags) or public_footway(tags, subclass="corridor"))
        ):
            continue
        lines.extend(
            part
            for part in shapely.get_parts(geometry.intersection(extent))
            if part.geom_type == "LineString" and not part.is_empty
        )
    # Intersections in projection are design hypotheses, never built joins.
    lines.sort(key=lambda line: line.wkb)
    return local_walk_graph(lines, PASSAGE_WIDTH_M)


def _entry_axis(graph, previous, start, origin, platform):
    """Shortest prefix to an intersected platform along the retained graph."""
    if platform.footprint.covers(shapely.Point(origin)):
        return None
    choices = []
    for node in (start, *previous):
        if platform.footprint.covers(shapely.Point(node)):
            continue
        for other in graph[node]:
            edge = shapely.LineString([node, other])
            hit = edge.intersection(platform.footprint)
            if hit.is_empty:
                continue
            target = shapely.shortest_line(shapely.Point(node), hit).coords[-1]
            points = walk_coordinates(previous, start, node)
            points[0] = origin
            axis = shapely.LineString([*points, target])
            if axis.is_simple and axis.length > CONTACT_TOLERANCE_M:
                choices.append(axis)
    return min(choices, key=lambda axis: (axis.length, axis.wkb), default=None)


def _screen(hall, platform, axis, vertices):
    # A corner can enter the strip long before its centreline reaches the lip.
    candidates = vertices[
        shapely.intersects_xy(
            axis.buffer(PASSAGE_WIDTH_M / 2, cap_style="flat"), *vertices[:, :2].T
        )
    ]
    # The terrain partition rounds a shared rim independently of the plan.
    candidates = candidates[
        shapely.dwithin(
            platform.footprint, shapely.points(candidates[:, :2]), CONTACT_TOLERANCE_M
        )
    ]
    if len(candidates):
        levels = platform.heights(candidates[:, :2])
        candidates = candidates[abs(levels - candidates[:, 2]) <= CONTACT_TOLERANCE_M]
    best = None
    for point in candidates:
        contact = tuple(map(float, point))
        bound = contact_bound(
            axis,
            hall.elevation,
            contact,
            PASSAGE_WIDTH_M,
            MAXIMUM_GRADE,
            MAXIMUM_CROSSFALL,
        )
        if bound is None:
            continue
        key = (-bound.deficit_mm, bound.run_upper_mm, contact)
        if best is None or key < best[0]:
            best = key, HallApproach(platform, axis, contact, bound)
    return best[1] if best else HallApproach(platform, axis, None, None)


def _paving_vertices(paving):
    if paving is None or not len(paving[1]):
        return np.empty((0, 3))
    vertices, faces = paving
    xy = vertices[faces, :2]
    a, b = xy[:, 1] - xy[:, 0], xy[:, 2] - xy[:, 0]
    area = abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) / 2
    return vertices[np.unique(faces[area > CONTACT_TOLERANCE_M**2])]


def _check_ends(meshes, hall, trials):
    limits = PASSAGE_WIDTH_M, MAXIMUM_GRADE, MAXIMUM_CROSSFALL
    conflicts = headroom_conflicts(
        meshes, [trial.axis for trial in trials], hall.elevation, *limits
    )
    for trial, hits in zip(trials, conflicts, strict=True):
        # The target is a proposed level on the fitted platform. It need
        # not be an emitted paving corner or even have a supporting face.
        target = np.asarray([trial.axis.coords[-1]])
        level = trial.platform.heights(target)[0]
        (reverse,) = headroom_conflicts(meshes, [trial.axis.reverse()], level, *limits)
        yield replace(trial, obstructions=hits, platform_obstructions=reverse)


def screen_hall_approaches(halls, platforms, transport, extent, meshes):
    """Retain one trial per reachable platform without claiming walkability."""
    graphs = {}
    vertices = None
    for hall in halls:
        if hall.link is None:
            yield HallSearch(hall, (), "no indoor branch")
            continue
        layer = hall.source_layer
        if layer not in graphs:
            graphs[layer] = _graph(transport, layer, extent)
        graph = graphs[layer]
        origin = hall.link.route.coords[-1]
        start = tuple(np.round(origin, 6))
        if start not in graph:
            yield HallSearch(hall, (), "no retained junction")
            continue
        previous = walk_tree(graph, start, inf)
        trials = []
        for platform in platforms:
            axis = _entry_axis(graph, previous, start, origin, platform)
            if axis is None:
                continue
            if vertices is None:
                vertices = _paving_vertices(meshes.get("paving"))
            trials.append(_screen(hall, platform, axis, vertices))
        trials.sort(key=lambda trial: (trial.axis.length, trial.axis.wkb))
        approaches = tuple(_check_ends(meshes, hall, trials))
        yield HallSearch(
            hall, approaches, None if approaches else "no mapped platform entry"
        )
