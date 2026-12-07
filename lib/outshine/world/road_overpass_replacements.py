"""Fit and verify isolated road ramps above retained ground routes."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from itertools import chain

import numpy as np
import shapely

from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.rail_parameters import BALLAST_WIDTH
from outshine.architecture.transport.rail_turnouts import ALIGNMENT_ALLOWANCE_M
from outshine.architecture.transport.road_bridge_networks import (
    BRIDGE_CLEARANCE_MARGIN_M,
    ROAD_DECK_GUARD_WIDTH_M,
)
from outshine.architecture.transport.road_bridges import DECK_END_STEP_M, BridgeGround
from outshine.architecture.transport.road_deck_connection import (
    PAVEMENT_SEAM_M,
    FittedRoadConnection,
    fit_road_span,
    grounded_ramp_layouts,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.viaducts import (
    DEFAULT_ROAD_CLEARANCE_M,
    LOWER_CLEARANCE,
    SLAB_DEPTH,
    Viaduct,
)
from outshine.contracts import Mesh
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    at_grade_width,
    carriageway_material,
    indexed_surface_elevations,
    path_material,
    route_area,
)

RAIL_HEADROOM_M = LOWER_CLEARANCE["rail"] + RAIL_TOP_ABOVE_BED
PAVEMENT_STATION_M = 0.20


def rail_clearance_sweep(rails, footprint):
    width = BALLAST_WIDTH / 2 + ALIGNMENT_ALLOWANCE_M
    vicinity = footprint.buffer(2 * width)
    sweeps = shapely.buffer(shapely.intersection(rails, vicinity), width)
    return shapely.union_all(sweeps).intersection(footprint)


def _surface(
    world, material, area, *, underside=False, at_grade=False, fitted_only=False
):
    if material not in world or area.is_empty:
        return None, shapely.Polygon()
    vertices, faces = (
        world.ground_pavement(material)
        if at_grade
        else map(np.asarray, world[material])
    )
    if not len(faces):
        return None, shapely.Polygon()
    if fitted_only and not at_grade:
        fitted = np.ones(len(faces), dtype=bool)
        for cap in getattr(world, "unfitted_routes", ()):
            if cap.material == material:
                fitted[cap.faces] = False
        faces = faces[fitted]
        if not len(faces):
            return None, shapely.Polygon()
    points = vertices[faces, :2]
    bounds = np.asarray(area.bounds).reshape(2, 2)
    a, b = (points[:, 1:] - points[:, :1]).transpose(1, 0, 2)
    winding = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    pick = winding < -1e-8 if underside else winding > 1e-8
    pick &= (points.max(axis=1) >= bounds[0]).all(axis=1)
    pick &= (points.min(axis=1) <= bounds[1]).all(axis=1)
    faces = faces[pick]
    coverage = _coverage(vertices, faces, area)
    return (Mesh(vertices, faces) if len(faces) else None), coverage


def _coverage(vertices, faces, area):
    return polygonal_area(
        shapely.union_all(
            shapely.intersection(shapely.polygons(vertices[faces, :2]), area)
        )
    )


def _keeps_lower_route(soffit, floor, axis, area, clearance):
    points, a, b = surface_overlay(soffit, floor, area)
    if not len(points):
        return False
    gaps = face_height(soffit, a, points) - face_height(floor, b, points)
    valid = np.setdiff1d(b, b[gaps < clearance - CONTACT_TOLERANCE_M])
    occupied = _coverage(floor.vertices, floor.triangles[valid], area)
    return (
        axis.difference(occupied.buffer(CONTACT_TOLERANCE_M)).length
        <= CONTACT_TOLERANCE_M
    )


def _fits_below(soffit, floor, area, clearance):
    points, a, b = surface_overlay(soffit, floor, area)
    return len(points) and np.all(
        face_height(soffit, a, points)
        >= face_height(floor, b, points) + clearance - CONTACT_TOLERANCE_M
    )


def _pavement(world):
    return indexed_surface_elevations(world["road"])


def _ground_pavement(world):
    return indexed_surface_elevations(world.ground_pavement("road"))


def _keeps_road_headroom(world, road):
    inside = road.footprint.buffer(-ROAD_DECK_GUARD_WIDTH_M)
    ceiling, _ = _surface(world, "bridge deck", inside, underside=True)
    if ceiling is None:
        return True
    points, a, b = surface_overlay(road.top, ceiling, inside)
    gaps = face_height(ceiling, b, points) - face_height(road.top, a, points)
    above = np.unique(b[gaps > CONTACT_TOLERANCE_M])
    return np.all(
        gaps[np.isin(b, above)] >= DEFAULT_ROAD_CLEARANCE_M - CONTACT_TOLERANCE_M
    )


def _unjoined(deck, axis, pavement, grade):
    carried = axis.intersection(deck.footprint)
    if carried.geom_type != "LineString" or carried.is_empty:
        return False
    edge = shapely.get_coordinates(carried)[[0, -1]]
    stations = shapely.line_locate_point(axis, shapely.points(edge)) + [-0.4, 0.4]
    if stations.min() <= 0 or stations.max() >= axis.length:
        return False
    approaches = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
    height = pavement(approaches)
    return bool(
        np.any(
            ~np.isfinite(height)
            | (np.abs(deck.height(edge) - height) > DECK_END_STEP_M + 0.4 * grade)
        )
    )


def ground_port_heights(axis, native, assembled):
    points = np.asarray(axis.coords)
    ports = points[[0, -1]]
    outward = ports - points[[1, -2]]
    outward /= np.linalg.norm(outward, axis=1)[:, None]

    def height(xy):
        closest = np.linalg.norm(xy[:, None] - ports, axis=2).argmin(axis=1)
        step = 0.002 * outward[closest]
        near, far = assembled(xy + step), assembled(xy + 2 * step)
        fitted = native(xy)
        present = np.isfinite(near) & np.isfinite(far)
        fitted[present] = 2 * near[present] - far[present]
        return fitted

    return height


@dataclass(frozen=True)
class RoadOverpassReplacement:
    fit: Callable[..., FittedRoadConnection | None]
    connection: FittedRoadConnection
    axis: shapely.LineString
    maximum_grade: float
    rail_axes: tuple
    lower_roads: tuple
    port_heights: tuple[float, ...]

    def rejoin(self, baseline, assembled):
        tie = ground_port_heights(
            self.axis, _ground_pavement(baseline), _ground_pavement(assembled)
        )
        connection = self.fit(
            tie, ground_pavement=Mesh(*assembled.ground_pavement("road"))
        )
        if connection is None:
            return None
        ports = tuple(tie(np.asarray(self.axis.coords)[[0, -1]]))
        revised = replace(self, connection=connection, port_heights=ports)
        return revised if revised.has_plausible_grade() else None

    def _profile(self):
        stations = np.linspace(
            0, self.axis.length, 1 + int(np.ceil(self.axis.length / PAVEMENT_STATION_M))
        )
        xy = shapely.get_coordinates(
            shapely.line_interpolate_point(self.axis, stations)
        )
        target = self.connection.road.height(xy)
        target[[0, -1]] = self.port_heights
        return stations, xy, target

    def _valid_grade(self, stations, height):
        return (
            np.isfinite(height).all()
            and np.max(np.abs(np.diff(height) / np.diff(stations)))
            <= self.maximum_grade
        )

    def has_plausible_grade(self):
        stations, _, height = self._profile()
        return self._valid_grade(stations, height)

    def accepts(self, world):
        if "road" not in world or "rail ballast" not in world:
            return False
        road = self.connection.road
        stations, xy, target = self._profile()
        pavement = _pavement(world)(xy, ceiling=target + PAVEMENT_SEAM_M)
        if (
            not self._valid_grade(stations, pavement)
            or not np.allclose(pavement, target, rtol=0, atol=PAVEMENT_SEAM_M)
            or not _keeps_road_headroom(world, road)
        ):
            return False
        soffit = Mesh(road.top.vertices - [0, 0, SLAB_DEPTH], road.top.triangles)
        rail, covered = _surface(world, "rail ballast", road.footprint)
        if (
            rail is None
            or any(
                axis.difference(covered.buffer(CONTACT_TOLERANCE_M)).length
                > CONTACT_TOLERANCE_M
                for axis in self.rail_axes
            )
            or not _fits_below(soffit, rail, road.footprint, RAIL_HEADROOM_M)
        ):
            return False
        for material, axis, area, clearance in self.lower_roads:
            floor, _ = _surface(
                world, material, area, at_grade=material in CARRIAGEWAY_MATERIALS
            )
            if floor is None or not _keeps_lower_route(
                soffit, floor, axis, area, clearance
            ):
                return False
        return True


def _lower_roads(source, layout):
    retained = layout.footprint.difference(
        layout.cuts.buffer(CONTACT_TOLERANCE_M, join_style="mitre")
    )
    for geometry, tags in source.road_bridge_context[1]:
        width = at_grade_width(tags)
        if width is None or not geometry.geom_type.endswith("LineString"):
            continue
        domain = (
            retained if tags.get("id") in layout.ground_sources else layout.footprint
        )
        crossing = geometry.intersection(domain)
        if crossing.length <= CONTACT_TOLERANCE_M:
            continue
        area = polygonal_area(route_area(geometry, width).intersection(domain))
        if not area.is_empty:
            clearance = LOWER_CLEARANCE.get(tags.get("class"), DEFAULT_ROAD_CLEARANCE_M)
            material = (
                path_material(tags)
                if tags.get("class") == "path"
                else carriageway_material(tags)
            )
            yield material, crossing, area, clearance


def road_overpass_replacements(source, world, viaducts, radius):
    decks = tuple(deck for deck in viaducts if isinstance(deck, Viaduct))
    if not decks or "road" not in world or "rail ballast" not in world:
        return
    if not hasattr(source, "road_terrain") or not hasattr(source, "viaduct_context"):
        return
    approaches = source.road_bridge_context[0]
    tracks = shapely.STRtree(source.surface_rail_lines)
    if not approaches or not len(tracks):
        return
    by_owner = {
        id(axis): (axis, tags)
        for name, axis, tags in chain(source.features, source.viaduct_context)
        if name == "transportation"
    }
    replaced = {
        (deck.outline_layer, deck.outline)
        for deck in world.architecture.bridge_networks
        if deck.outline is not None
    }
    occupied = shapely.union_all(
        [
            *world.architecture.building_footprints,
            *(
                area
                for name, area, _ in source.features
                if name in {"water", "waterway"}
            ),
        ]
    )
    pavement = _ground_pavement(world)
    ground = BridgeGround(source, *source.road_terrain.grid(radius))
    extent = shapely.box(-radius, -radius, radius, radius)
    for old in sorted(
        decks,
        key=lambda deck: (deck.outline_id or 0, deck.outline_layer, deck.footprint.wkb),
    ):
        if (old.outline_layer, old.footprint) in replaced or not len(
            tracks.query(old.footprint, "intersects")
        ):
            continue
        for layout, tags in grounded_ramp_layouts(old, by_owner, approaches, extent):
            axis = layout.axes[0]
            maximum_grade = GRADE_LIMITS[tags["class"]]
            if layout.footprint.intersection(occupied).area > 1e-6 or not _unjoined(
                old, axis, pavement, maximum_grade
            ):
                continue
            footprint = layout.footprint
            _, water = _surface(world, "water", footprint)
            if not water.is_empty:
                continue
            rails = tracks.geometries[tracks.query(footprint, "intersects")]
            courses = tuple(
                line
                for line in shapely.intersection(rails, footprint)
                if line.length > CONTACT_TOLERANCE_M
            )
            mesh, coverage = _surface(world, "rail ballast", footprint)
            if (
                mesh is None
                or not courses
                or any(
                    line.difference(coverage.buffer(CONTACT_TOLERANCE_M)).length
                    > CONTACT_TOLERANCE_M
                    for line in courses
                )
            ):
                continue
            sweep = rail_clearance_sweep(rails, footprint)
            lower = [(mesh, coverage.union(sweep), RAIL_HEADROOM_M)]
            local_roads = tuple(_lower_roads(source, layout))
            for _, _, area, clearance in local_roads:
                lower.append(
                    (
                        patch_mesh(area, ground.height, axis.coords[0], 2),
                        area,
                        clearance + BRIDGE_CLEARANCE_MARGIN_M,
                    )
                )
            upper = tuple(
                (
                    patch_mesh(area, deck.soffit, axis.coords[0], 2),
                    area,
                    DEFAULT_ROAD_CLEARANCE_M,
                )
                for deck in (
                    *decks,
                    *world.architecture.bridge_networks,
                    *world.architecture.road_bridges,
                )
                if deck is not old
                and (
                    area := polygonal_area(deck.footprint.intersection(footprint))
                ).area
                > 1e-6
            )
            fit = partial(
                fit_road_span,
                layout,
                tags,
                ground,
                cut_depth_m=2 * SLAB_DEPTH,
                occupied=occupied,
                lower=lower,
                upper=upper,
                replaces=old.footprint,
            )
            connection = fit(
                pavement, ground_pavement=Mesh(*world.ground_pavement("road"))
            )
            if connection is not None:
                replacement = RoadOverpassReplacement(
                    fit,
                    connection,
                    axis,
                    maximum_grade,
                    courses,
                    local_roads,
                    tuple(pavement(np.asarray(axis.coords)[[0, -1]])),
                )
                if replacement.has_plausible_grade():
                    yield replacement
