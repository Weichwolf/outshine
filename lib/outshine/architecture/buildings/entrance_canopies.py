"""Fit rain canopies to accepted access landings."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.architecture.transport.bridges import slab
from outshine.architecture.transport.bus_platforms import PEDESTRIAN_HEADROOM_M
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.materials.palette import EXTERIOR_ENTRANCE_LIGHT_LENS

from .building_envelope import exposed_wall
from .entrances import APPROACH_WALL_GAP_M, STREET_STOREY_M, _entry_strip, edge_frame

CANOPY_WIDTH_M = 1.90
CANOPY_PROJECTION_M = 1.20
CANOPY_SOCKET_M = 0.08
CANOPY_THICKNESS_M = 0.12
CANOPY_CROSSFALL = 0.025
CANOPY_MATERIAL = "bridge structural concrete"
CANOPY_LIGHT_CD = 180.0
CANOPY_LIGHT_BEAM_DEG = 100.0
CANOPY_LIGHT_REACH_M = 4.5
LENS_HALF_WIDTH_M = 0.11
LENS_RECESS_M = 0.018


@dataclass(frozen=True, slots=True)
class EntranceCanopy:
    footprint: shapely.Polygon
    mesh: Mesh
    lens: Mesh
    light_position: tuple[float, float, float]


def fit_entrance_canopy(
    form, front, top, neighbours, overhead, clearances, ground=None
):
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
    standing_level = form.bottom if front.sill is None else front.sill
    if front.walk is not None:
        standing_level = max(standing_level, front.walk.mesh.vertices[:, 2].max())
    for section in front.ramp:
        patch = section.footprint.intersection(exposed)
        if not patch.is_empty:
            standing_level = max(
                standing_level, section.elevation(shapely.get_coordinates(patch)).max()
            )
    if ground is not None:
        apron = _entry_strip(
            point,
            axis,
            normal,
            APPROACH_WALL_GAP_M,
            CANOPY_PROJECTION_M,
            CANOPY_WIDTH_M,
        )
        levels = ground.height_range(apron)
        if levels is None:
            return None
        standing_level = max(standing_level, levels[1])
    underside = max(standing_level, front.ground) + PEDESTRIAN_HEADROOM_M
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

    mounting = point + normal * (CANOPY_PROJECTION_M * 0.58)
    corners = mounting + LENS_HALF_WIDTH_M * np.array(
        [-axis - normal, axis - normal, axis + normal, -axis + normal]
    )
    if not shapely.is_ccw(shapely.LinearRing(corners)):
        corners = corners[::-1]
    opening = shapely.Polygon(corners)
    soffit = roof(corners) - CANOPY_THICKNESS_M
    lens = Mesh(
        np.c_[corners, soffit + 0.003],
        [[0, 2, 1], [0, 3, 2]],
    )
    source = (*mounting, float(roof(mounting) - CANOPY_THICKNESS_M - 0.010))
    meshes = MeshBuffers()
    slab(
        meshes,
        CANOPY_MATERIAL,
        footprint,
        roof,
        CANOPY_THICKNESS_M,
        recess=opening,
        recess_thickness=CANOPY_THICKNESS_M - LENS_RECESS_M,
    )
    vertices, faces = map(np.asarray, meshes[CANOPY_MATERIAL])
    if any(
        clearance.intersects_surface(vertices, faces)
        or clearance.intersects_surface(lens.vertices, lens.triangles)
        for clearance in clearances
    ):
        return None
    return EntranceCanopy(exposed, Mesh(vertices, faces), lens, source)


def draw_entrance_canopy(meshes, canopy):
    meshes.add(CANOPY_MATERIAL, canopy.mesh.vertices, canopy.mesh.triangles)
    meshes.add(
        EXTERIOR_ENTRANCE_LIGHT_LENS, canopy.lens.vertices, canopy.lens.triangles
    )


def plan_entrance_canopies(
    forms, fronts, eaves, neighbours, tags, reserved, clearances, ground
):
    if not fronts:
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
            ground,
        )
        if canopy is not None and not any(
            other.footprint.intersects(canopy.footprint) for other in canopies.values()
        ):
            canopies[form.polygon] = canopy
    return canopies
