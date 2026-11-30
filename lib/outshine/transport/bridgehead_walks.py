"""Fit stairs from profiled bridge footways to clear, walkable ground."""

from dataclasses import dataclass
from math import ceil

import numpy as np
import shapely

from outshine.contracts import Mesh

from .bridge_junctions import BridgeJunction, patch_mesh
from .bridges import edge_guards
from .passage_pavement import MAXIMUM_GRADE, GroundSections
from .road_bridge_networks import face_height, surface_overlay
from .stair_guards import draw_stair_guards
from .stairs import Stairway, draw_suspended_stair, fit_counted_stairway
from .supports import SupportVolume, SupportVolumeBuilder
from .surface import close_surface

FOOTWAY_SLAB_DEPTH_M = 0.32
STAIR_WIDTH_M = 2.0
LANDING_DEPTH_M = 1.8
MAX_RISERS_PER_FLIGHT = 16
MAX_RISER_M = 0.18
GROUND_CONTACT_M = 3e-6
LANDING_CLEARANCE_M = 0.04


@dataclass(frozen=True, slots=True)
class BridgeheadWalk:
    stairs: tuple[Stairway, ...]
    platforms: tuple[BridgeJunction, ...]
    deck_edge: shapely.LineString
    ground_apron: shapely.Geometry
    supports: tuple[tuple[SupportVolume, Mesh], ...]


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


def _stairs_on_side(span, centre, direction, across, surface, support, blocked):
    def outline(lo, hi):
        return shapely.Polygon(
            centre
            + np.array([[lo, -1], [hi, -1], [hi, 1], [lo, 1]])
            @ np.stack((direction, across * STAIR_WIDTH_M / 2))
        )

    height = float(span.height(centre[None])[0])
    for depth in np.arange(6.0, 36.1, 1.5):
        footprint = outline(0, depth + LANDING_DEPTH_M)
        if blocked.intersection(footprint).area > 1e-7:
            continue
        terminal = centre + depth * direction
        edge = shapely.LineString(
            terminal + np.outer([-STAIR_WIDTH_M / 2, STAIR_WIDTH_M / 2], across)
        )
        ground_z = (
            float(surface.heights(shapely.get_coordinates(edge)).max())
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
        landing = _landing(apron, surface, support, edge, direction, ground_z)
        if landing is None:
            continue
        platforms = [BridgeJunction(apron, landing)]
        supports = []
        from_station, level = 0.0, height
        for lo, hi, _, z0, z1 in flights:
            if lo - from_station > 1e-6:
                area = outline(from_station, lo)
                mesh = patch_mesh(
                    area, lambda xy, z=level: np.full(len(xy), z), np.zeros(2), 2.0
                )
                if not _clear_terrain(mesh, support, area):
                    break
                platform = BridgeJunction(area, mesh)
                clear, footing = _platform_support(platform, surface, support)
                if not clear:
                    break
                if footing is not None:
                    supports.append(footing)
                platforms.append(platform)
            from_station, level = hi, z1
        else:
            contact = shapely.LineString(
                centre + np.outer([-STAIR_WIDTH_M / 2, STAIR_WIDTH_M / 2], across)
            )
            return BridgeheadWalk(
                stairs, tuple(platforms), contact, apron, tuple(supports)
            )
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
    return tuple(
        walk
        for side in (-1, 1)
        if (
            walk := _stairs_on_side(
                span,
                trunk[-1] + side * offset * across,
                direction,
                across,
                surface,
                support,
                blocked,
            )
        )
        is not None
    )


def draw_bridgehead_walk(meshes, walk):
    from types import SimpleNamespace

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
            edge_guards(meshes, platform.footprint, top, openings, all_edges=True)
    for stair in walk.stairs:
        draw_suspended_stair(meshes, stair, FOOTWAY_SLAB_DEPTH_M)
    draw_stair_guards(meshes, walk.stairs, walk.platforms, (walk.deck_edge,))
    for pole, foundation in walk.supports:
        for body in (pole.body, foundation):
            meshes.add("bridge deck", body.vertices, body.triangles)
