"""Fit stairs from profiled bridge footways to clear, walkable ground."""

from dataclasses import dataclass, field
from math import ceil
from types import SimpleNamespace

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.ground_surface import indexed_surface_elevations

from .bridge_junctions import BridgeJunction, patch_mesh
from .bridges import edge_guards
from .heights import _face_gradients
from .passage_pavement import MAXIMUM_GRADE, GroundSections
from .stair_guards import draw_stair_guards
from .stairs import Stairway, draw_suspended_stair, fit_counted_stairway
from .supports import SupportVolume, SupportVolumeBuilder
from .surface import _sorted_boundary, close_surface

FOOTWAY_SLAB_DEPTH_M = 0.32
STAIR_WIDTH_M = 2.0
LANDING_DEPTH_M = 1.8
MAX_RISERS_PER_FLIGHT = 16
MAX_RISER_M = 0.18
GROUND_CONTACT_M = 3e-6
LANDING_CLEARANCE_M = 0.04
TURN_LANDING_DEPTH_M = 2.5
WALK_HEADROOM_M = 2.0
RAMP_FOOTING_DEPTH_M = 0.4
RAMP_RAIL_DROP_M = 0.5


@dataclass(frozen=True, slots=True)
class BridgeheadWalk:
    stairs: tuple[Stairway, ...]
    platforms: tuple[BridgeJunction, ...]
    deck_edge: shapely.LineString
    ground_apron: shapely.Geometry
    supports: tuple[tuple[SupportVolume, Mesh], ...]
    ramp: SupportVolume | None = None
    ground_exit: shapely.LineString = field(kw_only=True)

    @property
    def footprint(self):
        return shapely.union_all(
            [part.footprint for part in (*self.stairs, *self.platforms)]
        )

    def floors(self):
        yield from (_panel(stair) for stair in self.stairs)
        yield from (platform.mesh for platform in self.platforms)


def _flight_layout(start, end, depth, drop):
    count = ceil(drop / MAX_RISER_M)
    flights = ceil(count / MAX_RISERS_PER_FLIGHT)
    if not 1 <= flights <= 3:
        return ()
    counts = np.diff(np.round(np.linspace(0, count, flights + 1)).astype(int))
    going = float(np.clip(0.63 - 2 * drop / count, 0.27, 0.39))
    lengths = counts * going + going
    required = lengths.sum() + (flights - 1) * LANDING_DEPTH_M
    if required > depth:
        return ()
    remaining = depth - required
    level = np.r_[start, start - np.cumsum(counts) * (drop / count)]
    level[-1] = end
    station = np.cumsum(np.r_[remaining, lengths[:-1] + LANDING_DEPTH_M])
    return tuple(
        zip(station, station + lengths, counts, level[:-1], level[1:], strict=True)
    )


def _panel(stair):
    xy = np.stack((stair.sections[:-1], stair.sections[1:]), axis=1).reshape(-1, 2)
    triangles = (
        4 * np.arange(len(stair.heights))[:, None] + [0, 1, 3, 0, 3, 2]
    ).reshape(-1, 3)
    return Mesh(np.c_[xy, np.repeat(stair.heights, 4)], triangles)


def _clear_terrain(mesh, ground, footprint):
    xy, a, b = surface_overlay(mesh, ground, footprint)
    if not len(xy):
        return False
    return (
        np.min(face_height(mesh, a, xy) - face_height(ground, b, xy))
        >= -GROUND_CONTACT_M
    )


def _landing(footprint, surface, deck, edge, direction, height):
    start = shapely.get_coordinates(edge).mean(axis=0)

    def prior(xy):
        distance = (xy - start) @ direction
        seam = xy - distance[:, None] * direction
        lift = height - surface.heights(seam)
        return surface.heights(xy) + lift * np.clip(
            1 - distance / LANDING_DEPTH_M, 0, 1
        )

    mesh = patch_mesh(
        footprint, prior, np.zeros(2), 0.8, breaks=surface.breaks_in(footprint)
    )
    xy = mesh.vertices[mesh.triangles, :2]
    dz = (
        mesh.vertices[mesh.triangles[:, 1:], 2]
        - mesh.vertices[mesh.triangles[:, :1], 2]
    )
    gradient = np.linalg.solve(xy[:, 1:] - xy[:, :1], dz[..., None])[..., 0]
    if (
        not np.isfinite(mesh.vertices).all()
        or np.linalg.norm(gradient, axis=1).max() > MAXIMUM_GRADE
    ):
        return None
    return mesh if _clear_terrain(mesh, deck, footprint) else None


def _platform_support(platform, ground, support):
    centre = platform.footprint.centroid
    floor = ground.heights(shapely.get_coordinates(centre))[0]
    vertices = platform.mesh.vertices.copy()
    vertices[:, 2] -= FOOTWAY_SLAB_DEPTH_M
    if vertices[0, 2] - floor < 0.25:
        return True, None
    underside = Mesh(vertices, platform.mesh.triangles)
    body, _ = SupportVolumeBuilder(support, underside).build(
        centre.buffer(0.4, quad_segs=2), minimum_height_m=0.1
    )
    return (
        (False, None)
        if body is None
        else (
            True,
            (body, close_surface(body.lower_contact, 0.8)),
        )
    )


def _rotation(angle):
    angle = np.deg2rad(angle)
    return np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])


def _turn_geometry(centre, direction, across, angle):
    rotation = _rotation(angle)
    origin = centre + direction * TURN_LANDING_DEPTH_M
    endpoints = np.outer([-STAIR_WIDTH_M / 2, STAIR_WIDTH_M / 2], across)
    footprint = shapely.Polygon(
        np.vstack((centre + endpoints, origin + endpoints[::-1] @ rotation.T))
    )
    return origin, rotation @ direction, rotation @ across, footprint


def _platform(area, height, surface, support):
    mesh = patch_mesh(area, lambda xy: np.full(len(xy), height), np.zeros(2), 2.0)
    if not _clear_terrain(mesh, support, area):
        return None
    platform = BridgeJunction(area, mesh)
    valid, footing = _platform_support(platform, surface, support)
    return (platform, footing) if valid else None


def _stairs_on_side(
    span, centre, direction, across, surface, support, blocked, *, turn=0
):
    edge = shapely.LineString(
        centre + np.outer([-STAIR_WIDTH_M / 2, STAIR_WIDTH_M / 2], across)
    )
    height = float(span.height(centre[None])[0])
    entry = None
    if turn:
        centre, direction, across, area = _turn_geometry(
            centre, direction, across, turn
        )
        if not area.is_valid or blocked.intersection(area).area > 1e-7:
            return None
        entry = _platform(area, height, surface, support)
        if entry is None:
            return None

    def outline(lo, hi):
        return shapely.Polygon(
            centre
            + np.array([[lo, -1], [hi, -1], [hi, 1], [lo, 1]])
            @ np.stack((direction, across * STAIR_WIDTH_M / 2))
        )

    for depth in np.arange(6.0, 36.1, 1.5):
        footprint = outline(0, depth + LANDING_DEPTH_M)
        if blocked.intersection(footprint).area > 1e-7:
            continue
        terminal = centre + depth * direction
        landing_edge = shapely.LineString(
            terminal + np.outer([-STAIR_WIDTH_M / 2, STAIR_WIDTH_M / 2], across)
        )
        ground_z = (
            float(surface.heights(shapely.get_coordinates(landing_edge)).max())
            + LANDING_CLEARANCE_M
        )
        if not np.isfinite(ground_z) or height <= ground_z:
            continue
        flights = _flight_layout(height, ground_z, depth, height - ground_z)
        if not flights:
            continue
        stairs = tuple(
            fit_counted_stairway(
                shapely.LineString(centre + np.outer([lo, hi], direction)),
                STAIR_WIDTH_M,
                (z0, z1),
                int(count),
            )
            for lo, hi, count, z0, z1 in flights
        )
        if any(
            stair is None or not _clear_terrain(_panel(stair), support, stair.footprint)
            for stair in stairs
        ):
            continue
        apron = outline(depth, depth + LANDING_DEPTH_M)
        landing = _landing(apron, surface, support, landing_edge, direction, ground_z)
        if landing is None:
            continue
        platforms = [BridgeJunction(apron, landing)]
        supports = []
        if entry is not None:
            platforms.append(entry[0])
            if entry[1] is not None:
                supports.append(entry[1])
        from_station, level = 0.0, height
        for lo, hi, _, z0, z1 in flights:
            if lo - from_station > 1e-6:
                area = outline(from_station, lo)
                product = _platform(area, level, surface, support)
                if product is None:
                    break
                platform, footing = product
                if footing is not None:
                    supports.append(footing)
                platforms.append(platform)
            from_station, level = hi, z1
        else:
            return BridgeheadWalk(
                stairs,
                tuple(platforms),
                edge,
                apron,
                tuple(supports),
                ground_exit=shapely.LineString(
                    shapely.get_coordinates(landing_edge) + LANDING_DEPTH_M * direction
                ),
            )
    return None


def _clear_structure(walk, bank):
    if bank is None:
        return True
    for mesh in walk.floors():
        floor = mesh.vertices[mesh.triangles].copy()
        floor[:, :, 2] += GROUND_CONTACT_M
        opening = ClearanceCut(floor, WALK_HEADROOM_M - GROUND_CONTACT_M)
        if any(
            opening.intersects_surface(part.vertices, part.triangles)
            for part in (bank.steel, *bank.bearings)
        ):
            return False
    return True


def _ramp_mesh(span, start, end, surface):
    stations = np.r_[0, surface.end_breaks(*end), 1]
    start, end = (a + stations[:, None] * (b - a) for a, b in (start, end))
    vertices = np.stack((start, end), axis=1).reshape(-1, 2)
    height = np.column_stack((span.height(start), surface.heights(end))).ravel()
    faces = (
        np.arange(0, 2 * (len(stations) - 1), 2)[:, None] + [0, 1, 3, 0, 3, 2]
    ).reshape(-1, 3)
    if not np.isfinite(height).all():
        return None
    corners = vertices[faces]
    a, b = (corners[:, 1:] - corners[:, :1]).transpose(1, 0, 2)
    areas = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    if not ((areas > 1e-8).all() or (areas < -1e-8).all()):
        return None
    gradient = _face_gradients(vertices, faces, height)
    if (
        not np.isfinite(gradient).all()
        or np.linalg.norm(gradient, axis=1).max() > MAXIMUM_GRADE
    ):
        return None
    return Mesh(np.c_[vertices, height], faces)


def _ramp_access(span, centre, direction, across, surface, support, blocked, bank):
    width = np.array([-STAIR_WIDTH_M / 2, STAIR_WIDTH_M / 2])
    start = centre + np.outer(width, across)
    edge = shapely.LineString(start)
    orientations = (
        (0, 0),
        (0, -45),
        (0, 45),
        (-30, -30),
        (30, 30),
        (-45, -45),
        (45, 45),
    )
    for depth in (1.5, 2.0, 3.0, 4.0, 6.0):
        for heading, exit_angle in orientations:
            end = centre + depth * (_rotation(heading) @ direction)
            end = end + np.outer(width, _rotation(exit_angle) @ across)
            area = shapely.Polygon(np.vstack((start, end[::-1])))
            if not area.is_valid or blocked.intersection(area).area > 1e-7:
                continue
            mesh = _ramp_mesh(span, start, end, surface)
            if mesh is None or not _clear_terrain(mesh, support, area):
                continue
            soil = Mesh(
                support.vertices - [0, 0, RAMP_FOOTING_DEPTH_M], support.triangles
            )
            fill, _ = SupportVolumeBuilder(soil, mesh).build(
                area, minimum_height_m=RAMP_FOOTING_DEPTH_M - GROUND_CONTACT_M
            )
            if fill is None:
                continue
            walk = BridgeheadWalk(
                (),
                (BridgeJunction(area, fill.upper_contact),),
                edge,
                area,
                (),
                ramp=fill,
                ground_exit=shapely.LineString(end),
            )
            if _clear_structure(walk, bank):
                return walk
    return None


def fit_bridgehead_walks(crossing, head, ground, support, protected):
    span, design = crossing.span, crossing.cantilever
    across = span.direction[::-1] * [-1, 1]
    trunk = np.asarray(head.roads[0].axes[-1].coords)
    direction = trunk[-2] - trunk[-1]
    direction /= np.linalg.norm(direction)
    surface = GroundSections(
        ground.vertices, ground.quads, ground.height, (head.terrain,)
    )
    blocked = shapely.union_all(
        [
            protected,
            head.upper_pavement,
            head.lower_pavement,
            *(p.footprint for p in head.piers),
        ]
    ).buffer(crossing.road_access.pier_lateral_reserve_m)
    offset = design.footway_inset + design.footway_m / 2
    if design.footway_m < STAIR_WIDTH_M:
        return ()
    walks = []
    for side in (-1, 1):
        centre = trunk[-1] + side * offset * across
        walk = _ramp_access(
            span,
            centre,
            direction,
            across,
            surface,
            support,
            blocked,
            head.cantilever_bank,
        )
        if walk is not None:
            walks.append(walk)
            blocked = blocked.union(walk.footprint)
            continue
        for angle in (0, -30, 30, -45, 45):
            walk = _stairs_on_side(
                span,
                centre,
                direction,
                across,
                surface,
                support,
                blocked,
                turn=angle,
            )
            if walk is not None and _clear_structure(walk, head.cantilever_bank):
                walks.append(walk)
                blocked = blocked.union(walk.footprint)
                break
    return tuple(walks)


def _draw_ramp(meshes, walk):
    ramp = walk.ramp
    cap = len(ramp.upper_contact.triangles)
    meshes.add("paving", ramp.body.vertices, ramp.body.triangles[:cap])
    meshes.add("bridge deck", ramp.body.vertices, ramp.body.triangles[cap:])
    exposed = (
        ramp.upper_contact.vertices[:, 2]
        - ramp.lower_contact.vertices[:, 2]
        - RAMP_FOOTING_DEPTH_M
    )
    if exposed.max() <= RAMP_RAIL_DROP_M:
        return
    boundary = ramp.upper_contact.vertices[
        _sorted_boundary(ramp.upper_contact.triangles)
    ]
    lines = shapely.linestrings(boundary[:, :, :2])
    index = shapely.STRtree(lines)
    heights = indexed_surface_elevations(
        (ramp.upper_contact.vertices, ramp.upper_contact.triangles)
    )

    def height(xy):
        z = heights(xy)
        absent = ~np.isfinite(z)
        if absent.any():
            points = shapely.points(xy[absent])
            ids = index.nearest(points)
            t = shapely.line_locate_point(lines[ids], points, normalized=True)
            a, b = boundary[ids, :, 2].T
            z[absent] = a + t * (b - a)
        return z

    edge_guards(
        meshes,
        shapely.orient_polygons(walk.ground_apron),
        SimpleNamespace(height=height),
        (walk.deck_edge, walk.ground_exit),
        all_edges=True,
    )


def draw_bridgehead_walk(meshes, walk):
    if walk.ramp is not None:
        _draw_ramp(meshes, walk)
        return
    openings = (
        walk.deck_edge,
        *(
            shapely.LineString(port.edge)
            for stair in walk.stairs
            for port in stair.ports
        ),
    )
    for platform in walk.platforms:
        surface = close_surface(platform.mesh, FOOTWAY_SLAB_DEPTH_M)
        count = len(platform.mesh.triangles)
        meshes.add("paving", surface.vertices, surface.triangles[:count])
        meshes.add("bridge deck", surface.vertices, surface.triangles[count:])
        if platform.footprint != walk.ground_apron:
            level = platform.mesh.vertices[0, 2]
            top = SimpleNamespace(height=lambda xy, z=level: np.full(len(xy), z))
            seams = (
                platform.footprint.boundary.intersection(
                    other.footprint.boundary, grid_size=1e-6
                )
                for other in walk.platforms
                if other is not platform
            )
            edge_guards(
                meshes,
                shapely.orient_polygons(platform.footprint),
                top,
                (*openings, *seams),
                all_edges=True,
            )
    for stair in walk.stairs:
        draw_suspended_stair(meshes, stair, FOOTWAY_SLAB_DEPTH_M)
    draw_stair_guards(meshes, walk.stairs, walk.platforms, (walk.deck_edge,))
    for pole, foundation in walk.supports:
        for body in (pole.body, foundation):
            meshes.add("bridge deck", body.vertices, body.triangles)
