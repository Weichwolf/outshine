"""Geometry and fitted products from the local world assembly."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np
import shapely

from outshine.architecture.buildings.boarding_bridge import boarding_bridge
from outshine.architecture.buildings.station_wayfinding import signed_station_walls
from outshine.architecture.site_plan import ArchitecturePlan
from outshine.architecture.transport.motor_routes import MotorRoutes
from outshine.architecture.transport.paved_walk_routes import find_paved_walk
from outshine.architecture.transport.pavement_paint import painted_carriageway
from outshine.architecture.transport.walk_clearance import (
    WALK_FINISH_ALLOWANCE_M,
    WALK_HEADROOM_M,
)
from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.face_windows import face_window_filter, scan_window_faces
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PASSAGE_WIDTH_M,
    PAVED_WALK_MATERIALS,
    cut_terrain,
)
from outshine.terrain.support_products import SupportProducts

if TYPE_CHECKING:
    from shapely.geometry.base import BaseGeometry

    from outshine.architecture.transport.road_bridge_networks import RoadBridgeNetwork
    from outshine.architecture.transport.stair_guards import StairGuardSite
    from outshine.architecture.transport.viaducts import Viaduct
    from outshine.architecture.transport.walk_wall_guards import (
        RetainedWalkEdge,
        WalkGuardSite,
    )
    from outshine.terrain.wall_ground import WallGround
    from outshine.water.water_surface import WaterBody


def _receiving_walks(courses, receiver, point, radius):
    """Join a fitted course to a nearby destination on the same landing."""
    for course in courses:
        if course.dwithin(shapely.Point(point), radius):
            continue
        for index in (0, -1):
            if receiver.dwithin(shapely.get_point(course, index), radius):
                line = course if index == -1 else course.reverse()
                yield shapely.LineString([*line.coords, point])


@dataclass(frozen=True, slots=True)
class RejectedBridgeCap:
    source_id: int | None
    layer: int
    footprint: BaseGeometry


@dataclass(frozen=True, slots=True)
class UnfittedRouteSurface:
    source_id: int
    footprint: BaseGeometry
    material: str
    faces: slice


@dataclass(frozen=True, slots=True)
class ViaductSurface:
    deck: Viaduct
    faces: dict[str, slice]


@dataclass(frozen=True, slots=True)
class RoadBridgeSurface:
    network: RoadBridgeNetwork
    faces: dict[str, slice]
    piers: tuple[BaseGeometry, ...]


@dataclass(frozen=True, slots=True, eq=False)
class LocalGeometry(Mapping):
    geometry: MeshBuffers = field(default_factory=MeshBuffers)
    architecture: ArchitecturePlan = field(default_factory=ArchitecturePlan)
    support: SupportProducts = field(default_factory=SupportProducts)
    channel_approaches: tuple[WaterBody, ...] = ()
    unfitted_routes: tuple[UnfittedRouteSurface, ...] = ()
    viaduct_surfaces: tuple[ViaductSurface, ...] = ()
    road_bridge_surfaces: tuple[RoadBridgeSurface, ...] = ()

    def __getitem__(self, name):
        return self.geometry[name]

    def __iter__(self):
        return iter(self.geometry)

    def __len__(self):
        return len(self.geometry)

    def material_surfaces(self, *, markings=None):
        sections = self.support.ground_pavement_faces.get("road")
        if markings is None:
            markings = self.architecture.ground_road_markings
        for name, (vertices, faces) in self.geometry.items():
            if (
                name == "road"
                and sections
                and (markings or self.support.tram_road_panels)
            ):
                yield from painted_carriageway(
                    vertices, faces, sections, markings, self.support.tram_road_panels
                )
            elif name == "station wall panel":
                yield from signed_station_walls(vertices, faces, self.architecture)
            else:
                yield name, vertices, faces

    def concrete_fields(self, vertices, margin):
        if not self.support.concrete_panels or vertices is not self["sidewalk"][0]:
            return margin
        # Crossing fits can replace and reorder the original landing triangles.
        points, faces = self.ground_pavement("sidewalk")
        panels = self.support.concrete_panels
        index = shapely.STRtree([piece.footprint for piece in panels])
        centres = shapely.points(points[faces, :2].mean(axis=1))
        hits, owners = index.query(centres, predicate="within")
        if not len(hits):
            return margin
        fields = np.zeros((len(vertices), 2), dtype="f4")
        if margin is not None:
            fields[:, 0] = margin
        order = np.argsort(owners)
        for group in np.split(order, np.flatnonzero(np.diff(owners[order])) + 1):
            piece = panels[owners[group[0]]]
            ids = np.unique(faces[hits[group]])
            fields[ids, 1] = piece.weights(points[ids]) @ piece.panel_stations
        return fields

    def boarding_bridge(self, stop, door_index, *, headroom=WALK_HEADROOM_M):
        """Deploy one stopped-car threshold without changing static geometry."""
        if not any(
            stop is candidate
            for platform in self.architecture.surface_platforms
            for candidate in platform.stops
        ):
            raise ValueError("stop does not belong to this scene")
        return boarding_bridge(
            self, stop.doors[door_index], stop.landings[door_index], headroom=headroom
        )

    def ground_pavement(self, material):
        sections = self.support.ground_pavement_faces.get(material)
        if not sections:
            return np.empty((0, 3)), np.empty((0, 3), dtype=int)
        vertices, faces = map(np.asarray, self.geometry[material])
        return vertices, np.concatenate([faces[part] for part in sections])

    def ground_pavement_mesh(self, materials):
        triangles = [
            vertices[faces]
            for material in materials
            for vertices, faces in (self.ground_pavement(material),)
            if len(faces)
        ]
        points = (
            np.concatenate(triangles).reshape(-1, 3) if triangles else np.empty((0, 3))
        )
        return Mesh(points, np.arange(len(points)).reshape(-1, 3))

    def linked_walk_surfaces(self):
        """Ground panels carrying the swept walk from road to building."""
        lines = [
            crossing.connected_course
            for crossing in self.architecture.ground_crosswalks
            if crossing.connected_course is not None
        ]
        for front in self.architecture.building_entrances.values():
            if not front.upper and front.walk is not None:
                lines.extend(front.walk.courses)
        if not lines:
            return
        radius = PASSAGE_WIDTH_M / 2
        bounds = shapely.bounds(lines)
        nearby = face_window_filter(bounds[:, :2] - radius, bounds[:, 2:] + radius)
        walk = shapely.union_all(lines).buffer(radius)
        shapely.prepare(walk)
        for material in (*PAVED_WALK_MATERIALS, "road"):
            vertices, faces = self.ground_pavement(material)
            if len(faces):
                faces = faces[nearby(vertices, faces)]
                panels = shapely.polygons(vertices[faces, :2])
                faces = faces[shapely.intersects(walk, panels)]
                if len(faces):
                    yield vertices, faces

    def motor_routes(self, source, *, headroom):
        """Augment source motor travel with supported compact-vehicle turns."""
        if not np.isfinite(headroom) or headroom <= WALK_FINISH_ALLOWANCE_M:
            raise ValueError("headroom must exceed the floor contact allowance")

        def clear(floor, swept):
            blocked = self._pavement_obstructions([floor], swept, headroom)
            return swept.disjoint(blocked)

        return MotorRoutes(
            source.transport_graph, source.metric, self.support.traffic_courses,
            self.ground_pavement("road"), clear
        )

    def _pavement_obstructions(self, surfaces, allowed, headroom):
        # Start above the pavement finish. Clip each obstacle against the
        # local sloping floor before reserving any of its footprint.
        floor = np.concatenate(surfaces)
        panels = shapely.polygons(floor[:, :, :2])
        floor = floor[
            (shapely.area(panels) > CONTACT_TOLERANCE_M**2)
            & shapely.intersects(panels, allowed)
        ]
        if not len(floor):
            return shapely.Polygon()
        contact = WALK_FINISH_ALLOWANCE_M
        floor[:, :, 2] += contact
        sweep = ClearanceCut(floor, headroom - contact)
        blocked = []
        for vertices, faces in self.geometry.values():
            if not len(faces):
                continue
            vertices, faces = np.asarray(vertices), np.asarray(faces)
            nearby = scan_window_faces(vertices, faces, allowed.bounds)
            blocked.extend(sweep.occupied_projections(vertices[faces[nearby]]))
        # Centreline erosion later expands the domain by the contact tolerance.
        # Buffer before union so coincident vertical faces and slivers
        # enter the overlay as areas, even when their projections collapse.
        return shapely.union_all(
            shapely.buffer(blocked, 2 * CONTACT_TOLERANCE_M), grid_size=1e-6
        )

    def paved_walk_route(
        self,
        start,
        finish,
        window,
        *,
        width,
        maximum_grade,
        maximum_crossfall=None,
        headroom=WALK_HEADROOM_M,
        maximum_sites=65_536,
        maximum_traces=4_096,
    ):
        """Trace a walk in the caller's eligible window over built pavement."""
        if not np.isfinite(headroom) or headroom <= WALK_FINISH_ALLOWANCE_M:
            raise ValueError("headroom must exceed the floor contact allowance")
        bounds = window.bounds
        surfaces = []
        entries = []
        for passage in self.architecture.platform_passages:
            tunnel = passage.tunnel
            if tunnel is None or not any(
                line.intersects(window) for line in tunnel.exit_walks
            ):
                continue
            # Only the fitted street threshold joins the ground network.
            # The rest of the passage may run beneath a different road.
            vertices, faces = crop_triangles(*tunnel.threshold, bounds)
            surfaces.append(vertices[faces])
            entries.extend(tunnel.exit_walks)
        for contact in self.support.rail_walk_contacts:
            vertices, faces = crop_triangles(
                contact.vertices, contact.triangles, bounds
            )
            surfaces.append(vertices[faces])
        walks = [
            walk
            for plan in self.architecture.passage_walks
            for walk in (plan, *plan.side_returns)
            if walk.footprint.intersects(window)
        ]
        if walks:
            upper = shapely.union_all(
                [walk.footprint for walk in walks], grid_size=1e-7
            )
            for walk in walks:
                surfaces.append(walk.floor.vertices[walk.floor.triangles])
                entries.append(walk.course)
                # A fitted approach ends at the seam, before the junction
                # centre. Continue its end tangents through adjoining paving.
                points = np.asarray(walk.course.coords).copy()
                ends = points[[0, -1]]
                tangents = ends - points[[1, -2]]
                tangents /= np.linalg.norm(tangents, axis=1)[:, None]
                extension = (
                    np.asarray([start, finish])[None] - ends[:, None]
                ) @ tangents[:, :, None]
                points[[0, -1]] += np.maximum(0, extension.max(axis=1)) * tangents
                entries.append(shapely.LineString(points))
        for material in (*PAVED_WALK_MATERIALS, "road"):
            vertices, faces = crop_triangles(*self.ground_pavement(material), bounds)
            if walks and material in PAVED_WALK_MATERIALS:
                vertices, faces = cut_terrain(vertices, faces, upper)
            surfaces.append(vertices[faces])
        walking = np.concatenate(surfaces[:-1])
        panels = shapely.polygons(walking[:, :, :2])
        crossings = tuple(
            crossing
            for crossing in self.architecture.ground_crosswalks
            if crossing.footprint.intersects(window)
        )
        allowed = shapely.union_all(
            [
                *panels[shapely.area(panels) > CONTACT_TOLERANCE_M**2],
                *(crossing.footprint for crossing in crossings),
            ]
        ).intersection(window)
        courses = (
            self.architecture.station_sidewalks
            + tuple(
                crossing.connected_course
                for crossing in crossings
                if crossing.connected_course is not None
            )
            + tuple(
                line
                for footway in self.architecture.covered_footways
                if footway.footprint.intersects(window)
                for line in (footway.course, *footway.connections)
            )
        )
        # Paving under a stoop supports its steps but cannot serve as a through route.
        extensions = []
        for front in self.architecture.building_entrances.values():
            if front.stairs is None or not front.approach.intersects(window):
                continue
            allowed = allowed.difference(front.stairs)
            if front.walk is not None:
                courses += front.walk.courses
            for point in (start, finish):
                if not front.approach.covers(shapely.Point(point)):
                    continue
                extensions.extend(_receiving_walks(courses, front.approach, point, width / 2))
        rail_guides = tuple(
            line for line in self.support.rail_walk_guides if line.intersects(window)
        )
        for guide in rail_guides:
            for point in (start, finish):
                if guide.dwithin(shapely.Point(point), width / 2):
                    extensions.extend(_receiving_walks(courses, guide, point, width / 2))
        if not allowed.is_empty:
            allowed = allowed.difference(
                self._pavement_obstructions(surfaces, allowed, headroom)
            )
        vertices = np.concatenate(surfaces).reshape(-1, 3)
        surface = Mesh(vertices, np.arange(len(vertices)).reshape(-1, 3))
        return find_paved_walk(
            surface,
            allowed,
            start,
            finish,
            width=width,
            maximum_grade=maximum_grade,
            maximum_crossfall=maximum_crossfall,
            maximum_sites=maximum_sites,
            maximum_traces=maximum_traces,
            verified_guides=(*courses, *entries, *extensions),
            guides=(
                *(
                    line
                    for hall in self.architecture.hall_concourses
                    for line in hall.walk_guides(start, finish)
                ),
                *rail_guides,
                *(crossing.course for crossing in crossings),
                *(
                    approach.course
                    for approach in self.architecture.relative_walk_approaches
                    if approach.footprint.intersects(window)
                ),
                *(
                    guide
                    for floor in self.architecture.relative_walk_ramps
                    if floor.footprint.intersects(window)
                    for guide in (floor.route.line, floor.receiving_branch)
                    if guide is not None
                ),
            ),
        )

    def raised_pavement(self):
        for material, faces in self.support.raised_pavement_faces.items():
            vertices, topology = self.geometry[material]
            yield vertices, topology[faces]


@dataclass(frozen=True, slots=True)
class GroundContactFit:
    ground_stairs: Sequence
    bridge_walks: Sequence
    building_forms: Sequence
    architecture: ArchitecturePlan
    support: SupportProducts
    approaches: Sequence
    carried: Mapping
    track_paving: BaseGeometry
    crossings: Sequence
    openings: BaseGeometry
    walk_edges: dict[int, list[BaseGeometry]]
    wall_ground: WallGround | None
    retained_walk_edges: tuple[RetainedWalkEdge, ...]
    walk_guard_sites: tuple[WalkGuardSite, ...]
    stair_guard_site: StairGuardSite
    rail_decks: Sequence
    rail_deck_switches: Mapping
    rail_approaches: Mapping
    rail_head_replacements: Mapping
    junctions: Sequence
    revised_viaducts: Mapping
    channel_approaches: tuple[WaterBody, ...]
    water_footprint: BaseGeometry
    station_earthworks: tuple = ()
