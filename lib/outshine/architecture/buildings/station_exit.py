"""Grade a tunnel threshold and the two arms of its receiving sidewalk."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.crossing_approaches import _bands
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.pavement_crossing_fit import CROSSING_CROSSFALL
from outshine.architecture.transport.pavement_junction_fit import (
    JUNCTION_BUDGET,
    fit_walk_grades,
)
from outshine.architecture.transport.pavement_links import LINK_SPACING_M
from outshine.architecture.transport.road_grade_contacts import pavement_seam_step
from outshine.architecture.transport.route_class import NON_PUBLIC
from outshine.architecture.transport.walk_approach_grades import PASSAGE_WIDTH_M
from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import at_grade_width, replace_terrain_patch
from outshine.terrain.wall_ground import WallGround

from .platform_underpass import WALK_WIDTH_M


def receiving_sidewalk(axis, routes):
    """Require one public segment continuing on both sides of the portal."""
    mouth = shapely.Point(axis.coords[-1])
    start, end = np.asarray(axis.coords)[-2:]
    if np.linalg.norm(end - start) <= CONTACT_TOLERANCE_M:
        return None
    ray = shapely.LineString(
        [end, end + WALK_WIDTH_M * (end - start) / np.linalg.norm(end - start)]
    )
    candidates = []
    for line, tags in routes:
        if (
            tags.get("subclass") != "footway"
            or tags.get("brunnel")
            or tags.get("indoor")
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or str(tags.get("layer", 0)) not in ("0", "0.0")
            or str(tags.get("level", 0)) not in ("0", "0.0")
            or not line.intersects(ray)
        ):
            continue
        width = at_grade_width(tags)
        if not width or width <= PASSAGE_WIDTH_M:
            continue
        for part in shapely.get_parts(line):
            if part.geom_type != "LineString":
                continue
            for segment in shapely.get_segments(part):
                point = segment.intersection(ray)
                if (
                    point.geom_type != "Point"
                    or point.is_empty
                    or point.distance(mouth) < PASSAGE_WIDTH_M
                ):
                    continue
                a, b = np.asarray(segment.coords)
                if (
                    min(
                        np.linalg.norm(a - point.coords[0]),
                        np.linalg.norm(b - point.coords[0]),
                    )
                    >= 4 * width
                ):
                    candidates.append(
                        (np.asarray(point.coords[0]), (b - a) / segment.length, width)
                    )
    return candidates[0] if len(candidates) == 1 else None


def fit_exit_turn(tunnel, receiver, sidewalk):
    pivot, along, width = receiver
    origin = np.asarray(tunnel.axis.coords[-1])
    forward = pivot - origin
    forward /= np.linalg.norm(forward)
    frame = np.stack([forward, forward[::-1] * [-1, 1]])
    pivot = (pivot - origin) @ frame.T
    along = along @ frame.T
    limits = pivot + np.array([[-4], [4]]) * width * along
    window = shapely.LineString(limits).buffer(2 * width, cap_style="flat")
    patch = shapely.transform(window, lambda xy: xy @ frame + origin)
    if window.area > JUNCTION_BUDGET.max_vertices * LINK_SPACING_M**2:
        return None
    vertices, faces = crop_triangles(*sidewalk, patch.buffer(width).bounds)
    # Project before expanding triangles so shared corners remain identical
    # even when the vectorized and scalar dot products round differently.
    panels = vertices[faces]
    panels[:, :, :2] = ((vertices[:, :2] - origin) @ frame.T)[faces]
    lip, indices = tunnel.threshold
    threshold = lip[indices]
    threshold[:, :, :2] = ((lip[:, :2] - origin) @ frame.T)[indices]
    slab = shapely.union_all(shapely.polygons(threshold[:, :, :2]))
    walk = shapely.union_all(shapely.polygons(panels[:, :, :2])).intersection(window)
    if (
        walk.is_empty
        or slab.is_empty
        or walk.intersection(slab).area > CONTACT_TOLERANCE_M**2
    ):
        return None
    area = walk.union(slab, grid_size=1e-6)
    if (
        walk.geom_type != "Polygon"
        or area.geom_type != "Polygon"
        or area.interiors
        or area.area > JUNCTION_BUDGET.max_vertices * LINK_SPACING_M**2
    ):
        return None
    # Pin the outer edges with all original seam knots. Only the internal
    # material boundary can move vertically with the two walking bands.
    source = np.concatenate([panels, threshold])
    ground = WallGround.from_triangles(source)
    edges = shapely.boundary(shapely.polygons(source[:, :, :2]))
    rim = edges[shapely.dwithin(edges, area.boundary, CONTACT_TOLERANCE_M)]
    station = ((tunnel.floor[-2, :, :2] - origin) @ forward).mean()
    radius = PASSAGE_WIDTH_M / 2 + 0.02
    stem = shapely.LineString([[station + radius * 1.1, 0], pivot])
    arms = shapely.LineString(pivot + np.array([[-3], [3]]) * width * along)
    bands = (*_bands(stem, radius), *_bands(arms, radius))
    if station >= -2 * radius:
        return None
    if not all(area.buffer(CONTACT_TOLERANCE_M).covers(region) for region, _ in bands):
        return None
    guides = tuple(
        shapely.LineString(np.array([stem.coords[0], pivot, end]) @ frame + origin)
        for end in arms.coords
    )
    disk = shapely.Point(pivot).buffer(radius)
    original = Mesh(source.reshape(-1, 3), np.arange(len(source) * 3).reshape(-1, 3))
    if usable_turn(original, bands, disk):
        return replace(tunnel, exit_walks=guides), sidewalk, None
    turning = turn_bands(disk)
    # A coarse cell can couple the fixed rim to the turning band. Give
    # the shoulder one intermediate row before rejecting the transfer.
    for spacing in (LINK_SPACING_M, LINK_SPACING_M / 2):
        grid = patch_mesh(
            area,
            lambda xy: ground.heights(xy, tolerance=2 * CONTACT_TOLERANCE_M),
            pivot,
            spacing,
            breaks=(*rim, slab.boundary, *(region.boundary for region, _ in bands)),
        )
        xy = grid.vertices[:, :2]
        if (
            not 0 < len(xy) <= JUNCTION_BUDGET.max_vertices
            or not np.isfinite(grid.vertices).all()
        ):
            return None
        fixed = shapely.dwithin(
            shapely.points(xy), area.boundary, 2 * CONTACT_TOLERANCE_M
        )
        corrections = fit_walk_grades(
            grid,
            area,
            (*bands, *turning),
            fixed,
            0.15,
            MAXIMUM_GRADE - 0.0002,
            CROSSING_CROSSFALL - 0.0002,
            surface_grade=1 / 3,
        )
        if corrections is not None:
            break
    else:
        return None
    heights = grid.vertices[:, 2] + corrections
    faces = grid.triangles
    fitted = Mesh(np.c_[xy, heights], faces)
    step = pavement_seam_step(original, fitted, area.boundary)
    if step is None or step > CONTACT_TOLERANCE_M:
        return None
    # The straight approach also has to work through the last pinned row.
    axis = shapely.LineString([[station, 0], pivot])
    check = (*_bands(axis, radius - 0.01), *_bands(arms, radius - 0.01))
    if not usable_turn(fitted, check, disk.buffer(-0.01)):
        return None
    on_lip = shapely.contains_xy(slab, *xy[faces].mean(axis=1).T)
    points = np.c_[xy @ frame + origin, heights]
    footprint = shapely.transform(walk, lambda xy: xy @ frame + origin)
    revised = replace_terrain_patch(
        *sidewalk, points, faces[~on_lip], footprint=footprint
    )
    used, ids = np.unique(faces[on_lip], return_inverse=True)
    return (
        replace(
            tunnel, threshold=(points[used], ids.reshape(-1, 3)), exit_walks=guides
        ),
        revised,
        footprint,
    )


def usable_turn(mesh, bands, disk):
    points, faces = mesh.vertices, mesh.triangles
    panels = shapely.polygons(points[faces, :2])
    usable = shapely.area(panels) > CONTACT_TOLERANCE_M**2
    faces, panels = faces[usable], panels[usable]
    gradients = _face_gradients(points[:, :2], faces, points[:, 2])
    for region, axes in bands:
        hit = shapely.intersects(panels, region)
        if not hit.any() or np.any(
            abs(gradients[hit] @ axes.T) > [MAXIMUM_GRADE, CROSSING_CROSSFALL]
        ):
            return False
    rotating = shapely.intersects(panels, disk)
    return rotating.any() and np.all(
        np.linalg.norm(gradients[rotating], axis=1) <= CROSSING_CROSSFALL
    )


def turn_bands(disk):
    # Every rotating cross axis is within pi/24 of one of twelve
    # unoriented axes. 0.0198 / cos(pi/24) stays below 2 percent.
    bearings = np.arange(12) * np.pi / 12
    directions = np.stack((np.cos(bearings), np.sin(bearings)), axis=1)
    return tuple((disk, np.stack((d, d[::-1] * [-1, 1]))) for d in directions)
