"""Line a hall extension and retain the paving beside a station shaft."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.architecture.transport.road_grade_contacts import (
    pavement_edge_profile,
    surface_index,
)
from outshine.architecture.transport.road_tunnels import wall_panels
from outshine.architecture.transport.stair_guards import (
    COMPACT_POST_WIDTH_M,
    draw_guard_run,
)
from outshine.architecture.transport.tunnel_guards import (
    RAMP_GUARD_OFFSET_M,
    exposed_wall_crests,
)
from outshine.architecture.transport.tunnel_lighting import (
    LENS_DEPTH_M,
    PEDESTRIAN_LIGHT_SPACING_M,
    ceiling_luminaires,
    draw_tunnel_luminaires,
    stair_approach_luminaires,
)
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers, add_polygon_cap, vertical_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.materials.palette import TUNNEL_LIGHT_LENS
from outshine.terrain.wall_ground import WallGround

from .platform_underpass import HEADROOM_M


@dataclass(frozen=True, slots=True, eq=False)
class ShaftSide:
    tread: np.ndarray
    crest: np.ndarray


def _shaft_side(stair, side, platform, mesh, index):
    treads, crests = [], []
    edges = stair.sections[:, side]
    for a, b, level in zip(edges[:-1], edges[1:], stair.heights, strict=True):
        edge = shapely.LineString([a, b]).intersection(platform.footprint)
        for part in shapely.get_parts(edge):
            if part.length <= CONTACT_TOLERANCE_M:
                continue
            profile = pavement_edge_profile(mesh, index, part)
            if profile is None:
                return None
            xyz = np.asarray(profile.coords)
            crest = np.stack((xyz[:-1], xyz[1:]), axis=1)
            tread = crest.copy()
            tread[:, :, 2] = level
            crests.extend(crest)
            treads.extend(tread)
    return ShaftSide(
        np.asarray(treads).reshape(-1, 2, 3), np.asarray(crests).reshape(-1, 2, 3)
    )


def shaft_sides(stair, platform, pavement):
    """Stop at the original island edge and use the new landing's actual lip."""
    v, f = pavement
    cells = v[f]
    mesh = Mesh(cells.reshape(-1, 3), np.arange(cells.size // 3).reshape(-1, 3))
    index = surface_index(mesh)
    sides = tuple(_shaft_side(stair, side, platform, mesh, index) for side in range(2))
    if any(side is None for side in sides):
        return None
    return sides


def _panels(meshes, line, low, high):
    if high - low <= CONTACT_TOLERANCE_M:
        return
    parts = shapely.get_parts(line)
    lines = parts[shapely.get_type_id(parts) == shapely.GeometryType.LINESTRING]
    if not len(lines):
        return
    xy = shapely.get_coordinates(shapely.get_segments(lines))
    if len(xy):
        edges = np.c_[xy, np.full(len(xy), low)].reshape(-1, 2, 3)
        vertical_faces(meshes, "station wall panel", edges, high)


def passage_lights(axis, floor, ceiling):
    """Recess the shared pedestrian fixtures only along the new passage."""

    def height(xy):
        return np.full(len(xy), ceiling + LENS_DEPTH_M)

    mouth = shapely.Point(axis.coords[-1])
    lights = []
    for part in shapely.get_parts(axis.intersection(floor)):
        if part.geom_type != "LineString" or part.is_empty:
            continue
        if part.distance(mouth) <= CONTACT_TOLERANCE_M:
            if shapely.Point(part.coords[0]).distance(mouth) <= CONTACT_TOLERANCE_M:
                part = part.reverse()
            lights.extend(stair_approach_luminaires(part, height))
        else:
            lights.extend(ceiling_luminaires(part, height, PEDESTRIAN_LIGHT_SPACING_M))
    return tuple(lights)


def draw_enclosure(transfer, floor, hall, sides, pavement, lights=()):
    meshes = MeshBuffers()
    ceiling = hall.elevation + HEADROOM_M
    lining = floor
    if lights:
        draw_tunnel_luminaires(meshes, lights)
        v, f = meshes[TUNNEL_LIGHT_LENS]
        lenses = shapely.polygons(np.asarray(v)[np.asarray(f), :2])
        openings = shapely.union_all(lenses)
        if (
            not floor.covers(openings)
            or openings.area < shapely.area(lenses).sum() - CONTACT_TOLERANCE_M**2
        ):
            return None
        lining = floor.difference(openings)
    add_polygon_cap(
        meshes, "station passage ceiling", lining, lambda xy: ceiling, underside=True
    )
    # Existing piers line the corridor inside the buildings. Leave the hall
    # junction and the full width of the bottom tread open.
    occupied = shapely.union_all(
        [
            hall.footprint,
            transfer.stair.footprint,
            *(opening.owner.polygon for opening in transfer.openings),
        ]
    )
    exposed = floor.boundary.difference(occupied.buffer(CONTACT_TOLERANCE_M))
    _panels(meshes, exposed, hall.elevation, ceiling)
    # Close the plenum at a change of ceiling height, above both portals.
    seam = floor.boundary.intersection(hall.footprint.boundary, grid_size=1e-6)
    _panels(meshes, seam, ceiling, hall.ceiling)
    mouth = shapely.LineString(transfer.stair.ports[0].edge)
    for opening in transfer.openings:
        _panels(
            meshes, mouth.intersection(opening.owner.polygon), ceiling, opening.soffit
        )
    v, f = pavement
    seat = WallGround.from_triangles(v[f])
    for i, side in enumerate(sides):
        if not len(side.tread):
            continue
        wall_panels(
            meshes,
            side.tread,
            side.crest,
            reverse=i == 0,
            material="station wall panel",
        )
        for run in exposed_wall_crests(
            side.tread, side.crest, transfer.stair.footprint
        ):
            if not _guard(meshes, run, seat):
                return None
    meshes.pack()
    return meshes


def _guard(meshes, run, seat):
    # A rail end can cantilever over a skew platform boundary. The full
    # square under each post must still land on the fitted island.
    crest = np.asarray(run.coords)
    along = crest[-1, :2] - crest[0, :2]
    along /= np.linalg.norm(along)
    inward = along[::-1] * [-1, 1]
    stations = (crest[:, :2] - crest[0, :2]) @ along
    positions = crest.copy()
    positions[:, :2] -= RAMP_GUARD_OFFSET_M * inward
    posts = []
    draw_guard_run(
        meshes,
        stations,
        positions,
        np.broadcast_to(inward, (len(crest), 2)),
        stations,
        compact=True,
        post_seats=posts,
    )
    if not posts:
        return False
    corners = np.array([[-1, -1], [-1, 1], [1, 1], [1, -1]]) @ np.stack((along, inward))
    points = np.asarray([p for p, _ in posts])
    xy = points[:, None, :2] + COMPACT_POST_WIDTH_M / 2 * corners
    for base, point in zip(shapely.polygons(xy), points, strict=True):
        levels = seat.height_range(base)
        if (
            levels is None
            or max(abs(z - point[2]) for z in levels) > COMPACT_POST_WIDTH_M / 2
        ):
            return False
    return True
