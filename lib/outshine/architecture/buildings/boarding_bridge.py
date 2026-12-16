"""Deploy a walking surface from a stopped car to the fitted platform."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.road_grade_contacts import (
    pavement_edge_profile,
    pavement_seam_step,
    surface_index,
)
from outshine.architecture.transport.walk_clearance import WALK_HEADROOM_M
from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M as TOL
from outshine.geometry.surface_overlay import face_height
from outshine.terrain.ground_surface import PASSAGE_WIDTH_M

from .boarding_pads import MAXIMUM_CROSSFALL
from .station_stops import DOOR_WIDTH_M, STEP_REACH_M
from .surface_platforms import BOARDING_SEAT_OVERLAP_M


@dataclass(frozen=True, slots=True)
class BoardingBridge:
    surface: Mesh
    end: np.ndarray


def _fold(paving, reach, edge):
    """Bound both leaf slopes at every vertex of the clipped paving."""
    y, z = edge[:, 1:].T
    strips = shapely.box(0, y[:-1], reach, y[1:])
    index = surface_index(paving)
    strip, face = index.query(strips, "intersects")
    cells = shapely.intersection(strips[strip], index.geometries[face])
    xy, owner = shapely.get_coordinates(cells, return_index=True)
    height = face_height(paving, face[owner], xy)
    x, lateral = xy.T
    back = np.interp(lateral, y, z)
    # Each leaf must clear the paving. Include the opposite contact
    # in each bound even when the gap contains no paving.
    near = x > TOL
    far = reach - x > TOL
    a = max(0, z.max() / reach, (height[near] / x[near]).max(initial=0))
    b = max(
        0,
        -z.min() / reach,
        ((height[far] - back[far]) / (reach - x[far])).max(initial=0),
    )
    if max(a, b) > MAXIMUM_GRADE:
        return
    # Give each leaf a slight positive clearance above the paving.
    # Otherwise an entire strip can coincide with the underlying finish.
    a, b = np.minimum([a + 0.001, b + 0.001], MAXIMUM_GRADE)
    ridge = (z + b * reach) / (a + b)
    if ridge.min() <= TOL or ridge.max() >= reach - TOL:
        return
    return np.c_[ridge, y, a * ridge]


def boarding_bridge(scene, door, landing, *, headroom=WALK_HEADROOM_M):
    """Return only the deployed top for one door, leaving the running way clear."""
    normal = landing[:2] - door[:2]
    reach = np.linalg.norm(normal)
    if (
        not BOARDING_SEAT_OVERLAP_M < reach <= STEP_REACH_M + TOL
        or not np.isfinite(headroom)
        or headroom <= TOL
    ):
        return
    normal /= reach
    frame = np.stack([normal, normal[::-1] * [-1, 1]])
    # Reserve the full turning disk centred on the rectangular pad.
    spare = (DOOR_WIDTH_M - PASSAGE_WIDTH_M) / 2
    for extra in np.linspace(0, spare, 5):
        bridge = _deploy(scene, door, landing, frame, reach + extra, headroom)
        if bridge is not None:
            return bridge


def _deploy(scene, door, landing, frame, reach, headroom):
    half = PASSAGE_WIDTH_M / 2
    end = door[:2] + reach * frame[0]
    bounds = (
        shapely.LineString([door[:2], end])
        .buffer(half, cap_style="flat")
        .buffer(BOARDING_SEAT_OVERLAP_M)
        .bounds
    )
    if "paving" not in scene:
        return
    v, f = scene["paving"]
    ids = scan_window_faces(v, f, bounds)
    xyz = v[f[ids]] - door
    xyz[:, :, :2] = xyz[:, :, :2] @ frame.T
    # Exclude distinct storeys from the contact profile. All storeys
    # participate in the clearance sweep below.
    band = MAXIMUM_GRADE * reach + TOL
    xyz = xyz[
        (xyz[:, :, 2].min(axis=1) <= band)
        & (xyz[:, :, 2].max(axis=1) >= -band)
        & (shapely.area(shapely.polygons(xyz[:, :, :2])) > TOL**2)
    ]
    if not len(xyz):
        return
    paving = Mesh(xyz.reshape(-1, 3), np.arange(len(xyz) * 3).reshape(-1, 3))
    # A single line of contact on the edge of a void is insufficient.
    nominal = np.linalg.norm(landing[:2] - door[:2])
    seat = shapely.box(
        nominal - BOARDING_SEAT_OVERLAP_M, -half, reach + BOARDING_SEAT_OVERLAP_M, half
    )
    panels = shapely.polygons(xyz[:, :, :2])
    if not shapely.union_all(panels).buffer(TOL).covers(seat):
        return
    index = surface_index(paving)
    if reach > nominal + TOL:
        overlap = pavement_edge_profile(
            paving, index, shapely.LineString([[nominal, 0], [reach, 0]])
        )
        if overlap is None or abs(overlap.coords[0][2] + door[2] - landing[2]) > TOL:
            return
    seam = shapely.LineString([[reach, -half], [reach, half]])
    profile = pavement_edge_profile(paving, index, seam)
    if profile is None:
        return
    edge = np.asarray(profile.coords)
    level = np.interp(0, edge[:, 1], edge[:, 2]) + door[2]
    if np.linalg.norm(end - landing[:2]) < TOL and abs(level - landing[2]) > TOL:
        return
    fold = _fold(paving, reach, edge)
    if fold is None:
        return
    sill = np.zeros_like(edge)
    sill[:, 1] = edge[:, 1]
    points = np.stack([sill, fold, edge], axis=1).reshape(-1, 3)
    base = 3 * np.arange(len(edge) - 1)
    faces = (
        base[:, None, None] + np.array([[0, 1, 4], [0, 4, 3], [1, 2, 5], [1, 5, 4]])
    ).reshape(-1, 3)
    gradients = _face_gradients(points[:, :2], faces, points[:, 2])
    if np.any(abs(gradients) > [MAXIMUM_GRADE, MAXIMUM_CROSSFALL]):
        return
    step = pavement_seam_step(paving, Mesh(points, faces), seam)
    if step is None or step > TOL:
        return
    points[:, :2] = points[:, :2] @ frame
    mesh = Mesh(points + door, faces)
    body = ClearanceCut(mesh.vertices[faces] + [0, 0, TOL], headroom - TOL)
    for vertices, triangles in scene.values():
        if len(triangles):
            nearby = scan_window_faces(vertices, triangles, bounds)
            if body.intersects_surface(vertices, triangles[nearby]):
                return
    return BoardingBridge(mesh, np.r_[end, level])
