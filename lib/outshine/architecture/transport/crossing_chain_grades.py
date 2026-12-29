"""Solve a sidewalk and its two crossings on the same ground surface."""

from functools import partial

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import SOIL_MATERIALS, at_grade_width

from .crossing_approaches import (
    _PAVEMENT,
    _bands,
    _close_pavement_contacts,
    _coverage,
    _interior_contact_gaps,
    _local_surfaces,
)
from .ground_crosswalks import MARKED_CROSSWALK_ROADS
from .junction_grade_constraints import (
    junction_grade_constraints,
    junction_road_sections,
)
from .passage_pavement import MAXIMUM_GRADE
from .pavement_crossing_fit import (
    CORRECTION_REACH_WIDTHS,
    CROSSING_CROSSFALL,
    VEHICLE_WHEELBASE_M,
    _frame,
    _road_segment,
    _transform,
)
from .pavement_junction_fit import (
    _RETAINED_BUDGET,
    JUNCTION_BUDGET,
    _crossing_lattice,
    _rebuild_crossing,
    _solve,
    _subdivision,
    project_grade_correction,
)
from .relative_walk_approaches import _clearance_radius
from .road_grade_contacts import GRADE_CHANGE_PER_M
from .walk_approach_grades import PASSAGE_WIDTH_M

_SHOULDER_M = 0.25
_FIT_MARGIN_M = 0.0105
_SPACING_M = PASSAGE_WIDTH_M + 0.03


def fit_crossing_chain(layout, crossing, routes, surfaces, extent, reserved):
    segment = _road_segment(crossing, routes, MARKED_CROSSWALK_ROADS)
    if segment is None:
        return None
    _, start, finish, tags = segment
    width = at_grade_width(tags)
    origin = np.asarray(crossing.span.centroid.coords[0])
    axes = _frame(finish - start)
    tail = np.asarray(layout.traversal.coords[-1])
    ports = shapely.get_coordinates(crossing.course)[[0, -1]]
    remote = ports[np.argmax(np.linalg.norm(ports - tail, axis=1))]
    offset = tail - remote
    length = np.linalg.norm(offset)
    if length <= PASSAGE_WIDTH_M:
        return None
    radius = _clearance_radius(PASSAGE_WIDTH_M) + _FIT_MARGIN_M
    local = _local_surfaces(
        surfaces,
        shapely.LineString([remote, tail]).buffer(width),
        (*_PAVEMENT, *SOIL_MATERIALS),
    )
    cover = _coverage(local)
    pavement = _close_pavement_contacts(cover).union(cover["road"])
    for inset in (0.0, _SHOULDER_M):
        far = remote + inset * offset / length
        approach = shapely.LineString([far, tail])
        swept = approach.buffer(radius, quad_segs=16)
        if pavement.buffer(CONTACT_TOLERANCE_M).covers(swept):
            break
    else:
        return None
    reach = np.ceil(CORRECTION_REACH_WIDTHS * width)
    _, low, _, high = shapely.transform(
        swept, lambda xy: _transform(xy - origin, axes.T)
    ).bounds
    margin = width / 2 + _SHOULDER_M
    box = shapely.box(-reach, low - margin, reach, high + margin)
    raw = shapely.transform(box, lambda xy: _transform(xy, axes) + origin).union(
        layout.course.buffer(1.5 * PASSAGE_WIDTH_M)
    )
    if (
        not extent.covers(raw)
        or raw.area > _SPACING_M**2 * JUNCTION_BUDGET.max_vertices
    ):
        return None
    local = _local_surfaces(
        surfaces, raw.buffer(VEHICLE_WHEELBASE_M), (*_PAVEMENT, *SOIL_MATERIALS)
    )
    cover = _coverage(local)
    supported = shapely.union_all(
        list(cover.values()), grid_size=CONTACT_TOLERANCE_M / 2
    )
    support = shapely.union_all(
        [supported, *(gap for _, gap in _interior_contact_gaps(supported))]
    )
    area = (
        raw.intersection(support, grid_size=CONTACT_TOLERANCE_M / 2)
        .buffer(0)
        .difference(reserved.buffer(0), grid_size=CONTACT_TOLERANCE_M / 2)
        .buffer(0)
        .simplify(CONTACT_TOLERANCE_M / 2)
    )
    area = shapely.union_all(
        [part for part in shapely.get_parts(area) if part.intersects(swept)]
    )
    if not area.buffer(CONTACT_TOLERANCE_M).covers(swept):
        return None
    roads = junction_road_sections(routes, lambda points: points, area, cover["road"])
    receiver = _bands(
        layout.traversal, _clearance_radius(PASSAGE_WIDTH_M) + 0.008, segments=16
    )
    guide = shapely.LineString([*layout.traversal.coords, far])
    if inset:
        # The end cap partly rests on a separate surface. Continue the grade
        # across its fixed edge before testing the shorter pavement alone.
        through = shapely.LineString([remote - offset * PASSAGE_WIDTH_M / length, tail])
        bands = (*_bands(through, radius, segments=16), *receiver)
        fit = _fit_receiving_edge(area, local, origin, roads, bands, width)
        if fit is not None:
            return fit, guide
    bands = (*_bands(approach, radius, segments=16), *receiver)
    walking = _close_pavement_contacts(cover)
    mesh = _crossing_lattice(
        area,
        local,
        breaks=(
            *(region.boundary for region, _ in bands),
            walking.intersection(area).simplify(CONTACT_TOLERANCE_M / 2).boundary,
            cover["road"].intersection(area).simplify(CONTACT_TOLERANCE_M / 2).boundary,
        ),
        spacing=_SPACING_M,
        boundary_noding_m=_SPACING_M / 20,
        origin=origin,
    )
    if mesh is None:
        return None
    xy = mesh.vertices[:, :2]
    grid = shapely.polygons(xy[mesh.triangles])
    subdivision, fragments = _subdivision(grid, local)
    if subdivision is None:
        return None
    field = Mesh(np.c_[xy, np.zeros(len(xy))], mesh.triangles)
    pinned = shapely.dwithin(shapely.points(xy), area.boundary, 3 * CONTACT_TOLERANCE_M)
    try:
        system, rhs, scale, _ = junction_grade_constraints(
            field,
            area,
            roads,
            shapely.Polygon(),
            bands,
            MAXIMUM_GRADE - 0.000004,
            CROSSING_CROSSFALL - 0.000004,
            subdivision=subdivision,
            grade_change_limit=GRADE_CHANGE_PER_M,
            vehicle_reference=shapely.STRtree(local["road"][2]),
        )
    except ValueError:
        return None
    change = _solve(
        field,
        grid,
        system,
        rhs,
        scale,
        pinned,
        width * MAXIMUM_GRADE,
        budget=_RETAINED_BUDGET,
    )
    if change is None:
        return None
    return project_grade_correction(field, grid, fragments, change), guide


def _fit_receiving_edge(area, local, origin, roads, bands, width):
    # One common grade before clipping to finishes. Noding nearly coincident
    # road and sidewalk edges separately creates steep, needle-thin faces.
    mesh = _crossing_lattice(
        area,
        local,
        breaks=tuple(region.boundary for region, _ in bands),
        spacing=_SPACING_M,
        boundary_noding_m=PASSAGE_WIDTH_M / 4,
        origin=origin,
    )
    if mesh is None:
        return None
    return _rebuild_crossing(
        mesh,
        area,
        local,
        roads,
        shapely.Polygon(),
        bands,
        (MAXIMUM_GRADE - 0.0002, CROSSING_CROSSFALL - 0.0002),
        width * MAXIMUM_GRADE,
        None,
        grade_change_limit=GRADE_CHANGE_PER_M,
        vehicle_reference=shapely.STRtree(local["road"][2]),
        solve=partial(_solve, budget=_RETAINED_BUDGET),
    )
