from dataclasses import dataclass, replace
from functools import cache
from typing import Literal

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.mesh_buffers import face_polygons
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangle_projection import height_on_triangles
from outshine.terrain.ground_surface import (
    at_grade_width,
    ground_route_source,
    route_area,
)

from .ground_turn_clearance import ground_turns_clear_landings
from .passage_pavement import MAXIMUM_GRADE
from .road_grade_contacts import pavement_contact_profiles, profile_grade
from .route_class import closed_service_road, route_class
from .route_graph import NON_PUBLIC, ROADS, _attributes

MARKED_CROSSWALK_ROADS = {"minor", "secondary", "service", "tertiary"}
LOCAL_CROSSING_ROADS = {"minor", "service"}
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
    landings: tuple[shapely.Polygon, ...] = ()
    profile_change_m: float = 0.0
    requires_grade_fit: bool = False
    connected_course: shapely.LineString | None = None
    additional_roads: tuple = ()
    embedded_service_contact: shapely.Point | None = None

    @property
    def marked(self):
        # Multi-road spans are provisional until the whole walk is fitted.
        return self.marking_evidence is not None and (
            not self.additional_roads or self.connected_course is not None
        )

    @property
    def grade_reservation(self):
        if self.connected_course is None:
            return self.footprint
        return self.footprint.union(self.connected_course.buffer(self.width / 2))

    @property
    def walk_reservation(self):
        """Let an incoming walk meet the pinned end of a fitted crossing."""
        if self.connected_course is None:
            return self.footprint
        return self.footprint.union(route_area(self.connected_course, self.width))

    @property
    def centreline_grade(self):
        return profile_grade(self.walking_profile)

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


def _allows_pedestrian_crossing(tags, *, through_footway=False):
    if tags.get("foot") in NON_PUBLIC or tags.get("crossing") == "no":
        return False
    if tags.get("access") in NON_PUBLIC:
        # Only the mapped public footway may cross a restricted bus lane.
        # Inferred links and longitudinal travel keep the lane restriction.
        return (
            through_footway and tags["access"] == "no" and route_class(tags) == "busway"
        )
    # A footway may cross a bus lane without granting walking along the lane.
    modes = _attributes(tags).public_modes
    return "walk" in modes or (route_class(tags) == "busway" and "bus" in modes)


def _walk_can_cross(tags):
    return (
        (
            tags.get("subclass") in {"footway", "pedestrian"}
            or tags.get("footway") == "crossing"
            or (
                tags.get("subclass") == "cycleway"
                and "walk" in _attributes(tags).public_modes
            )
        )
        and tags.get("foot") not in NON_PUBLIC
        and tags.get("access") not in NON_PUBLIC
        and tags.get("crossing") != "no"
    )


def _marking_evidence(tags, road, *, joint=False):
    if (
        (not joint and route_class(road) not in MARKED_CROSSWALK_ROADS)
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


def _crossing_course(path, span, width, landing_supported):
    start, stop = sorted(path.project(shapely.Point(span.coords[i])) for i in (0, -1))
    approach = width / 2
    if start >= approach and stop + approach <= path.length:
        return substring(path, start - approach, stop + approach)

    # A crossing can stop inside an adjoining sidewalk. Only complete its
    # landing after the path has actually left the road on both sides.
    if min(start, path.length - stop) <= CONTACT_TOLERANCE_M:
        return None
    course = substring(path, max(0, start - approach), stop + approach)
    xy = shapely.get_coordinates(shapely.remove_repeated_points(course))
    for end, neighbour, missing in (
        (0, 1, approach - start),
        (-1, -2, stop + approach - path.length),
    ):
        if missing <= 0:
            continue
        direction = xy[end] - xy[neighbour]
        tip = xy[end] + direction * (missing / np.linalg.norm(direction))
        strip = route_area(shapely.LineString([xy[end], tip]), width)
        if not landing_supported(strip):
            return None
        xy[end] = tip
    return shapely.LineString(xy)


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


def _mesh_panels(meshes, *, bounds=None):
    batches = []
    for vertices, faces in meshes:
        vertices = np.asarray(vertices)
        if bounds is not None:
            faces = np.asarray(faces, dtype=int).reshape(-1, 3)
            faces = faces[scan_window_faces(vertices, faces, bounds)]
        batches.append(vertices[faces])
    triangles = np.concatenate(batches) if batches else np.empty((0, 3, 3))
    panels = face_polygons(triangles[:, :, :2])
    # A narrow seam triangle can span several contact tolerances.
    valid = shapely.area(panels) > CONTACT_TOLERANCE_M**2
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
    nearby = panels.query(area, "dwithin", distance=CONTACT_TOLERANCE_M)
    return bool(
        len(nearby)
        and shapely.union_all(panels.geometries[nearby])
        .buffer(CONTACT_TOLERANCE_M)
        .covers(area)
    )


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


def remeasure_crosswalk(crossing, pavement, road_mesh, walk_meshes):
    bounds = shapely.total_bounds([crossing.course, crossing.footprint])
    bounds += CONTACT_TOLERANCE_M * np.array([-1, -1, 1, 1])
    supports = (
        _mesh_panels((road_mesh,), bounds=bounds),
        _mesh_panels(walk_meshes, bounds=bounds),
    )
    approaches = route_area(crossing.course, crossing.width).difference(pavement)
    if not _seams_join(crossing.footprint, approaches, *supports):
        return None
    profile = _walking_profile(crossing.course, crossing.footprint, supports)
    return None if profile is None else replace(crossing, walking_profile=profile)


def _landing_support(approaches, walks, walk_panels, soil_panels):
    missing = approaches.difference(walks)
    if missing.is_empty:
        return walk_panels, ()
    kept = approaches.intersection(walks)
    if not _supported(missing, soil_panels[0]) or not _seams_join(
        missing, kept, soil_panels, walk_panels
    ):
        return None
    local = []
    for region, (index, triangles) in zip(
        (kept, missing), (walk_panels, soil_panels), strict=True
    ):
        near = index.query(region, "dwithin", distance=CONTACT_TOLERANCE_M)
        mesh = _profile_mesh(triangles[near])
        local.append((mesh.vertices, mesh.triangles))
    return _mesh_panels(local), tuple(shapely.get_parts(missing))


def _meets_adjacent_road(corridor, roads, widths, reach, crossed):
    nearby = roads.query(corridor, "dwithin", distance=reach)
    for index in nearby[nearby != crossed]:
        envelope = route_area(roads.geometries[index], widths[index])
        if envelope.intersection(corridor).area > CONTACT_TOLERANCE_M**2:
            return True
    return False


def _shifted_crossing_courses(course, span, axis, centre, walk_width, road_width):
    if course.length <= walk_width / 2:
        return
    axis = shapely.normalize(axis)
    # Keep the original walking contacts and move the road span up to one road width.
    stations = np.array(
        [0, walk_width / 4, course.length - walk_width / 4, course.length]
    )
    lead, tail = (
        shapely.get_coordinates(substring(course, stations[i], stations[i + 1]))
        for i in (0, 2)
    )
    entry, exit = sorted(
        shapely.line_locate_point(course, shapely.get_point(span, [0, -1]))
    )
    first = max(stations[1], entry - walk_width / 2)
    last = min(stations[2], exit + walk_width / 2)
    middle = shapely.get_coordinates(substring(course, first, last))
    centre = shapely.get_coordinates(centre)[0]
    station = axis.project(shapely.Point(centre))
    for fraction in (0.25, 0.5, 0.75, 1.0):
        for side in (-1, 1):
            shifted = station + side * road_width * fraction
            if not 0 <= shifted <= axis.length:
                continue
            offset = shapely.get_coordinates(axis.interpolate(shifted))[0] - centre
            candidate = shapely.LineString(np.vstack((lead, middle + offset, tail)))
            if candidate.is_simple:
                yield candidate


def _public_span_contacts(span, axes, tags, contacts):
    # A closed driveway may merge inside a public road. It contributes
    # no extra walking distance if the road alone spans the entire gap.
    for service, road in (contacts, contacts[::-1]):
        access = tags[service]
        if (
            closed_service_road(access)
            and access.get("foot") not in NON_PUBLIC
            and access.get("crossing") != "no"
            and _allows_pedestrian_crossing(tags[road])
        ):
            area = route_area(axes[road], at_grade_width(tags[road]))
            if area.buffer(CONTACT_TOLERANCE_M).covers(span):
                point = axes[service].intersection(span)
                if point.geom_type == "Point":
                    return (road,), point
    return contacts, None


def _joint_contacts(span, axes, road_tags, contacts):
    """Keep distinct public road contacts in walking order across one paved span."""
    if len(contacts) != 2:
        return ()
    ordered = []
    for index in contacts:
        tags = road_tags[index]
        if route_class(tags) not in MARKED_CROSSWALK_ROADS | {"primary"}:
            return ()
        point = span.intersection(axes[index])
        if point.geom_type != "Point":
            return ()
        ordered.append((span.project(point), index))
    ordered.sort()
    if (
        ordered[1][0] - ordered[0][0] <= CONTACT_TOLERANCE_M
        or len({ground_route_source(axes[i], road_tags[i]) for i in contacts}) != 2
    ):
        return ()
    return tuple(index for _, index in ordered)


def ground_crosswalks(
    routes,
    pavement,
    walks,
    reserved,
    road_mesh,
    walk_meshes,
    *,
    connections=(),
    connection_reserved=None,
    soil_meshes=(),
    plan_steep=False,
    include_joint=False,
):
    if pavement.is_empty or walks.is_empty:
        return ()
    window = shapely.box(*pavement.bounds)
    axes, road_tags, paths, sidewalks = [], [], [], []
    for geometry, tags in routes:
        if (width := at_grade_width(tags)) is None:
            continue
        kind = route_class(tags)
        # A parallel sidewalk can lie entirely outside the road bounds.
        eligible = kind == "path" and _walk_can_cross(tags)
        if eligible:
            sidewalks.append((geometry, width))
        if not geometry.intersects(window):
            continue
        for part in shapely.get_parts(geometry.intersection(window.buffer(width))):
            if part.geom_type != "LineString" or part.is_empty:
                continue
            if kind in ROADS:
                axes.append(part)
                road_tags.append(tags)
            elif eligible:
                paths.append(
                    (part, tags, width, ground_route_source(part, tags), False)
                )

    @cache
    def receivers():
        return shapely.STRtree([route_area(q, w) for q, w in sidewalks])

    paths.extend(
        (course, tags, width, source, True)
        for course, tags, width, source in connections
        if _walk_can_cross(tags)
    )
    if not paths or not axes:
        return ()
    roads = shapely.STRtree(axes)
    road_panels = _mesh_panels((road_mesh,))
    walk_panels = _mesh_panels(walk_meshes)
    walk_cover = walks.buffer(CONTACT_TOLERANCE_M)
    shapely.prepare(walk_cover)

    def landing_supported(strip):
        return walk_cover.covers(strip) and _supported(strip, receivers())

    if connections:
        soil_panels = _mesh_panels(soil_meshes)
        widths = [at_grade_width(tags) for tags in road_tags]
        road_reach = max(widths) / 2
    products = []

    def fit(
        course,
        span,
        width,
        source,
        tags,
        contact,
        linked,
        *,
        shifted=False,
        additional=(),
        service_contact=None,
    ):
        ends = shapely.get_point(course, [0, -1])
        if not course.is_simple or shapely.intersects(pavement, ends).any():
            return None
        corridor = route_area(course, width)
        if corridor.intersects(reserved):
            return None
        crossing = polygonal_area(corridor.intersection(pavement))
        if crossing.geom_type == "MultiPolygon":
            # A clipped pavement edge can leave a sliver along either side.
            # Preserve every component reaching into the walking corridor.
            interior = corridor.buffer(-CONTACT_TOLERANCE_M)
            crossing = shapely.union_all(
                [part for part in crossing.geoms if part.intersects(interior)]
            )
        approaches = corridor.difference(pavement)
        if crossing.geom_type != "Polygon" or approaches.area < width**2 / 2:
            return None
        supporting_walks, landings = walk_panels, ()
        if linked:
            road = road_tags[contact]
            if (
                route_class(road) not in LOCAL_CROSSING_ROADS
                or corridor.intersects(connection_reserved)
                or len(shapely.get_parts(approaches)) != 2
                or any(crossing.intersects(product.footprint) for product in products)
                or _meets_adjacent_road(corridor, roads, widths, road_reach, contact)
            ):
                return None
            fitting = _landing_support(approaches, walks, walk_panels, soil_panels)
            if fitting is None:
                return None
            supporting_walks, landings = fitting
        if (
            (not linked and not walk_cover.covers(approaches))
            or not _supported(crossing, road_panels[0])
            or not _supported(approaches, supporting_walks[0])
            or not _seams_join(crossing, approaches, road_panels, supporting_walks)
        ):
            return None
        profile = _walking_profile(course, crossing, (road_panels, supporting_walks))
        if profile is None:
            return None
        # Joint contacts already passed the public road and foot access checks.
        markings = _marking_evidence(tags, road_tags[contact], joint=bool(additional))
        warning = ()
        if tags.get("tactile_paving") != "no":
            if not linked and len(course.coords) > 2:
                # A turn on the landing must not notch a curb-aligned strip.
                apron = span.buffer(width / 2, cap_style="square").difference(pavement)
                bands = _warning_pavers(course, width, apron, pavement)
                if bands and all(
                    walk_cover.covers(band)
                    and not reserved.intersects(band)
                    and _supported(band, walk_panels[0])
                    for band in bands
                ):
                    warning = bands
            if not warning:
                threshold = (
                    approaches.intersection(span.buffer(width / 2, cap_style="square"))
                    if shifted
                    else approaches
                )
                # A driveway can run along both sides of the approach.
                # Only the transverse street edge defines the warning strip.
                curb = pavement
                if service_contact is not None:
                    curb = route_area(axes[contact], at_grade_width(road_tags[contact]))
                warning = _warning_pavers(course, width, threshold, curb)
        product = GroundCrosswalk(
            source,
            ground_route_source(axes[contact], road_tags[contact]),
            course,
            span,
            width,
            crossing,
            profile,
            markings,
            warning,
            landings,
            embedded_service_contact=service_contact,
            additional_roads=tuple(
                ground_route_source(axes[i], road_tags[i]) for i in additional
            ),
        )
        if linked and product.centreline_grade > MAXIMUM_GRADE:
            if not plan_steep or not product.marked:
                return None
            product = replace(product, requires_grade_fit=True)
        return product, approaches

    for path, tags, width, source, linked in paths:
        spans = shapely.get_parts(path.intersection(pavement))
        if linked and len(spans) != 1:
            continue
        for span in spans:
            if span.geom_type != "LineString" or span.length < width:
                continue
            contacts = roads.query(span, "crosses")
            service_contact = None
            if not linked and len(contacts) == 2:
                contacts, service_contact = _public_span_contacts(
                    span, axes, road_tags, contacts
                )
            if len(contacts) == 2 and include_joint and not linked:
                contacts = _joint_contacts(span, axes, road_tags, contacts)
                if not contacts:
                    continue
            elif len(contacts) != 1:
                continue
            contact, *additional = contacts
            through = (
                not linked and len(contacts) == 1 and tags.get("subclass") == "footway"
            )
            if not all(
                _allows_pedestrian_crossing(road_tags[j], through_footway=through)
                for j in contacts
            ):
                continue
            centre = span.intersection(axes[contact])
            if centre.geom_type != "Point":
                continue
            course = (
                path
                if linked
                else _crossing_course(path, span, width, landing_supported)
            )
            if (
                course is None
                or (
                    fitted := fit(
                        course,
                        span,
                        width,
                        source,
                        tags,
                        contact,
                        linked,
                        additional=additional,
                        service_contact=service_contact,
                    )
                )
                is None
            ):
                continue
            product, approaches = fitted
            if linked and not ground_turns_clear_landings(
                roads, road_tags, contact, pavement, approaches
            ):
                pending = None
                for candidate in _shifted_crossing_courses(
                    course, span, axes[contact], centre, width, widths[contact]
                ):
                    alternate_spans = shapely.get_parts(
                        candidate.intersection(pavement)
                    )
                    if len(alternate_spans) != 1:
                        continue
                    (shifted_span,) = alternate_spans
                    if (
                        shifted_span.geom_type != "LineString"
                        or shifted_span.length < width
                        or not np.array_equal(
                            roads.query(shifted_span, "crosses"), [contact]
                        )
                        or shifted_span.intersection(axes[contact]).geom_type != "Point"
                    ):
                        continue
                    shifted_fit = fit(
                        candidate,
                        shifted_span,
                        width,
                        source,
                        tags,
                        contact,
                        linked,
                        shifted=True,
                    )
                    if shifted_fit is not None and ground_turns_clear_landings(
                        roads, road_tags, contact, pavement, shifted_fit[1]
                    ):
                        if shifted_fit[0].requires_grade_fit:
                            if pending is None:
                                pending = shifted_fit[0]
                            continue
                        product, _ = shifted_fit
                        break
                else:
                    if pending is None:
                        continue
                    product = pending
            products.append(product)
    return tuple(products)
