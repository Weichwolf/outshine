"""Fit bridgehead terrain against the accepted full-width roadway contacts."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import face_height
from outshine.terrain.ground_surface import (
    ROAD_AXIS_SNAP_M,
    at_grade_width,
    ground_route_parts,
    route_area,
)

from .bridge_ground_crossings import GroundRoadContact, ordinary_crosswalk
from .bridge_junctions import BridgeJunction, patch_mesh
from .heights import HeightBudget, _face_gradients, fit_surface_heights
from .passage_pavement import MAXIMUM_GRADE
from .rail_parameters import TRAM_BED_WIDTH_M
from .road_bridge_trams import lower_routes_without_carried_trams
from .road_grades import GRADE_LIMITS, carriageway_width
from .route_graph import _attributes

BRIDGEHEAD_GRADE_M = 12.0
BRIDGEHEAD_CROSSFALL = 0.14
CONTACT_TOLERANCE_M = 2e-6
BRIDGEHEAD_SOIL_GRADE = 0.55
SIDE_ROAD_APRON_BUDGET = HeightBudget(
    time_limit_s=0.25, max_vertices=2500, max_faces=5000
)


@dataclass(frozen=True, slots=True)
class SideRoadReservations:
    obstacles: shapely.Geometry
    native_walks: shapely.Geometry

    def with_obstacles(self, *areas):
        return replace(self, obstacles=shapely.union_all((self.obstacles, *areas)))

    def with_native_walks(self, *areas):
        return replace(
            self, native_walks=shapely.union_all((self.native_walks, *areas))
        )


@dataclass(frozen=True, slots=True)
class SideRoadTerrainTrial:
    contact: GroundRoadContact
    footprint: shapely.Geometry
    mesh: Mesh
    fixed: np.ndarray
    links: np.ndarray
    seam_count: int
    frames: np.ndarray
    walking_faces: np.ndarray
    weights: np.ndarray


def _bridgehead(deck, anchor, extension, ground, protected, grade):
    ends = shapely.get_coordinates(anchor)
    centre = ends.mean(axis=0)
    width = anchor.length
    across = (ends[-1] - ends[0]) / width
    axis = np.asarray(extension.coords)
    forward = axis[-1] - axis[-2]
    forward /= np.linalg.norm(forward)
    frame = np.stack((forward, across))
    shoulder = 1.5 * width
    reach = 2 * BRIDGEHEAD_GRADE_M
    corners = [[-3, -shoulder], [reach, -shoulder], [reach, shoulder], [-3, shoulder]]
    footprint = shapely.Polygon(centre + np.asarray(corners) @ frame)
    if not protected.is_empty and footprint.intersection(protected).area > 1e-7:
        return None

    matches = shapely.dwithin(shapely.points(deck.vertices[:, :2]), anchor, 3e-6)
    seam = deck.vertices[matches]
    if len(seam) < 2:
        return None
    stations = (seam[:, :2] - centre) @ across
    order = np.argsort(stations)
    stations, height = stations[order], seam[order, 2]
    line = shapely.LineString(
        centre + np.r_[-shoulder, stations, shoulder][:, None] * across
    )
    raw = patch_mesh(footprint, ground.height, np.zeros(2), 1.25, breaks=(line,))
    xy = raw.vertices[:, :2]
    points = shapely.points(xy)
    outer = shapely.dwithin(points, footprint.boundary, CONTACT_TOLERANCE_M)
    join = shapely.dwithin(points, anchor, CONTACT_TOLERANCE_M)
    if join.sum() < 2:
        return None
    target = raw.vertices[:, 2].copy()
    target[join] = np.interp((xy[join] - centre) @ across, stations, height)
    pins = np.flatnonzero(outer | join)
    road = shapely.box(-0.001, -width / 2, BRIDGEHEAD_GRADE_M, width / 2)
    road = shapely.Polygon(centre + shapely.get_coordinates(road) @ frame)
    faces = shapely.polygons(xy[raw.triangles])
    frames = np.repeat((np.eye(2) / BRIDGEHEAD_SOIL_GRADE)[None], len(faces), axis=0)
    frames[shapely.intersects(faces, road)] = (
        frame / np.array([grade, BRIDGEHEAD_CROSSFALL])[:, None]
    )
    fitted = fit_surface_heights(
        raw,
        frames,
        fixed=dict(zip(pins, target[pins], strict=True)),
        area_weighted=True,
        budget=HeightBudget(time_limit_s=3.5),
    ).mesh
    return BridgeJunction(footprint, fitted) if fitted is not None else None


def fit_bridgeheads(top, anchors, extensions, ground, protected, grade):
    result = []
    for anchor, extension in zip(anchors, extensions, strict=True):
        apron = _bridgehead(top, anchor, extension, ground, protected, grade)
        if apron is None:
            return None
        protected = protected.union(apron.footprint)
        result.append(apron)
    return tuple(result)


def _apron_road_frames(toe, centres, grade, crossfall):
    course = np.asarray(toe.coords)
    forward = course[-1] - course[0]
    forward /= np.linalg.norm(forward)
    across = forward[::-1] * [-1, 1]
    station = shapely.line_locate_point(toe, shapely.points(centres))
    blend = abs(2 * station / toe.length - 1)
    crossfall = crossfall + (BRIDGEHEAD_CROSSFALL - crossfall) * blend
    legs = np.diff(course, axis=0)
    sine = max(abs(legs @ across) / np.linalg.norm(legs, axis=1))
    stretch = abs(grade / crossfall - crossfall / grade) * sine
    # The normalized rotation has determinant one and squared Frobenius norm 2 + stretch².
    factor = (np.hypot(2, stretch) + stretch) / 2
    limits = np.column_stack((np.full(len(crossfall), grade), crossfall))
    return np.stack((forward, across)) * (factor[:, None] / limits)[:, :, None]


def _matches_native_walk(fitted, walkway, ground, panels):
    pieces = shapely.intersection(panels, walkway)
    owners = np.flatnonzero(shapely.area(pieces) > 1e-8)
    if not len(owners):
        return False
    gradients = _face_gradients(
        fitted.vertices[:, :2], fitted.triangles[owners], fitted.vertices[:, 2]
    )
    if np.any(np.linalg.norm(gradients, axis=1) > MAXIMUM_GRADE + 1e-7):
        return False
    panel, base = ground.index.query(pieces[owners], "intersects")
    overlap = shapely.intersection(pieces[owners][panel], ground.index.geometries[base])
    xy, sources = shapely.get_coordinates(overlap, return_index=True)
    return bool(len(xy)) and np.all(
        abs(face_height(fitted, owners[panel[sources]], xy) - ground.height(xy))
        <= CONTACT_TOLERANCE_M
    )


def _side_road_surface(
    ground,
    footprint,
    pavement,
    deck,
    end,
    toe,
    profile,
    shoulder,
    crossfall,
    reserved,
    walkway,
    coupled_trials=None,
):
    seam = end.seam
    origin = np.asarray(seam.centroid.coords[0])
    extent_breaks = ground.sections.breaks_in(
        footprint.boundary.buffer(CONTACT_TOLERANCE_M)
    )
    walk_breaks = (
        ()
        if walkway.is_empty
        else (walkway.boundary, *ground.sections.breaks_in(walkway))
    )
    seed = patch_mesh(
        footprint,
        ground.height,
        origin,
        min(1.25, end.width / 3),
        breaks=(
            shapely.LineString(profile[:, :2]),
            pavement.boundary,
            *extent_breaks,
            *walk_breaks,
        ),
    )
    vertices = seed.vertices
    xy = vertices[:, :2]
    points = shapely.points(xy)
    outer = shapely.dwithin(points, footprint.boundary, CONTACT_TOLERANCE_M)
    joined = shapely.dwithin(points, seam, CONTACT_TOLERANCE_M)
    if joined.sum() < 2:
        return None
    deck_side = (
        outer
        & shapely.dwithin(points, deck.boundary, CONTACT_TOLERANCE_M)
        & ~shapely.dwithin(points, reserved, CONTACT_TOLERANCE_M)
    )
    target = vertices[:, 2].copy()
    profile_stations = shapely.line_locate_point(seam, shapely.points(profile[:, :2]))
    adopted = np.interp(
        shapely.line_locate_point(seam, points[deck_side]),
        profile_stations,
        profile[:, 2],
    )
    blend = np.maximum(0, 1 - shapely.distance(points[deck_side], seam) / shoulder)
    target[deck_side] += blend * (adopted - target[deck_side])
    target[joined] = np.interp(
        shapely.line_locate_point(seam, points[joined]), profile_stations, profile[:, 2]
    )
    on_walk = shapely.dwithin(points, walkway, CONTACT_TOLERANCE_M)
    target[on_walk] = vertices[on_walk, 2]
    pins = np.flatnonzero(outer | joined | on_walk)
    panels = shapely.polygons(xy[seed.triangles])
    paved = shapely.area(shapely.intersection(panels, pavement)) > 1e-8
    frames = np.repeat((np.eye(2) / BRIDGEHEAD_SOIL_GRADE)[None], len(panels), axis=0)
    frames[paved] = _apron_road_frames(
        toe, xy[seed.triangles[paved]].mean(axis=1), end.grade, crossfall
    )
    fitted = fit_surface_heights(
        seed,
        frames,
        fixed=dict(zip(pins, target[pins], strict=True)),
        budget=SIDE_ROAD_APRON_BUDGET,
    ).mesh
    if fitted is None or (
        not walkway.is_empty
        and not _matches_native_walk(fitted, walkway, ground, panels)
    ):
        if (
            coupled_trials is not None
            and not walkway.is_empty
            and (
                len(vertices) <= SIDE_ROAD_APRON_BUDGET.max_vertices
                and len(panels) <= SIDE_ROAD_APRON_BUDGET.max_faces
            )
        ):
            walking = shapely.area(shapely.intersection(panels, walkway)) > 1e-8
            linked = joined | deck_side
            weights = np.bincount(
                seed.triangles.ravel(),
                np.repeat(shapely.area(panels) / 3, 3),
                minlength=len(xy),
            )
            coupled_trials.append(
                SideRoadTerrainTrial(
                    end,
                    footprint,
                    seed,
                    np.flatnonzero(outer & ~linked),
                    np.r_[np.flatnonzero(joined), np.flatnonzero(deck_side & ~joined)],
                    int(joined.sum()),
                    frames,
                    seed.triangles[walking],
                    weights,
                )
            )
        return None
    positions = shapely.line_locate_point(seam, points[joined])
    order = np.argsort(positions)
    positions = positions[order]
    if (
        positions[0] > CONTACT_TOLERANCE_M
        or positions[-1] < seam.length - CONTACT_TOLERANCE_M
        or np.max(
            abs(
                np.interp(
                    profile_stations, positions, fitted.vertices[joined][order, 2]
                )
                - profile[:, 2]
            )
        )
        > CONTACT_TOLERANCE_M
    ):
        return None
    return BridgeJunction(footprint, fitted)


def _side_road_reservations(footprint, lead, routes, retained):
    stem = lead.buffer(ROAD_AXIS_SNAP_M, cap_style="flat")
    centre = lead.buffer(CONTACT_TOLERANCE_M, cap_style="flat")
    reservations, shared = [], []
    for axis, tags in routes or ():
        width = at_grade_width(tags)
        rail = tags.get("class") in {"rail", "transit"}
        if rail and not tags.get("brunnel") and not tags.get("layer"):
            width = 2 * TRAM_BED_WIDTH_M
        if width is None or not axis.dwithin(footprint, width / 2):
            continue
        parts = shapely.get_parts(
            axis if rail else retained(axis, tags, carriageway=True)
        )
        for part in parts:
            if part.geom_type != "LineString":
                continue
            if not rail:
                if part.intersection(stem).length > width / 2:
                    continue
                if tags.get("class") in GRADE_LIMITS:
                    inside = part.intersection(footprint)
                    if inside.length > CONTACT_TOLERANCE_M and centre.covers(inside):
                        continue
            occupied = footprint.intersection(route_area(part, width))
            if occupied.area <= 1e-6:
                continue
            if ordinary_crosswalk(tags) and part.crosses(lead):
                shared.append(occupied)
            else:
                reservations.append(occupied)
    return reservations, shapely.union_all(shared)


def _continue_side_road(end, routes):
    points = np.asarray(end.outside.coords)
    tip = shapely.Point(points[-1])
    inward = points[-2] - points[-1]
    incoming, outgoing = [], []
    for axis, tags in routes:
        if (
            tags.get("class") not in GRADE_LIMITS
            or at_grade_width(tags) is None
            or not axis.dwithin(tip, CONTACT_TOLERANCE_M)
        ):
            continue
        for part in shapely.get_parts(axis):
            if part.geom_type != "LineString" or not part.dwithin(
                tip, CONTACT_TOLERANCE_M
            ):
                continue
            xy = np.asarray(part.coords)
            terminal = shapely.dwithin(
                shapely.points(xy[[0, -1]]), tip, CONTACT_TOLERANCE_M
            )
            if terminal.sum() != 1:
                return end
            sign = 1 if terminal[0] else -1
            xy = xy[::sign]
            attr = _attributes(tags)
            signature = (
                attr.kind,
                attr.domain,
                attr.public_modes,
                carriageway_width(tags),
            )
            if part.intersection(end.outside).length > CONTACT_TOLERANCE_M:
                incoming.append(
                    (
                        signature,
                        frozenset(-sign * direction for direction in attr.directions),
                    )
                )
            elif (xy[1] - xy[0]) @ inward < 0:
                outgoing.append(
                    (
                        signature,
                        frozenset(sign * direction for direction in attr.directions),
                        xy,
                    )
                )
            else:
                return end
    if len(incoming) != 1 or len(outgoing) != 1 or incoming[0] != outgoing[0][:2]:
        return end
    continuation = outgoing[0][2]
    return replace(
        end, outside=shapely.LineString(np.vstack((points, continuation[1:])))
    )


def _fit_side_road(
    top,
    deck,
    end,
    ground,
    protected,
    crossfall,
    rail_foundations,
    route_reservations,
    native_walks,
    coupled_trials=None,
):
    seam = end.seam
    vertices = top.vertices
    profile = vertices[
        shapely.dwithin(shapely.points(vertices[:, :2]), seam, CONTACT_TOLERANCE_M)
    ]
    if len(profile) < 2:
        return None
    profile = profile[
        np.argsort(shapely.line_locate_point(seam, shapely.points(profile[:, :2])))
    ]
    rise = float(np.max(abs(profile[:, 2] - ground.height(profile[:, :2]))))
    shoulder = max(end.width / 2, np.sqrt(2) * rise / BRIDGEHEAD_SOIL_GRADE)
    course = shapely.remove_repeated_points(end.outside, CONTACT_TOLERANCE_M)
    points = np.asarray(course.coords)
    legs = np.diff(points, axis=0)
    lengths = np.linalg.norm(legs, axis=1)
    if not len(lengths) or lengths[0] <= CONTACT_TOLERANCE_M:
        return None
    forward = legs[0] / lengths[0]
    turns_back = np.flatnonzero(legs @ forward <= 0)
    length = float(lengths[: turns_back[0]].sum()) if len(turns_back) else course.length
    if length < end.width:
        return None
    a = points[0]
    reach = max(end.width, rise / end.grade)
    runs = np.minimum(reach + end.width * np.arange(3), length * (1 - 1e-6))
    for run in np.unique(runs):
        toe = substring(course, 0, run)
        axis = shapely.LineString([a - end.width * forward, *toe.coords])
        pavement = route_area(axis, end.width).difference(deck, grid_size=1e-7)
        outside = route_area(axis, end.width + 2 * shoulder).difference(
            deck, grid_size=1e-7
        )
        exclusions, shared = route_reservations(outside, toe)
        if shared.dwithin(deck, CONTACT_TOLERANCE_M):
            exclusions.append(shared)
            shared = shapely.Polygon()
        reservations = [protected, *exclusions]
        if native_walks is not None:
            reservations.append(
                native_walks.difference(shared.buffer(CONTACT_TOLERANCE_M))
            )
        if rail_foundations is not None:
            reservations.extend(rail_foundations.query(outside))
        reserved = shapely.union_all(reservations)
        if pavement.intersection(reserved).area > 1e-6 or seam.intersects(reserved):
            continue
        outside = outside.difference(reserved, grid_size=1e-7)
        pieces = [
            part
            for part in shapely.get_parts(outside)
            if part.geom_type == "Polygon"
            and part.boundary.buffer(CONTACT_TOLERANCE_M).covers(seam)
            and part.buffer(CONTACT_TOLERANCE_M).covers(toe)
        ]
        if len(pieces) != 1:
            continue
        (footprint,) = pieces
        if not ground.extent.covers(footprint):
            continue
        try:
            apron = _side_road_surface(
                ground,
                footprint,
                pavement.intersection(footprint, grid_size=1e-7),
                deck,
                end,
                toe,
                profile,
                shoulder,
                crossfall,
                reserved,
                shared.intersection(footprint),
                coupled_trials,
            )
        except (ValueError, shapely.GEOSException):
            continue
        if apron is not None:
            return apron
    return None


def fit_side_road_aprons(
    top,
    deck,
    ends,
    ground,
    protected,
    crossfall,
    rail_foundations,
    approach_routes,
    ground_replacements,
    *,
    tram_tracks=(),
    native_walks=None,
    coupled_trials=None,
    fixed_apron=None,
):
    retained = ground_route_parts(carried_routes=ground_replacements)

    def nearby(area):
        return (
            approach_routes.query(area)
            if hasattr(approach_routes, "query")
            else approach_routes or ()
        )

    def route_reservations(area, lead):
        routes = nearby(area)
        if tram_tracks:
            routes = lower_routes_without_carried_trams(
                routes, deck, tram_tracks, keep_exterior=True
            )
        return _side_road_reservations(area, lead, routes, retained)

    aprons = []
    if fixed_apron is not None:
        fixed_port, apron = fixed_apron
        aprons.append(apron)
        protected = protected.union(apron.footprint)
    for end in ends:
        if fixed_apron is not None and end.seam == fixed_port:
            continue
        extended = _continue_side_road(
            end,
            nearby(shapely.Point(end.outside.coords[-1]).buffer(CONTACT_TOLERANCE_M)),
        )
        rejected = [] if coupled_trials is not None else None
        apron = _fit_side_road(
            top,
            deck,
            extended,
            ground,
            protected,
            crossfall,
            rail_foundations,
            route_reservations,
            native_walks,
            rejected,
        )
        if apron is None:
            if coupled_trials is not None:
                coupled_trials.extend(rejected)
            return None
        aprons.append(apron)
        protected = protected.union(apron.footprint)
    return tuple(aprons)
