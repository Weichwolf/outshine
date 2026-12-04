"""Fit a supported service spur and the cutting it crosses together."""

from collections import defaultdict
from dataclasses import dataclass, replace
from types import SimpleNamespace

import numpy as np
import shapely
from scipy.optimize import linprog
from scipy.sparse import block_diag, coo_matrix, vstack

from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import vertical_faces
from outshine.terrain.ground_surface import (
    at_grade_width,
    carriageway_material,
    route_area,
)
from outshine.terrain.lattice import context_terrain

from .bridge_passages import GRADE_CHANGE_PER_M, route_sections
from .bridges import retaining_edge_guards
from .passage_guards import DROP_M
from .passage_pavement import (
    MAXIMUM_GRADE,
    GroundSections,
    pavement_ground_overlay,
    sample_profile,
    triangle_weights,
)
from .rail_parameters import MAXIMUM_GRADE_CHANGE, RAIL_BORE_CLEARANCE_M
from .road_grades import GRADE_LIMITS
from .road_tunnels import LINING_DEPTH, fit_floor, floor_constraints, tunnel_surface
from .route_tiles import geography

GROUND = ("land", 0, "", "", False)
CONTACT_TOLERANCE_M = 1e-5
SOLVER_TOLERANCE_M = 1e-6
ABUTMENT_EMBEDMENT_M = 0.30


@dataclass(frozen=True, slots=True)
class ServiceSpur:
    axis: shapely.LineString
    feeder: np.ndarray
    width: float
    material: str
    footprint: shapely.Polygon


@dataclass(frozen=True, slots=True)
class CuttingCrossing:
    surface: Mesh
    footprint: shapely.Polygon
    material: str
    boundary: np.ndarray


def _path_xy(nodes, project):
    return project(*np.asarray([geography(node.point) for node in nodes]).T)


def service_spurs(graph, project, extent):
    if graph is None:
        return ()
    incident = defaultdict(list)
    for path in graph.paths:
        for node in path.nodes:
            incident[node.point].append(path)
    unknown = {frontier.node.point for frontier in graph.frontiers}
    ground_paths = [path for path in graph.paths if path.attributes.domain == GROUND]
    axes = [shapely.LineString(_path_xy(path.nodes, project)) for path in ground_paths]
    index = shapely.STRtree(axes)
    spurs = []
    for path, axis in zip(ground_paths, axes, strict=True):
        attributes = path.attributes
        if attributes.kind != "service" or attributes.domain != GROUND:
            continue
        nodes = path.nodes
        if len(incident[nodes[-1].point]) == 2:
            nodes = nodes[::-1]
        if len(incident[nodes[0].point]) != 2 or any(
            len(incident[node.point]) != 1 or node.point in unknown
            for node in nodes[1:]
        ):
            continue
        [feeder] = [other for other in incident[nodes[0].point] if other is not path]
        tags = dict(attributes.tags)
        width = at_grade_width(tags)
        if (
            not width
            or feeder.attributes.domain != GROUND
            or feeder.attributes.kind not in GRADE_LIMITS
            or nodes[0].point in unknown
        ):
            continue
        root = next(
            i for i, node in enumerate(feeder.nodes) if node.point == nodes[0].point
        )
        if root not in (0, len(feeder.nodes) - 1):
            continue
        line = axis if nodes is path.nodes else shapely.reverse(axis)
        footprint = route_area(line, width)
        if (
            line.is_simple
            and extent.covers(footprint)
            and all(
                ground_paths[i] is path or ground_paths[i] is feeder
                for i in index.query(footprint, "intersects")
            )
        ):
            neighbour = feeder.nodes[1 if root == 0 else -2]
            [adjacent] = _path_xy((neighbour,), project)
            spurs.append(
                ServiceSpur(
                    line, adjacent, width, carriageway_material(tags), footprint
                )
            )
    return tuple(spurs)


def _road_layout(spur, ground):
    layout = route_sections(spur.axis, spur.width, spread_miters=True)
    if layout is None:
        return None
    station, sections, cells, footprint = layout
    route = SimpleNamespace(
        station=station, sections=sections, stair_contacts=(), overlap=None
    )
    pavement = sample_profile(route, ground)
    root = sections[0].mean(axis=0)
    approach = spur.feeder - root
    length = min(np.linalg.norm(approach), spur.width)
    if length <= CONTACT_TOLERANCE_M or not np.isfinite(pavement.prior).all():
        return None
    feeder = root + approach * (length / np.linalg.norm(approach))
    slope = (pavement.prior[0] - ground.heights(feeder[None])[0]) / length
    if not np.isfinite(slope) or abs(slope) > GRADE_LIMITS["service"]:
        return None
    route.pavement = pavement
    return route, cells, footprint, slope


def _crossing_rows(rail, road, count, columns):
    upper = road.pavement
    triangles = upper.points[upper.triangles]
    lower, upper_faces, points, rail_weights = pavement_ground_overlay(
        rail.pavement, shapely.STRtree(shapely.polygons(triangles))
    )
    if not len(points):
        return None
    road_weights = triangle_weights(triangles[upper_faces], points)
    indices = np.c_[
        rail.pavement.sections[lower],
        count + upper.sections[upper.triangles[upper_faces]],
    ]
    coefficients = np.c_[rail_weights, -road_weights]
    offset = (rail.pavement.offsets[lower] * rail_weights).sum(axis=1) - (
        upper.offsets[upper.triangles[upper_faces]] * road_weights
    ).sum(axis=1)
    matrix = coo_matrix(
        (coefficients.ravel(), (np.repeat(np.arange(len(points)), 6), indices.ravel())),
        shape=(len(points), columns),
    ).tocsr()
    return matrix, -RAIL_BORE_CLEARANCE_M - LINING_DEPTH - offset


def _fit_profiles(rail, road, road_grade, first, last, grade, maxima, feeder_grade):
    rail_constraints, rail_rhs, rail_bounds, _ = floor_constraints(
        rail,
        (first.grade, -last.grade),
        clearance=(RAIL_BORE_CLEARANCE_M, RAIL_BORE_CLEARANCE_M),
        grade=grade,
        grade_change=MAXIMUM_GRADE_CHANGE,
        floor_maxima=maxima,
    )
    road_constraints, road_rhs, road_bounds, _ = floor_constraints(
        road,
        (feeder_grade, 0.0),
        clearance=(0.0, 0.0),
        grade=road_grade,
        grade_change=GRADE_CHANGE_PER_M,
    )
    road_bounds[len(road.station) - 1] = (None, None)
    n, m = len(rail.station), len(road.station)
    columns = rail_constraints.shape[1] + road_constraints.shape[1]
    overlap = _crossing_rows(rail, road, rail_constraints.shape[1], columns)
    if overlap is None:
        return None
    coupling, floor = overlap
    limits = vstack(
        (block_diag((rail_constraints, road_constraints)), coupling)
    ).tocsr()
    rhs = np.r_[rail_rhs, road_rhs, floor]
    cost = np.r_[np.zeros(n), np.full(n, 0.1), 0, np.zeros(m), np.ones(m), 0]
    fitted = linprog(
        cost,
        A_ub=limits,
        b_ub=rhs,
        bounds=[*rail_bounds, *road_bounds],
        method="highs",
        options={"time_limit": 2.0},
    )
    if not fitted.success or np.any(limits @ fitted.x > rhs + SOLVER_TOLERANCE_M):
        return None
    return fitted.x[:n], fitted.x[2 * n + 1 : 2 * n + 1 + m]


def _road_product(spur, road, footprint, height):
    pavement = road.pavement
    points = np.c_[pavement.points, height[pavement.sections] + pavement.offsets]
    rows = points.reshape(len(height), -1, 3)
    sides = np.stack((rows[:, 0], rows[::-1, -1]))
    profile = np.concatenate((sides[0], rows[-1, 1:-1], sides[1], rows[0, -2:0:-1]))
    boundary = np.stack((profile, np.roll(profile, -1, axis=0)), axis=1)
    return CuttingCrossing(
        Mesh(points, pavement.triangles[:, ::-1]), footprint, spur.material, boundary
    )


def _rail_crossing_profile(section, mouth, first, last, protected, footprint):
    other = protected.difference(footprint.buffer(CONTACT_TOLERANCE_M))
    required = (section.station[:-1] >= mouth) | shapely.intersects(
        section.cells, other.buffer(-CONTACT_TOLERANCE_M)
    )
    indices = np.flatnonzero(required)
    if not len(indices) or not section.coverable[required].all():
        return None
    required[indices[0] :] = True
    prior = section.pavement.prior.copy()
    prior[indices[0] :] -= RAIL_BORE_CLEARANCE_M + LINING_DEPTH
    prior[[0, -1]] = first.elevation, last.elevation
    return replace(
        section, pavement=replace(section.pavement, prior=prior), required=required
    ), other


def _road_soffit_limits(pavement, crossing):
    road = crossing.surface.vertices[crossing.surface.triangles]
    lower, upper, xy, rail_weights = pavement_ground_overlay(
        pavement, shapely.STRtree(shapely.polygons(road[:, :, :2]))
    )
    triangles = road[upper]
    weights = triangle_weights(triangles[:, :, :2], xy)
    soffit = np.sum(weights * triangles[:, :, 2], axis=1) - LINING_DEPTH
    rail_offset = np.sum(pavement.offsets[lower] * rail_weights, axis=1)
    yield from zip(
        pavement.sections[lower],
        rail_weights,
        soffit - rail_offset - RAIL_BORE_CLEARANCE_M,
        strict=True,
    )


def fit_under_cut_crossings(
    section, mouth, first, last, grade, maxima, protected, crossings
):
    footprint = shapely.union_all([crossing.footprint for crossing in crossings])
    profile = _rail_crossing_profile(section, mouth, first, last, protected, footprint)
    if profile is None:
        return None
    rail, other = profile
    limits = tuple(
        limit
        for crossing in crossings
        for limit in _road_soffit_limits(rail.pavement, crossing)
    )
    if not limits:
        return None
    fit = fit_floor(
        rail,
        (first.grade, -last.grade),
        None,
        None,
        (RAIL_BORE_CLEARANCE_M, RAIL_BORE_CLEARANCE_M),
        grade=grade,
        grade_change=MAXIMUM_GRADE_CHANGE,
        floor_maxima=(*maxima, *limits),
    )
    if fit is None:
        return None
    bore = tunnel_surface(rail, *fit[:2])
    return (
        bore
        if bore is not None and bore.openings.intersection(other).area < 1e-5
        else None
    )


def fit_cut_crossing(
    section,
    line,
    mouth,
    first,
    last,
    grade,
    maxima,
    spurs,
    vertices,
    height,
    protected,
    occupied,
):
    for spur in spurs:
        if not spur.axis.crosses(line) or spur.footprint.intersects(occupied):
            continue
        lattice = context_terrain(
            spur.footprint.buffer(spur.width), vertices, height, spur.width
        )
        layout = _road_layout(spur, GroundSections(*lattice, ()))
        if layout is None:
            continue
        road, cells, footprint, feeder_grade = layout
        profile = _rail_crossing_profile(
            section, mouth, first, last, protected, spur.footprint
        )
        if profile is None:
            continue
        rail, other = profile
        road_grade = np.where(
            shapely.intersects(cells, section.footprint),
            MAXIMUM_GRADE,
            GRADE_LIMITS["service"],
        )
        fit = _fit_profiles(
            rail, road, road_grade, first, last, grade, maxima, feeder_grade
        )
        if fit is None:
            continue
        bore = tunnel_surface(rail, fit[0], RAIL_BORE_CLEARANCE_M)
        if bore is not None and bore.openings.intersection(other).area < 1e-5:
            return bore, _road_product(spur, road, footprint, fit[1])
    return None


def _abutment_edges(boundary, opening):
    segments, owners = shapely.get_parts(
        shapely.difference(shapely.linestrings(boundary[:, :, :2]), opening),
        return_index=True,
    )
    keep = (shapely.get_type_id(segments) == 1) & ~shapely.is_empty(segments)
    edges = boundary[owners[keep]]
    if not len(edges):
        return edges
    parts = segments[keep]
    xy = np.stack(
        [shapely.get_coordinates(shapely.get_point(parts, i)) for i in (0, -1)], axis=1
    )
    direction = edges[:, 1, :2] - edges[:, 0, :2]
    fraction = (
        np.einsum("nki,ni->nk", xy - edges[:, :1, :2], direction)
        / (direction**2).sum(axis=1)[:, None]
    )
    z = edges[:, :1, 2] + fraction * (edges[:, 1:, 2] - edges[:, :1, 2])
    return np.dstack((xy, z))


def draw_cut_crossing(meshes, crossing, opening, height):
    surface = crossing.surface
    meshes.add(crossing.material, surface.vertices, surface.triangles)
    bottom = surface.vertices - [0, 0, LINING_DEPTH]
    meshes.add("bridge deck", bottom, surface.triangles[:, ::-1])
    boundary = crossing.boundary
    vertical_faces(meshes, "bridge deck", boundary, boundary[:, :, 2] - LINING_DEPTH)
    supports = _abutment_edges(boundary, opening)
    ground = height(supports[:, :, :2].reshape(-1, 2)).reshape(-1, 2)
    toe = np.where(supports[:, :, 2] > ground, ground - ABUTMENT_EMBEDMENT_M, ground)
    vertical_faces(meshes, "retaining wall", supports, toe)
    ground = height(boundary[:, :, :2].reshape(-1, 2)).reshape(-1, 2)
    protected = ((boundary[:, :, 2] - ground).min(axis=1) >= DROP_M) | (
        shapely.intersects(shapely.linestrings(boundary[:, :, :2]), opening)
    )
    guards = shapely.line_merge(
        shapely.MultiLineString(boundary[protected].tolist()), directed=True
    )
    retaining_edge_guards(
        meshes,
        crossing.footprint,
        (run for run in shapely.get_parts(guards) if run.length),
    )
