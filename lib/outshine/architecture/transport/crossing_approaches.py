"""Fit connected access to a crossing on supported local pavement."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    height_on_triangles,
    project_triangles,
    replace_terrain_patch,
)
from outshine.terrain.wall_ground import WallGround

from .bridge_junctions import patch_mesh
from .crossing_grades import AREA_TOLERANCE_M2
from .junction_grade_constraints import (
    junction_grade_constraints,
    junction_road_sections,
)
from .passage_pavement import MAXIMUM_GRADE
from .paved_walk_routes import _planned_courses, _planned_lines, find_paved_walk
from .pavement_crossing_fit import CROSSING_CROSSFALL
from .pavement_junction_fit import JUNCTION_BUDGET, _local_panels, _solve, _subdivision
from .relative_walk_approaches import _clearance_radius
from .walk_approach_grades import APRON_REACH_M, PASSAGE_WIDTH_M

_PAVEMENT = (*PAVED_WALK_MATERIALS, "road")
_APPROACH_SPACING_M = 0.42
_TERMINAL_INSET_M = 0.55
_GUIDE_SIMPLIFICATION_M = PASSAGE_WIDTH_M / 32
_APPROACH_BUDGET = replace(
    JUNCTION_BUDGET, time_limit_s=2 * JUNCTION_BUDGET.time_limit_s
)
_MAXIMUM_SITES = 16 * JUNCTION_BUDGET.max_vertices
_MAXIMUM_TRACES = JUNCTION_BUDGET.max_vertices
_WALK_OPTIONS = {
    "width": PASSAGE_WIDTH_M,
    "maximum_grade": MAXIMUM_GRADE,
    "maximum_crossfall": CROSSING_CROSSFALL,
    "maximum_sites": _MAXIMUM_SITES,
    "maximum_traces": _MAXIMUM_TRACES,
}


@dataclass(frozen=True, slots=True)
class CrossingApproachFit:
    surfaces: dict
    footprint: shapely.Geometry
    approaches: tuple


def _local_surfaces(surfaces, area, materials):
    local = {name: surfaces[name] for name in materials}
    return dict(_local_panels(local, np.zeros(2), np.eye(2), area))


def _coverage(local):
    return {
        name: shapely.union_all(panels, grid_size=1e-6)
        for name, (_, _, panels) in local.items()
    }


def _bands(line, clearance, *, segments=12):
    xy = shapely.get_coordinates(line)
    links = np.stack((xy[:-1], xy[1:]), axis=1)
    direction = xy[1:] - xy[:-1]
    direction /= np.linalg.norm(direction, axis=1)[:, None]
    frame = np.stack((direction, direction[:, ::-1] * [-1, 1]), axis=1)
    regions = shapely.buffer(shapely.linestrings(links), clearance, quad_segs=segments)
    return tuple(zip(regions, frame, strict=True))


def _interior_contact_gaps(surface):
    for patch in shapely.get_parts(surface):
        if patch.geom_type != "Polygon":
            continue
        for ring in patch.interiors:
            gap = shapely.Polygon(ring).difference(surface)
            if gap.buffer(-CONTACT_TOLERANCE_M).is_empty:
                yield ring, gap


def _close_pavement_contacts(cover):
    pavement = shapely.union_all([cover[name] for name in PAVED_WALK_MATERIALS])
    rims = {name: cover[name].boundary for name in PAVED_WALK_MATERIALS}
    fills = {name: [] for name in PAVED_WALK_MATERIALS}
    for ring, gap in _interior_contact_gaps(pavement):
        material = max(
            rims,
            key=lambda name: (
                0.0 if rims[name] is None else rims[name].intersection(ring).length
            ),
        )
        fills[material].append(gap)
    for name, gaps in fills.items():
        if gaps:
            cover[name] = shapely.union_all([cover[name], *gaps])
    return shapely.union_all([cover[name] for name in PAVED_WALK_MATERIALS])


def _approach_mesh(line, width, surfaces, reserved, soil, *, allow_lowering=True):
    strip = line.buffer(width / 2, quad_segs=12)
    cover = {}
    materials = (*_PAVEMENT, *soil)
    finished = (*PAVED_WALK_MATERIALS, *soil)
    for name in materials:
        vertices, faces = crop_triangles(*surfaces[name], strip.bounds)
        panels = shapely.polygons(vertices[faces, :2])
        cover[name] = shapely.union_all(
            panels[shapely.area(panels) > AREA_TOLERANCE_M2], grid_size=1e-6
        )
    pavement = _close_pavement_contacts(cover)
    support = (
        shapely.union_all([pavement, *(cover[name] for name in soil)], grid_size=1e-6)
        if soil
        else pavement
    )
    area = (
        strip.intersection(support, grid_size=1e-6)
        .buffer(0)
        .difference(reserved.union(cover["road"]).buffer(0), grid_size=1e-6)
        .buffer(0)
    )
    if area.is_empty:
        return None
    local = _local_surfaces(surfaces, area, materials)
    course = substring(line, 0, line.length - _TERMINAL_INSET_M)
    bands = _bands(course, _clearance_radius(PASSAGE_WIDTH_M) + 0.009)
    band_edges = shapely.union_all([region.boundary for region, _ in bands])
    edges = tuple(shapely.get_parts(band_edges))
    walk_panels = np.concatenate([local[name][2] for name in finished])
    boundary = area.boundary
    native_edges = shapely.boundary(
        walk_panels[shapely.intersects(walk_panels, boundary)]
    )
    noding = shapely.get_parts(
        shapely.intersection(native_edges, boundary.buffer(_APPROACH_SPACING_M / 15))
    )
    breaks = tuple(
        segment
        for segment in noding
        if segment.geom_type == "LineString"
        and segment.length > CONTACT_TOLERANCE_M / 2
    )
    surface = WallGround.from_triangles(
        np.concatenate([local[name][0][local[name][1]] for name in finished])
    )
    lattice = patch_mesh(
        area,
        lambda xy: np.zeros(len(xy)),
        np.asarray(line.coords[0]),
        _APPROACH_SPACING_M,
        breaks=(*edges, *breaks),
    )
    if not 0 < len(lattice.vertices) <= JUNCTION_BUDGET.max_vertices:
        return None
    xy = lattice.vertices[:, :2]
    z = surface.heights(xy, tolerance=2 * CONTACT_TOLERANCE_M)
    if not np.isfinite(z).all():
        return None
    mesh = Mesh(np.c_[xy, z], lattice.triangles)
    grid = shapely.polygons(xy[mesh.triangles])
    pinned = shapely.dwithin(shapely.points(xy), boundary, 3 * CONTACT_TOLERANCE_M)
    try:
        system, rhs, scale, _ = junction_grade_constraints(
            mesh,
            area,
            (),
            shapely.Polygon(),
            bands,
            MAXIMUM_GRADE - 0.0002,
            CROSSING_CROSSFALL - 0.0002,
        )
    except ValueError:
        return None
    change = _solve(
        mesh,
        grid,
        system,
        rhs,
        scale,
        pinned,
        0.5,
        budget=_APPROACH_BUDGET,
        allow_lowering=allow_lowering,
    )
    if change is None:
        return None
    points = np.c_[xy, z + change]
    staged = {}
    for name in finished:
        finish = area.intersection(cover[name], grid_size=1e-6).buffer(0)
        cells = shapely.intersection(grid, finish)
        active = shapely.area(cells) > AREA_TOLERANCE_M2
        if active.any():
            vertices, faces = project_triangles(
                cells[active], points[mesh.triangles[active]]
            )
            staged[name] = replace_terrain_patch(
                *surfaces[name], vertices, faces, footprint=finish
            )
    return staged, area


def _crossing_transition(crossing, path, routes, surfaces, extent, reserved, soil):
    region = crossing.course.buffer(crossing.width + PASSAGE_WIDTH_M, quad_segs=4)
    if not extent.covers(region):
        return None
    local = _local_surfaces(surfaces, region, (*_PAVEMENT, *soil))
    cover = _coverage(local)
    support = shapely.union_all(list(cover.values()), grid_size=1e-6)
    area = (
        region.intersection(support)
        .buffer(0)
        .difference(reserved.buffer(0), grid_size=1e-6)
        .buffer(0)
    )
    if area.is_empty:
        return None
    bands = tuple(
        (zone, frame)
        for zone, frame in _bands(
            path, _clearance_radius(PASSAGE_WIDTH_M) + 0.004, segments=16
        )
        if zone.intersects(region)
    )
    if not bands:
        return None
    pavement = shapely.union_all([cover[name] for name in PAVED_WALK_MATERIALS])
    lattice = patch_mesh(
        area,
        lambda xy: np.zeros(len(xy)),
        shapely.get_coordinates(crossing.span.centroid)[0],
        0.3 * PASSAGE_WIDTH_M,
        breaks=(
            *(zone.boundary for zone, _ in bands),
            pavement.boundary,
            cover["road"].boundary,
        ),
    )
    if not 0 < len(lattice.vertices) <= JUNCTION_BUDGET.max_vertices:
        return None
    xy = lattice.vertices[:, :2]
    grid = shapely.polygons(xy[lattice.triangles])
    subdivision, parts = _subdivision(grid, local)
    if subdivision is None:
        return None
    pinned = shapely.dwithin(shapely.points(xy), area.boundary, 2 * CONTACT_TOLERANCE_M)
    try:
        system, rhs, scale, _ = junction_grade_constraints(
            lattice,
            area,
            junction_road_sections(
                routes, lambda geometry: geometry, area, cover["road"]
            ),
            shapely.Polygon(),
            bands,
            MAXIMUM_GRADE - 0.00002,
            CROSSING_CROSSFALL - 0.00002,
            subdivision=subdivision,
        )
    except ValueError:
        return None
    change = _solve(lattice, grid, system, rhs, scale, pinned, PASSAGE_WIDTH_M / 2)
    if change is None:
        return None
    delta = np.c_[xy, change][lattice.triangles]
    active = np.any(delta[:, :, 2] != 0, axis=1)
    work = shapely.union_all(grid[active])
    staged = {}
    for name, (owner, cells, base) in parts.items():
        selected = active[owner]
        if not selected.any():
            continue
        revised = base[selected].copy()
        revised[:, :, 2] += height_on_triangles(
            revised[:, :, :2], delta[owner[selected]]
        )
        points, faces = project_triangles(cells[selected], revised)
        staged[name] = replace_terrain_patch(
            *surfaces[name], points, faces, footprint=work
        )
    return staged, work


def _walk_surface(crossing, courses, surfaces):
    window = shapely.union_all(courses).buffer(5 * PASSAGE_WIDTH_M)
    strips = []
    for name in _PAVEMENT:
        vertices, faces = crop_triangles(*surfaces[name], window.bounds)
        strips.append(vertices[faces])
    panels = shapely.polygons(np.concatenate(strips[:-1])[..., :2])
    domain = shapely.union_all(
        [*panels[shapely.area(panels) > AREA_TOLERANCE_M2], crossing.footprint]
    ).intersection(window)
    xyz = np.concatenate(strips).reshape(-1, 3)
    return Mesh(xyz, np.arange(len(xyz)).reshape(-1, 3)), domain


def fit_outer_walk_approach(crossing, approach, surfaces, extent, reserved):
    line = approach.course
    if shapely.get_point(line, -1).distance(approach.terminal) < shapely.get_point(
        line, 0
    ).distance(approach.terminal):
        line = line.reverse()
    width = approach.width
    if width <= PASSAGE_WIDTH_M or line.length <= APRON_REACH_M + width:
        return None
    contact = APRON_REACH_M - 2 * PASSAGE_WIDTH_M
    extension = substring(line, contact - PASSAGE_WIDTH_M, line.length)
    if (
        extension.length * width
        > JUNCTION_BUDGET.max_vertices * _APPROACH_SPACING_M** 2
        or not extent.covers(extension.buffer(width / 2))
    ):
        return None
    ports = shapely.get_coordinates(
        shapely.line_interpolate_point(line, (contact, line.length - width / 2))
    )
    guide = (extension,)
    mesh, domain = _walk_surface(crossing, guide, surfaces)
    if find_paved_walk(mesh, domain, *ports, guides=guide, **_WALK_OPTIONS) is not None:
        return None
    fit = _approach_mesh(extension, width, surfaces, reserved, (), allow_lowering=False)
    if fit is None:
        return None
    patch, _ = fit
    mesh, domain = _walk_surface(crossing, guide, surfaces | patch)
    if find_paved_walk(mesh, domain, *ports, guides=guide, **_WALK_OPTIONS) is None:
        return None
    return fit


def _approach_course(approach):
    line = approach.course.simplify(_GUIDE_SIMPLIFICATION_M)
    if shapely.get_point(line, -1).distance(approach.terminal) < shapely.get_point(
        line, 0
    ).distance(approach.terminal):
        return line.reverse()
    return line


def fit_crossing_approaches(
    crossing, approaches, routes, surfaces, extent, reserved, *, soil=()
):
    maximum_area = JUNCTION_BUDGET.max_vertices * _APPROACH_SPACING_M**2
    shoulder = PASSAGE_WIDTH_M / 4 if soil else 0
    if len(approaches) != 2 or any(
        item.width <= PASSAGE_WIDTH_M
        or item.course.length <= 2 * item.width
        or item.course.length * (item.width + 2 * shoulder) > maximum_area
        for item in approaches
    ):
        return None
    legs, ports = [], []
    for item in approaches:
        line = _approach_course(item)
        if not extent.covers(line.buffer(item.width / 2 + shoulder)):
            return None
        legs.append(line)
        ports.append(line.interpolate(line.length - item.width / 2).coords[0])
    guides = (crossing.course, *legs)
    initial, domain = _walk_surface(crossing, guides, surfaces)
    ends = np.asarray(ports)
    centre = domain.buffer(CONTACT_TOLERANCE_M).buffer(
        -_clearance_radius(PASSAGE_WIDTH_M)
    )
    candidates = _planned_courses(
        _planned_lines(guides, _MAXIMUM_SITES), centre, ends, PASSAGE_WIDTH_M
    )
    if not candidates:
        return None
    path = candidates[0]
    if (
        find_paved_walk(
            initial,
            domain,
            *ends,
            guides=(path,),
            **(
                _WALK_OPTIONS
                | {"maximum_traces": int(shapely.get_num_coordinates(path))}
            ),
        )
        is not None
    ):
        return None
    staged = {}
    work = shapely.Polygon()
    for item, line in zip(approaches, legs, strict=True):
        fit = _approach_mesh(
            line,
            item.width + 2 * shoulder,
            surfaces | staged,
            reserved.union(work).union(crossing.footprint),
            soil,
        )
        if fit is None:
            return None
        patch, area = fit
        staged.update(patch)
        work = work.union(area)
    transition = _crossing_transition(
        crossing, path, routes, surfaces | staged, extent, reserved, soil
    )
    if transition is None:
        return None
    patch, area = transition
    staged.update(patch)
    mesh, domain = _walk_surface(crossing, guides, surfaces | staged)
    if find_paved_walk(mesh, domain, *ends, guides=guides, **_WALK_OPTIONS) is None:
        return None
    revised = tuple(
        replace(item, course=line) for item, line in zip(approaches, legs, strict=True)
    )
    return CrossingApproachFit(staged, work.union(area), revised)
