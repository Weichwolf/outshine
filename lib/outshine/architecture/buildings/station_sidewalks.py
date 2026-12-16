"""Continue an open station approach to a usable stretch of public sidewalk."""

import numpy as np
import shapely
from scipy.spatial import Delaunay, QhullError
from shapely.ops import substring

from outshine.architecture.transport.crossing_approaches import _bands
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.passage_pavement import (
    MAXIMUM_GRADE,
    MINIMUM_END_CROSSFALL_REACH_M,
)
from outshine.architecture.transport.paved_walk_routes import find_paved_walk
from outshine.architecture.transport.pavement_crossing_fit import CROSSING_CROSSFALL
from outshine.architecture.transport.pavement_junction_fit import (
    JUNCTION_BUDGET,
    fit_walk_grades,
    peak_surface_change,
)
from outshine.architecture.transport.road_grade_contacts import pavement_seam_step
from outshine.architecture.transport.route_class import NON_PUBLIC
from outshine.architecture.transport.walk_approach_grades import PASSAGE_WIDTH_M
from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import at_grade_width, replace_terrain_patch
from outshine.terrain.wall_ground import WallGround

from .station_exit import turn_bands, usable_turn

RADIUS = PASSAGE_WIDTH_M / 2
ROW_OFFSET = 0.6 * PASSAGE_WIDTH_M
TOL = CONTACT_TOLERANCE_M


def continuations(arm, routes, extent):
    """Match both ends of an already graded arm on the same public way."""
    start, end = shapely.points(arm.coords)
    candidates = set()
    for shape, tags in routes:
        if (
            tags.get("subclass") != "footway"
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or tags.get("indoor")
            or not (width := at_grade_width(tags))
            or width < 2 * PASSAGE_WIDTH_M
        ):
            continue
        for line in shapely.get_parts(shape):
            if (
                line.geom_type != "LineString"
                or not line.dwithin(start, TOL)
                or not line.dwithin(end, TOL)
            ):
                continue
            a, b = line.project(start), line.project(end)
            if abs(abs(b - a) - arm.length) > TOL:
                continue
            tail = substring(line, a, line.length if b > a else 0)
            for part in shapely.get_parts(tail.intersection(extent.buffer(-width))):
                if (
                    part.geom_type == "LineString"
                    and part.is_simple
                    and shapely.get_point(part, 0).dwithin(start, TOL)
                    and part.length > arm.length + 2 * MINIMUM_END_CROSSFALL_REACH_M
                ):
                    candidates.add((part, width))
    return sorted(candidates, key=lambda item: (-item[0].length, item[0].wkb, item[1]))


def _tie(line, index, gradients):
    # A projected interval excludes every cross section touching a steep
    # panel. Leave room beyond the seam for an unchanged overlap.
    reach = MINIMUM_END_CROSSFALL_REACH_M
    offset = 0.0
    options = []
    for leg in shapely.get_segments(line):
        if leg.length >= 2 * reach:
            a, b = np.asarray(leg.coords)
            axis = (b - a) / leg.length
            ids = index.query(leg.buffer(ROW_OFFSET, cap_style="flat"), "intersects")
            slopes = abs(gradients[ids] @ np.stack([axis, axis[::-1] * [-1, 1]]).T)
            bad = ids[np.any(slopes > [MAXIMUM_GRADE, CROSSING_CROSSFALL], axis=1)]
            spans = (shapely.get_coordinates(index.geometries[bad]) - a) @ axis
            spans = spans.reshape(-1, 4)
            last = 0.0
            for lo, hi in sorted(
                zip(spans.min(axis=1), spans.max(axis=1), strict=True)
            ) + [(leg.length, leg.length)]:
                if lo - last >= 2 * reach:
                    options.append((offset + last + reach / 2, offset + lo - reach / 2))
                last = max(last, hi)
        offset += leg.length
    return max(options, key=lambda pair: pair[1] - pair[0], default=None)


def _grid(area, original, line, spacing):
    xyz = original.vertices[original.triangles]
    cells = shapely.polygons(xyz[:, :, :2])
    points = [shapely.get_coordinates(shapely.intersection(cells, area.boundary))]
    nodes = np.asarray(line.coords)
    offsets = np.diff(nodes, axis=0)
    lengths = np.linalg.norm(offsets, axis=1)
    if (
        np.min(lengths) < spacing
        or line.length * 3 / spacing > JUNCTION_BUDGET.max_vertices
    ):
        return
    normals = offsets[:, ::-1] * [-1, 1] / lengths[:, None]
    joint = normals[:-1] + normals[1:]
    scale = np.einsum("ij,ij->i", joint, normals[:-1])
    if np.any(scale < 1):
        return
    # Bisector offsets put each row the same distance from both legs.
    axes = np.vstack([normals[0], joint / scale[:, None], normals[-1]])
    for y in [-ROW_OFFSET, 0, ROW_OFFSET]:
        row = nodes + y * axes
        points.append(row[1:-1])
        for i, length in enumerate(lengths):
            points.append(
                np.linspace(row[i], row[i + 1], 1 + int(np.ceil(length / spacing)))[
                    1:-1
                ]
            )
    return station_grid(area, xyz, points)


def station_grid(area, xyz, points):
    """Triangulate seam and walk knots and require the complete footprint."""
    xy = np.concatenate(points)
    _, ids = np.unique(xy.round(6), axis=0, return_index=True)
    xy = xy[ids]
    if len(xy) > JUNCTION_BUDGET.max_vertices:
        return
    try:
        faces = Delaunay(xy).simplices
    except QhullError:
        return
    panels = shapely.polygons(xy[faces])
    keep = shapely.contains_xy(area, *xy[faces].mean(axis=1).T) & (
        shapely.area(panels) > TOL**2
    )
    shape = shapely.union_all(panels[keep])
    if not shape.buffer(TOL).covers(area) or not area.buffer(TOL).covers(shape):
        return
    z = WallGround.from_triangles(xyz).heights(xy)
    if np.isfinite(z).all():
        return Mesh(np.c_[xy, z], faces[keep])


def _verified(path, sidewalk):
    surface = Mesh(*crop_triangles(*sidewalk, path.buffer(1).bounds))
    route = find_paved_walk(
        surface,
        path.buffer(PASSAGE_WIDTH_M),
        path.coords[0],
        path.coords[-1],
        width=PASSAGE_WIDTH_M,
        maximum_grade=MAXIMUM_GRADE,
        maximum_crossfall=CROSSING_CROSSFALL,
        maximum_sites=2,
        maximum_traces=len(path.coords),
        verified_guides=(path,),
    )
    return route is not None and route.hausdorff_distance(path) <= TOL


def extend_sidewalk(arm, course, width, sidewalk):
    """Keep a verified continuation or grade a strip inside the existing paving."""
    vertices, faces = crop_triangles(*sidewalk, course.buffer(width).bounds)
    polys = shapely.polygons(vertices[faces, :2])
    use = shapely.area(polys) > TOL**2
    if not use.any():
        return
    tail = substring(course, arm.length, course.length)
    gradients = _face_gradients(vertices[:, :2], faces[use], vertices[:, 2])
    tie = _tie(tail, shapely.STRtree(polys[use]), gradients)
    if tie is None:
        return
    seam, stop = np.add(tie, arm.length)
    guide = substring(course, 0, stop)
    if _verified(guide, sidewalk):
        return guide, sidewalk, None
    # Start a sidewalk width back inside the verified arm. Its near seam
    # stays fixed. At the far end retain most of the existing gentle run.
    lead = substring(course, arm.length - min(width, arm.length / 2), seam)
    origin = np.asarray(course.coords[0])
    axis = np.asarray(lead.coords[-1]) - origin
    if np.linalg.norm(axis) < TOL:
        return
    axis /= np.linalg.norm(axis)
    frame = np.stack([axis, axis[::-1] * [-1, 1]])

    def project(xy):
        return (xy - origin) @ frame.T

    line = shapely.transform(lead, project)
    area = line.buffer(width / 2 - 0.05, cap_style="flat", join_style="mitre")
    if area.geom_type != "Polygon" or area.interiors:
        return
    footprint = shapely.transform(area, lambda xy: xy @ frame + origin)
    if not shapely.union_all(polys[use]).buffer(TOL).covers(footprint):
        return
    original = Mesh(np.c_[project(vertices[:, :2]), vertices[:, 2]], faces[use])
    target = substring(line, width / 2 + 0.01, line.length - (RADIUS + 0.005))
    bands = _bands(target, RADIUS + 0.02)
    disks = [shapely.Point(x).buffer(RADIUS + 0.02) for x in list(target.coords)[1:-1]]
    constraints = (*bands, *(band for disk in disks for band in turn_bands(disk)))
    for spacing in (RADIUS, ROW_OFFSET, 0.4 * PASSAGE_WIDTH_M):
        grid = _grid(area, original, line, spacing)
        if grid is None:
            continue
        xy = grid.vertices[:, :2]
        pinned = shapely.dwithin(shapely.points(xy), area.boundary, 2 * TOL)
        delta = fit_walk_grades(
            grid,
            area,
            constraints,
            pinned,
            0.15,
            MAXIMUM_GRADE - 0.0002,
            CROSSING_CROSSFALL - 0.0002,
            surface_grade=1 / 3,
            iteration_limited=True,
        )
        if delta is None:
            continue
        z = grid.vertices[:, 2] + delta
        patch = Mesh(np.c_[xy, z], grid.triangles)
        step = pavement_seam_step(original, patch, area.boundary)
        if (
            step is None
            or step > TOL
            or peak_surface_change(original, patch) > 0.15 + TOL
        ):
            continue
        if disks and not usable_turn(
            patch,
            _bands(target, RADIUS + 0.008),
            shapely.union_all(disks).buffer(-0.01),
        ):
            continue
        revised = replace_terrain_patch(
            *sidewalk,
            np.c_[xy @ frame + origin, z],
            grid.triangles,
            footprint=footprint,
        )
        if _verified(guide, revised):
            return guide, revised, footprint
