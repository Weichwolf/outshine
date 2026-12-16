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

from .building_envelope import FLAT_ROOF_DEPTH_M, exposed_wall
from .entrances import (
    APPROACH_DEPTH_M,
    APPROACH_WALL_GAP_M,
    APPROACH_WIDTH_M,
    EXTERIOR_LANDING_M,
    STREET_STOREY_M,
    _entry_strip,
    edge_frame,
    street_room_side,
)
from .facade_geometry import members, placed
from .facade_layout import SILL_MARGIN_M, facade_bands, opening_axes

CANOPY_WIDTH_M = 1.90
CANOPY_PROJECTION_M = 1.20
CANOPY_SOCKET_M = 0.08
CANOPY_THICKNESS_M = 0.12
CANOPY_CROSSFALL = 0.025
BRACKET_DEPTH_M = 0.22
SILL_CLEARANCE_M = 0.025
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
    lining: tuple[tuple[str, Mesh], ...] = ()


def _stair_lining(point, axis, normal, centre, projection, bracket):
    """Socket tapered side beams into the wall and leave a clear central light strip."""
    half = CANOPY_WIDTH_M / 2
    reach = projection - CANOPY_SOCKET_M
    meshes = MeshBuffers()
    for name, spans, depth, start in (
        (
            "painted iron",
            [[-half, -half + 0.09], [half - 0.09, half]],
            bracket,
            -CANOPY_SOCKET_M,
        ),
        (
            "timber louvre",
            [
                (s * u - 0.04, s * u + 0.04)
                for s in (-1, 1)
                for u in np.linspace(LENS_HALF_WIDTH_M + 0.09, half - 0.15, 7)
            ],
            0.045,
            0,
        ),
    ):
        vertices, faces = members(spans, [[-depth, 0]], start, reach)
        if name == "painted iron":
            vertices[:, 1] *= 1 - 0.7 * np.maximum(0, vertices[:, 2]) / reach
        vertices[:, 1] -= CANOPY_CROSSFALL * vertices[:, 0]
        placed(
            meshes,
            name,
            vertices,
            faces,
            point,
            axis,
            normal,
            centre - CANOPY_THICKNESS_M,
        )
    return tuple((name, Mesh(*buffers)) for name, buffers in meshes.items())


def fit_entrance_canopy(
    form, front, top, neighbours, overhead, clearances, ground=None, *, existing=()
):
    projections = [CANOPY_PROJECTION_M]
    if front.stairs is not None:
        run = front.stairs.area / APPROACH_WIDTH_M
        if run > APPROACH_DEPTH_M + CONTACT_TOLERANCE_M:
            projections.insert(0, min(run, CANOPY_PROJECTION_M + EXTERIOR_LANDING_M))
    for projection in projections:
        canopy = _fit_canopy(
            form, front, top, neighbours, overhead, clearances, ground, projection
        )
        if canopy is not None and not any(
            other.footprint.intersects(canopy.footprint) for other in existing
        ):
            return canopy
    return None


def _fit_canopy(form, front, top, neighbours, overhead, clearances, ground, projection):
    corners = np.asarray(shapely.orient_polygons(form.polygon).exterior.coords)
    a, b = corners[front.side : front.side + 2]
    length, axis, normal = edge_frame(a, b)
    half = CANOPY_WIDTH_M / 2
    if not half < front.station < length - half:
        return None
    point = a + front.station * axis
    exposed = _entry_strip(point, axis, normal, 0, projection, CANOPY_WIDTH_M)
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
            projection,
            CANOPY_WIDTH_M,
        )
        levels = ground.height_range(apron)
        if levels is None:
            return None
        standing_level = max(standing_level, levels[1])
    underside = max(standing_level, front.ground) + PEDESTRIAN_HEADROOM_M
    framed = projection > CANOPY_PROJECTION_M
    rim = underside + CANOPY_THICKNESS_M + CANOPY_CROSSFALL * CANOPY_WIDTH_M
    bracket = 0.0
    if framed:
        bracket = min(BRACKET_DEPTH_M, top - rim - SILL_CLEARANCE_M)
        if bracket < CANOPY_THICKNESS_M:
            return None
        rim += bracket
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
        point, axis, normal, -CANOPY_SOCKET_M, projection, CANOPY_WIDTH_M
    )
    centre = rim - CANOPY_CROSSFALL * half

    def roof(xy):
        return centre - ((xy - point) @ axis) * CANOPY_CROSSFALL

    mounting = point + normal * (projection * 0.58)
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
    deck = Mesh(vertices, faces)
    lining = (
        _stair_lining(point, axis, normal, centre, projection, bracket)
        if framed
        else ()
    )
    if any(
        clearance.intersects_surface(part.vertices, part.triangles)
        for clearance in clearances
        for part in (deck, lens, *(mesh for _, mesh in lining))
    ):
        return None
    return EntranceCanopy(exposed, deck, lens, source, lining)


def draw_entrance_canopy(meshes, canopy):
    for name, part in canopy.lining:
        meshes.add(name, part.vertices, part.triangles)
    meshes.add(CANOPY_MATERIAL, canopy.mesh.vertices, canopy.mesh.triangles)
    meshes.add(
        EXTERIOR_ENTRANCE_LIGHT_LENS, canopy.lens.vertices, canopy.lens.triangles
    )


def canopy_limit(form, front, eave):
    limit = min(eave, form.bottom + STREET_STOREY_M)
    if not front.low or form.windows.clerestory:
        return limit
    polygon = shapely.orient_polygons(form.polygon)
    if front.side == street_room_side(polygon, front, eave - form.bottom, True):
        return limit
    # The roof may recess its deck. Keep both possible facade layouts clear.
    heights = [eave - form.bottom]
    if eave == form.top:
        heights.append(heights[0] - FLAT_ROOF_DEPTH_M)
    for height in heights:
        for rise, band in facade_bands(1, height, 1, True, form.windows):
            if rise > 0:
                sill = form.bottom + rise + opening_axes(band)[1][0, 0]
                limit = min(limit, sill - SILL_MARGIN_M)
    return limit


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
            canopy_limit(form, front, eaves[index]),
            neighbours[index],
            overhead,
            clearances,
            ground,
            existing=canopies.values(),
        )
        if canopy is not None:
            canopies[form.polygon] = canopy
    return canopies
