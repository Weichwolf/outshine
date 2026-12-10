from dataclasses import dataclass
from typing import Literal

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    at_grade_width,
    ground_route_source,
    height_on_triangles,
    route_area,
)

from .road_grade_contacts import pavement_contact_profiles
from .route_class import route_class
from .route_graph import NON_PUBLIC, ROADS

MARKED_CROSSWALK_ROADS = {"minor", "secondary", "service", "tertiary"}
BAR_WIDTH_M = 0.45
BAR_SPACING_M = 2 * BAR_WIDTH_M
WARNING_DEPTH_M = 0.45
WARNING_SETBACK_M = 0.12


@dataclass(frozen=True, slots=True)
class GroundCrosswalk:
    source: int | str | shapely.LineString
    road: int | str | shapely.LineString
    course: shapely.LineString
    span: shapely.LineString
    width: float
    footprint: shapely.Polygon
    walking_profile: shapely.LineString
    marking_evidence: Literal["mapped", "inferred"] | None
    warning_pavers: tuple[shapely.Polygon, ...]

    @property
    def marked(self):
        return self.marking_evidence is not None

    @property
    def centreline_grade(self):
        delta = np.diff(
            shapely.get_coordinates(self.walking_profile, include_z=True), axis=0
        )
        return float(np.max(np.abs(delta[:, 2]) / np.linalg.norm(delta[:, :2], axis=1)))

    def stripes(self):
        if not self.marked:
            return ()
        origin, end = shapely.get_coordinates(self.span)[[0, -1]]
        length = float(np.linalg.norm(end - origin))
        if length <= BAR_WIDTH_M:
            return ()
        along = (end - origin) / length
        across = np.array([-along[1], along[0]])
        offsets = (shapely.get_coordinates(self.footprint) - origin) @ across
        low, high = origin + np.array([offsets.min(), offsets.max()])[:, None] * across
        phase = ((length - BAR_WIDTH_M) / 2) % BAR_SPACING_M
        stations = np.arange(phase, length - BAR_WIDTH_M, BAR_SPACING_M)
        bar = np.array(
            [low, high, high + BAR_WIDTH_M * along, low + BAR_WIDTH_M * along]
        )
        bands = shapely.polygons(bar + stations[:, None, None] * along)
        return tuple(shapely.intersection(bands, self.footprint))


def _walk_can_cross(tags):
    return (
        (
            tags.get("subclass") in {"footway", "pedestrian"}
            or tags.get("footway") == "crossing"
        )
        and tags.get("foot") not in NON_PUBLIC
        and tags.get("access") not in NON_PUBLIC
        and tags.get("crossing") != "no"
    )


def _marking_evidence(tags, road):
    if (
        route_class(road) not in MARKED_CROSSWALK_ROADS
        or road.get("access") in NON_PUBLIC
        or tags.get("crossing") == "unmarked"
        or tags.get("crossing:markings") in {"no", "none"}
    ):
        return None
    if tags.get("crossing") in {"marked", "zebra"} or tags.get("crossing:markings") in {
        "yes",
        "zebra",
    }:
        return "mapped"
    return "inferred"


def _crossing_course(path, span, width):
    start, stop = sorted(path.project(shapely.Point(span.coords[i])) for i in (0, -1))
    approach = width / 2
    if start < approach or stop + approach > path.length:
        return None
    return substring(path, start - approach, stop + approach)


def _warning_pavers(course, width, approaches, pavement):
    reach = WARNING_SETBACK_M + WARNING_DEPTH_M
    x0, y0, x1, y1 = approaches.bounds
    nearby = pavement.intersection(
        shapely.box(x0 - reach, y0 - reach, x1 + reach, y1 + reach)
    )
    band = approaches.intersection(nearby.buffer(reach))
    parts = tuple(shapely.get_parts(band.difference(nearby.buffer(WARNING_SETBACK_M))))
    minimum_depth = WARNING_DEPTH_M - CONTACT_TOLERANCE_M
    if len(parts) == 2 and all(
        part.geom_type == "Polygon"
        and part.area >= minimum_depth * width
        and part.intersection(course).length >= minimum_depth
        for part in parts
    ):
        return tuple(sorted(parts, key=lambda part: course.project(part.centroid)))
    return ()


def _mesh_panels(meshes):
    triangles = np.concatenate(
        [np.asarray(vertices)[faces] for vertices, faces in meshes]
    )
    panels = shapely.polygons(triangles[:, :, :2])
    valid = shapely.area(panels) > 1e-10
    return shapely.STRtree(panels[valid]), triangles[valid]


def _profile_mesh(triangles):
    points = triangles.reshape(-1, 3)
    return Mesh(points, np.arange(len(points)).reshape(-1, 3))


def _walking_profile(course, road, supports):
    profiles = []
    for shape, (index, triangles) in zip(
        (course.intersection(road), course.difference(road)), supports, strict=True
    ):
        lines = [
            part
            for part in shapely.get_parts(shape)
            if part.geom_type == "LineString" and part.length > 0
        ]
        line = shapely.MultiLineString(lines)
        around = index.query(line, "dwithin", distance=CONTACT_TOLERANCE_M)
        fitted = pavement_contact_profiles(
            _profile_mesh(triangles[around]),
            shapely.STRtree(index.geometries[around]),
            line,
        )
        if not fitted:
            return None
        profiles.extend(fitted)
    xyz = shapely.get_coordinates(profiles, include_z=True)
    at = shapely.line_locate_point(course, shapely.points(xyz[:, :2]))
    order = np.argsort(at, kind="stable")
    xyz, at = xyz[order], at[order]
    starts = np.r_[0, np.flatnonzero(np.diff(at) > CONTACT_TOLERANCE_M) + 1]
    low = np.minimum.reduceat(xyz[:, 2], starts)
    high = np.maximum.reduceat(xyz[:, 2], starts)
    if len(starts) < 2 or np.any(high - low > CONTACT_TOLERANCE_M):
        return None
    result = xyz[starts].copy()
    result[:, 2] = (low + high) / 2
    result[0, :2] = course.coords[0]
    result[-1, :2] = course.coords[-1]
    return shapely.LineString(result)


def _supported(area, panels):
    nearby = panels.geometries[panels.query(area, "intersects")]
    if not len(nearby):
        return False
    within = shapely.intersection(nearby, area)
    return shapely.union_all(within).buffer(CONTACT_TOLERANCE_M).covers(area)


def _seams_join(crossing, approaches, *surfaces):
    seams = shapely.intersection(crossing.boundary, approaches.boundary)
    if seams.length == 0:
        return False
    breaks = [seams]
    for index, _ in surfaces:
        near = index.geometries[
            index.query(seams, "dwithin", distance=CONTACT_TOLERANCE_M)
        ]
        breaks.extend(shapely.intersection(shapely.boundary(near), seams))
    xy = np.unique(shapely.get_coordinates(breaks), axis=0)
    sites = shapely.points(xy)
    low = np.full(len(xy), np.inf)
    high = np.full(len(xy), -np.inf)
    for index, triangles in surfaces:
        rows, faces = index.query(sites, "dwithin", distance=CONTACT_TOLERANCE_M)
        if len(np.unique(rows)) != len(sites):
            return False
        height = height_on_triangles(xy[rows, None, :], triangles[faces])[:, 0]
        np.minimum.at(low, rows, height)
        np.maximum.at(high, rows, height)
    return bool(np.all(high - low <= CONTACT_TOLERANCE_M))


def ground_crosswalks(routes, pavement, walks, reserved, road_mesh, walk_meshes):
    if pavement.is_empty or walks.is_empty:
        return ()
    window = shapely.box(*pavement.bounds)
    axes, road_tags, paths = [], [], []
    for geometry, tags in routes:
        if (width := at_grade_width(tags)) is None or not geometry.intersects(window):
            continue
        kind = route_class(tags)
        for part in shapely.get_parts(geometry.intersection(window.buffer(width))):
            if part.geom_type != "LineString" or part.is_empty:
                continue
            if kind in ROADS:
                axes.append(part)
                road_tags.append(tags)
            elif kind == "path" and _walk_can_cross(tags):
                paths.append((part, tags, width))
    if not paths or not axes:
        return ()
    roads = shapely.STRtree(axes)
    road_panels = _mesh_panels((road_mesh,))
    walk_panels = _mesh_panels(walk_meshes)
    walk_cover = walks.buffer(CONTACT_TOLERANCE_M)
    shapely.prepare(walk_cover)
    products = []
    for path, tags, width in paths:
        for span in shapely.get_parts(path.intersection(pavement)):
            if span.geom_type != "LineString" or span.length < width:
                continue
            contacts = roads.query(span, "crosses")
            if len(contacts) != 1:
                continue
            (contact,) = contacts
            centre = span.intersection(axes[contact])
            if centre.geom_type != "Point":
                continue
            course = _crossing_course(path, span, width)
            if course is None or not course.is_simple:
                continue
            ends = shapely.points([course.coords[0], course.coords[-1]])
            if shapely.intersects(pavement, ends).any():
                continue
            corridor = route_area(course, width)
            if corridor.intersects(reserved):
                continue
            crossing = corridor.intersection(pavement)
            approaches = corridor.difference(pavement)
            if (
                crossing.geom_type != "Polygon"
                or approaches.area < width**2 / 2
                or not walk_cover.covers(approaches)
                or not _supported(crossing, road_panels[0])
                or not _supported(approaches, walk_panels[0])
                or not _seams_join(crossing, approaches, road_panels, walk_panels)
            ):
                continue
            profile = _walking_profile(course, crossing, (road_panels, walk_panels))
            if profile is None:
                continue
            markings = _marking_evidence(tags, road_tags[contact])
            warning = ()
            if tags.get("tactile_paving") != "no" and (
                markings is not None or tags.get("tactile_paving") == "yes"
            ):
                warning = _warning_pavers(course, width, approaches, pavement)
            products.append(
                GroundCrosswalk(
                    ground_route_source(path, tags),
                    ground_route_source(axes[contact], road_tags[contact]),
                    course,
                    span,
                    width,
                    crossing,
                    profile,
                    markings,
                    warning,
                )
            )
    return tuple(products)
