"""Fit rain canopies to accepted access landings."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.architecture.transport.bridges import slab
from outshine.architecture.transport.bus_platforms import PEDESTRIAN_HEADROOM_M
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .building_envelope import exposed_wall
from .entrances import APPROACH_WALL_GAP_M, STREET_STOREY_M, _entry_strip, edge_frame

CANOPY_WIDTH_M = 1.90
CANOPY_PROJECTION_M = 1.20
CANOPY_SOCKET_M = 0.08
CANOPY_THICKNESS_M = 0.12
CANOPY_CROSSFALL = 0.025
CANOPY_MATERIAL = "bridge structural concrete"


@dataclass(frozen=True, slots=True)
class EntranceCanopy:
    footprint: shapely.Polygon
    mesh: Mesh


def fit_entrance_canopy(form, front, top, neighbours, overhead, clearances):
    if not front.ramp:
        return None
    corners = np.asarray(shapely.orient_polygons(form.polygon).exterior.coords)
    a, b = corners[front.side : front.side + 2]
    length, axis, normal = edge_frame(a, b)
    half = CANOPY_WIDTH_M / 2
    if not half < front.station < length - half:
        return None
    point = a + front.station * axis
    exposed = _entry_strip(point, axis, normal, 0, CANOPY_PROJECTION_M, CANOPY_WIDTH_M)
    if (
        not front.approach.buffer(APPROACH_WALL_GAP_M + CONTACT_TOLERANCE_M).covers(
            exposed
        )
        or overhead.query(exposed, "intersects").size
    ):
        return None
    underside = max(front.sill, front.ground) + PEDESTRIAN_HEADROOM_M
    rim = underside + CANOPY_THICKNESS_M + CANOPY_CROSSFALL * CANOPY_WIDTH_M
    if rim >= top:
        return None
    bearing = shapely.box(front.station - half, underside, front.station + half, rim)
    visible = exposed_wall(a, b, underside, rim, neighbours)
    if visible is not None and not visible.covers(bearing):
        return None
    socket = _entry_strip(
        point, axis, normal, -CANOPY_SOCKET_M, -CONTACT_TOLERANCE_M, CANOPY_WIDTH_M
    )
    if not form.polygon.covers(socket):
        return None
    footprint = _entry_strip(
        point, axis, normal, -CANOPY_SOCKET_M, CANOPY_PROJECTION_M, CANOPY_WIDTH_M
    )
    centre = rim - CANOPY_CROSSFALL * half

    def roof(xy):
        return centre - ((xy - point) @ axis) * CANOPY_CROSSFALL

    meshes = MeshBuffers()
    slab(meshes, CANOPY_MATERIAL, footprint, roof, CANOPY_THICKNESS_M)
    vertices, faces = map(np.asarray, meshes[CANOPY_MATERIAL])
    if any(clearance.intersects_surface(vertices, faces) for clearance in clearances):
        return None
    return EntranceCanopy(exposed, Mesh(vertices, faces))


def plan_entrance_canopies(
    forms, fronts, eaves, neighbours, tags, reserved, clearances
):
    if not any(front.ramp for front in fronts.values()):
        return {}
    overhead = shapely.STRtree(tuple(reserved))
    canopies = {}
    for index, front in fronts.items():
        if any(
            tags[index].get(key) not in (None, "no", False)
            for key in ("heritage", "historic")
        ):
            continue
        form = forms[index]
        canopy = fit_entrance_canopy(
            form,
            front,
            min(eaves[index], form.bottom + STREET_STOREY_M),
            neighbours[index],
            overhead,
            clearances,
        )
        if canopy is not None and not any(
            other.footprint.intersects(canopy.footprint) for other in canopies.values()
        ):
            canopies[form.polygon] = canopy
    return canopies
