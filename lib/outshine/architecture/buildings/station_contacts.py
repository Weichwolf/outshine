"""Verify both sides of stair contacts against emitted station triangles."""

import numpy as np
import shapely

from outshine.architecture.transport.road_grade_contacts import (
    pavement_edge_profile,
    surface_index,
)
from outshine.architecture.transport.walk_clearance import WALK_FINISH_ALLOWANCE_M
from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.face_windows import box_faces, scan_window_faces
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)
from outshine.terrain.ground_surface import WALK_MATERIALS

from .platform_underpass import HEADROOM_M, WALK_WIDTH_M


def _seated(surface, port, direction):
    """Check full edge coverage and every linear height interval on one side."""
    if surface is None:
        return False
    vertices, faces = surface
    edge = shapely.LineString(port.edge)
    tol = CONTACT_TOLERANCE_M
    window = scan_window_faces(vertices, faces, edge.buffer(tol).bounds)
    cells = vertices[faces[window]]
    # The same material may occur on other storeys and on both sides of
    # this edge. A tread cannot serve as evidence for its own landing.
    # A turning flight's end-to-end chord can be oblique to its toe.
    # Orient the edge normal with the flight, then measure from the actual rim.
    a, b = port.edge
    tangent = b - a
    normal = np.array([-tangent[1], tangent[0]], dtype=float)
    normal *= np.sign(normal @ direction)
    side = (cells[:, :, :2].mean(axis=1) - a) @ normal
    levels = cells[:, :, 2]
    owned = cells[
        (side > 0)
        & (levels.min(axis=1) <= port.elevation + tol)
        & (levels.max(axis=1) >= port.elevation - tol)
    ]
    if not len(owned):
        return False
    mesh = Mesh(owned.reshape(-1, 3), np.arange(owned.size // 3).reshape(-1, 3))
    profile = pavement_edge_profile(mesh, surface_index(mesh), edge)
    return profile is not None and bool(
        np.all(abs(np.asarray(profile.coords)[:, 2] - port.elevation) <= tol)
    )


def _treads_covered(surface, stair):
    """Require the full plan area of every tread at its own elevation."""
    vertices, faces = surface
    ids = scan_window_faces(vertices, faces, stair.footprint.bounds)
    cells = vertices[faces[ids]]
    tol = CONTACT_TOLERANCE_M
    for tread, z in zip(stair.treads, stair.heights, strict=True):
        flat = cells[np.all(abs(cells[:, :, 2] - z) <= tol, axis=1)]
        if not len(flat):
            return False
        panels = shapely.polygons(flat[:, :, :2])
        cover = shapely.union_all(panels[shapely.area(panels) > tol**2])
        if not cover.buffer(tol).covers(tread):
            return False
    return True


def verified_flight_contacts(meshes, stair):
    low, high = stair.ports
    along = np.subtract(high.point, low.point)
    treads = meshes.get(stair.material)
    return (
        _seated(meshes.get("station terrazzo"), low, -along)
        and _seated(treads, low, along)
        and _treads_covered(treads, stair)
        and _seated(treads, high, -along)
        and _seated(meshes.get("paving"), high, along)
    )


def panel_section(surface, origin, along, distance, tolerance):
    """Project only faces in the specified lateral strip into run and height."""
    if surface is None:
        return shapely.Polygon()
    v, f = surface
    delta = v[:, :2] - origin
    offset = delta @ (along[::-1] * [-1, 1])
    inside = np.abs(offset - distance) <= tolerance
    panels = np.c_[delta @ along, v[:, 2]][f[inside[f].all(axis=1)]]
    triangles = shapely.polygons(panels)
    return shapely.union_all(triangles[shapely.area(triangles) > CONTACT_TOLERANCE_M**2])


def verified_portal_returns(surface, stair, depth):
    """Check both gallery walls all the way to the first stair section."""
    low, high = stair.ports
    along = np.subtract(high.point, low.point)
    along /= np.linalg.norm(along)
    target = shapely.box(-depth, low.elevation, 0, low.elevation + HEADROOM_M)
    tol = CONTACT_TOLERANCE_M
    return all(
        panel_section(surface, corner, along, 0, tol).buffer(tol).covers(target)
        for corner in low.edge
    )


def verified_stair_contacts(meshes, concourse):
    return bool(concourse.branches) and all(
        verified_flight_contacts(meshes, branch.stair)
        and verified_portal_returns(
            meshes.get("station wall panel"),
            branch.stair,
            branch.approach.length - WALK_WIDTH_M / 2,
        )
        for branch in concourse.branches
    )


def hall_contact_failure(floor, panels, stairs, meshes):
    """Return the first missing physical witness in a fitted ground hall."""
    tol = CONTACT_TOLERANCE_M
    if not panels:
        return "missing hall pavement"
    cells = np.concatenate(panels)
    flat = cells[np.all(abs(cells[:, :, 2] - floor.elevation) <= tol, axis=1)]
    polygons = shapely.polygons(flat[:, :, :2])
    cover = shapely.union_all(polygons[shapely.area(polygons) > tol**2])
    if not cover.buffer(tol).covers(floor.footprint):
        return "incomplete level hall pavement"

    # Refitting a head at a platform can change the flight owner. Match
    # the two final lower ports by their complete edges, in either order.
    contacts = []
    opening = floor.edge.buffer(tol)
    for stair in stairs:
        low = min(stair.ports, key=lambda p: p.elevation)
        edge = shapely.LineString(low.edge)
        if abs(low.elevation - floor.elevation) <= tol and opening.covers(edge):
            contacts.append((edge, stair, low))
    if len(contacts) != 2 or not shapely.union_all(
        [edge for edge, *_ in contacts]
    ).buffer(tol).covers(floor.edge):
        return "unmatched hall stair edges"

    paving = cells.reshape(-1, 3), np.arange(cells.size // 3).reshape(-1, 3)
    for _, stair, low in contacts:
        # A switchback can put both ends on the same cross section.
        adjacent = stair.sections[1 if low is stair.ports[0] else -2]
        along = adjacent.mean(axis=0) - low.point
        if stair.material not in meshes:
            return "missing hall stair surface"
        treads = tuple(map(np.asarray, meshes[stair.material]))
        if not (
            _seated(paving, low, -along)
            and _seated(treads, low, along)
            and _treads_covered(treads, stair)
        ):
            return "unverified hall stair contact"
    return None


def transfer_obstructions(meshes, triangles, headroom, *, footprint=None):
    """Check retained faces over a walking surface, including vertical panels."""
    if not len(triangles):
        return ()
    tol = CONTACT_TOLERANCE_M
    bottom = triangles + [0, 0, tol]
    height = headroom - 2 * tol
    low = bottom.min(axis=(0, 1))
    high = bottom.max(axis=(0, 1)) + [0, 0, height]
    cut = ClearanceCut(bottom, height)
    # A pier may sit flush against the outside of the proposed corridor.
    interior = footprint.buffer(-tol) if footprint is not None else None
    blocked = []
    for name, (v, f) in meshes.items():
        if not len(f):
            continue
        nearby = box_faces(v, f, low, high)
        if not len(nearby):
            continue
        if interior is None:
            hit = cut.intersects_surface(v, nearby)
        else:
            hit = any(
                interior.intersects(piece)
                for piece in cut.occupied_projections(v[nearby])
            )
        if hit:
            blocked.append(name)
    return tuple(sorted(blocked))


def verified_walk_finish(meshes, ground_faces, stair, panels):
    """Verify the shared finish on the common refinement of both emitted layers."""
    tol = CONTACT_TOLERANCE_M
    treads = Mesh(panels.reshape(-1, 3), np.arange(panels.size // 3).reshape(-1, 3))
    low = np.r_[stair.sections.min(axis=(0, 1)), stair.heights[0]]
    high = np.r_[stair.sections.max(axis=(0, 1)), stair.heights[-1]]
    found = False
    for name in WALK_MATERIALS:
        if ground_faces.get(name) and name not in meshes:
            return False
        for span in ground_faces.get(name, ()):
            v, f = meshes[name]
            faces = box_faces(v, f[span], low, high)
            if not len(faces):
                continue
            cells = v[faces]
            walk = Mesh(cells.reshape(-1, 3), np.arange(cells.size // 3).reshape(-1, 3))
            xy, i, j = surface_overlay(treads, walk, stair.footprint)
            if not len(xy):
                continue
            finish = face_height(treads, i, xy) - face_height(walk, j, xy)
            if not np.all((finish >= -tol) & (finish <= WALK_FINISH_ALLOWANCE_M + tol)):
                return False
            found = True
    return found
