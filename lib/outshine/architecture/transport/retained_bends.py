"""Carry a retained walk around mapped corners on a shared pavement mesh."""

import numpy as np
import shapely
from scipy.spatial import Delaunay, QhullError

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.wall_ground import WallGround

from .crossing_approaches import _bands
from .heights import _face_gradients
from .passage_pavement import MAXIMUM_GRADE
from .passage_side_walks import side_opening
from .pavement_crossing_fit import CROSSING_CROSSFALL
from .pavement_junction_fit import JUNCTION_BUDGET, fit_walk_grades
from .pavement_links import LINK_SPACING_M, minimum_tie_length
from .relative_walk_approaches import _clearance_radius
from .road_grade_contacts import (
    pavement_edge_profile,
    pavement_seam_step,
    surface_index,
)
from .walk_approach_grades import PASSAGE_WIDTH_M


def _interior_rows(lengths, available):
    """Remove only surplus rows, choosing the smallest resulting interval."""
    counts = np.ceil(lengths / LINK_SPACING_M).astype(int) - 1
    for _ in range(counts.sum() - available):
        # After removing a row, the old row count is the new interval count.
        spacing = np.divide(
            lengths, counts, out=np.full(len(counts), np.inf), where=counts > 0
        )
        counts[np.argmin(spacing)] -= 1
    return counts


def _bend_grid(area, rows, corner, axes):
    points = np.concatenate(rows)
    _, ids = np.unique(points.round(7), axis=0, return_index=True)
    if len(ids) > JUNCTION_BUDGET.max_vertices:
        return None
    xy = points[ids]
    # Rectangular cells have two valid Delaunay diagonals. Break ties
    # in the straight leg's frame by one contact tolerance per interval.
    # Only connectivity uses these coordinates. Keep all positions exact.
    plane = (xy - corner) @ axes.T
    plane[:, 0] += plane[:, 1] * (CONTACT_TOLERANCE_M / LINK_SPACING_M)
    try:
        faces = Delaunay(plane).simplices
    except QhullError:
        return None
    # The convex hull bridges the inside of the bend. Only keep cells
    # on the pavement and check both sides of the resulting boundary.
    tol = CONTACT_TOLERANCE_M
    panels = shapely.polygons(xy[faces])
    keep = shapely.contains_xy(area, *xy[faces].mean(axis=1).T) & (
        shapely.area(panels) > tol**2
    )
    cover = shapely.union_all(panels[keep])
    if not cover.buffer(tol).covers(area) or not area.buffer(tol).covers(cover):
        return None
    return xy, faces[keep]


def _peak_projection(gradients, first, last):
    """Maximum absolute slope as one axis turns through the smaller angle."""
    endpoints = np.abs(gradients @ np.stack([first, last]).T).max(axis=1)
    # An interior maximum requires alignment with the gradient or its
    # negative. The two signed cross products then have the same sign.
    left = gradients @ (first[::-1] * [-1, 1])
    right = gradients @ (last[::-1] * [1, -1])
    return np.where(left * right >= 0, np.linalg.norm(gradients, axis=1), endpoints)


def _can_turn(mesh, corner, radius, first, last):
    xy = mesh.vertices[:, :2]
    faces = mesh.triangles
    disk = shapely.Point(corner).buffer(radius)
    near = shapely.intersects(shapely.polygons(xy[faces]), disk)
    if not near.any():
        return False
    gradients = _face_gradients(xy, faces[near], mesh.vertices[:, 2])
    return all(
        np.all(_peak_projection(gradients, start, end) <= limit)
        for start, end, limit in zip(
            first, last, (MAXIMUM_GRADE, CROSSING_CROSSFALL), strict=True
        )
    )


def _outer_band(leg, port, profile, spacing, width, mode):
    """Extend full width towards the fixed seam without steepening its crossfall."""
    start, end = np.asarray(leg.coords)
    along = (end - start) / leg.length
    length = (port - start) @ along
    if mode == "rows":
        # Any earlier complete row violates the seam rise bound.
        length = min(length, spacing * np.ceil(minimum_tie_length(profile) / spacing))
    # On a fixed edge, each interval fixes the transverse derivative
    # of its incident face. Its peak is a lower bound for the entire tie.
    edges = np.diff(profile.coords, axis=0)
    crossfall = np.max(abs(edges[:, 2]) / np.linalg.norm(edges[:, :2], axis=1))
    walk = shapely.LineString([start + length * along, end])
    return walk.buffer(width / 2 + 0.009, cap_style="flat"), max(
        CROSSING_CROSSFALL, crossfall + 1e-7
    )


def fit_retained_bend(
    course,
    area,
    width,
    through,
    straight,
    pavement,
    ground,
    limit,
    *,
    full_width=False,
    outer=None,
    arms=(),
    connected=(),
    drainage=(),
    side_links=(),
    maximum_change_m=None,
):
    """Keep the previous full-width strip and every swept leg hard."""
    clearance = _clearance_radius(PASSAGE_WIDTH_M)
    radius = clearance + 0.009
    if (
        width / 2 <= radius
        or course.length * width > LINK_SPACING_M**2 * JUNCTION_BUDGET.max_vertices
    ):
        return None
    index = surface_index(pavement)
    bands = list(_bands(through, radius))
    ties, seams = [], []
    # Put rows on either side of the swept strip so the shoulders can
    # change slope independently of the walking surface.
    half = np.linspace(0, radius, 3)
    side = np.linspace(
        radius, width / 2, 1 + int(np.ceil((width / 2 - radius) / LINK_SPACING_M))
    )
    offsets = np.r_[half[:-1], side]
    offsets = np.r_[-offsets[:0:-1], offsets]
    rows = [shapely.get_coordinates(area)[1:]]
    legs = list(shapely.get_segments(course))
    main_count = len(legs)
    ports = {len(legs) - 1: (-1, through.coords[-1])}
    if arms:
        # A link between two turns has no fixed profile. Only the
        # remote outside edges of the network stay pinned.
        nodes = set()
        for line, walk in arms:
            nodes.add(line.coords[0])
            if line != walk:
                ports[len(legs)] = (-1, walk.coords[-1])
            legs.append(line)
            bands.extend(_bands(walk, radius))
        # Across 12 headings the closest transverse axis is at most
        # 7.5 degrees away. 0.0198 / cos(7.5 deg) is below 2%.
        for node in sorted(nodes):
            disk = shapely.Point(node).buffer(radius)
            for angle in np.arange(12) * (np.pi / 12):
                x, y = np.cos(angle), np.sin(angle)
                bands.append((disk, np.array([[x, y], [-y, x]])))
    else:
        ports[0] = (0, through.coords[0])
    profiles = {}
    for i, (end, _) in ports.items():
        across = bands[i][1][1]
        seam = shapely.LineString(
            legs[i].coords[end] + width * np.array([[-0.5], [0.5]]) * across
        )
        profile = pavement_edge_profile(pavement, index, seam)
        if profile is None:
            return None
        seams.append(seam)
        profiles[i] = profile
        rows.append(shapely.get_coordinates(profile))

    # Reserve the corners, seam knots and port rows.
    remaining = JUNCTION_BUDGET.max_vertices - sum(map(len, rows))
    available = remaining // len(offsets) - len(ports)
    if available < len(legs):
        return None
    counts = _interior_rows(shapely.length(legs), available)
    for i, leg in enumerate(legs):
        start = np.asarray(leg.coords[0])
        _, axes = bands[i]
        along, across = axes
        run = np.linspace(0, leg.length, counts[i] + 2)[1:-1]
        transverse = limit
        if i in ports:
            end, point = ports[i]
            port = np.asarray(point)
            run = np.r_[run, (port - start) @ along]
            if outer is not None:
                region, cap = _outer_band(
                    leg if i == 0 else leg.reverse(),
                    port,
                    profiles[i],
                    leg.length / (counts[i] + 1),
                    width,
                    "ports" if i >= main_count else outer,
                )
                bands.append((region, axes))
                transverse = min(limit, cap)
        elif arms and (i == 0 or i >= main_count):
            bands.append((leg.buffer(width / 2 + 0.009, cap_style="flat"), axes))
        centres = start + run[:, None] * along
        rows.append((centres[:, None] + offsets[:, None] * across).reshape(-1, 2))
        # Keep the main walk and any inter-junction link hard. Minimize
        # the common excess only beyond the outer walking ports.
        elastic = (i >= main_count and i in ports) if arms else i == 0
        if leg in connected:
            # Use the walking bound itself, without the numerical allowance
            # for steeper transition seams. The fixed edge remains pinned.
            transverse = CROSSING_CROSSFALL
            elastic = False
        ties.append(
            (leg.buffer(width / 2 + 0.009, cap_style="flat"), axes, elastic, transverse)
        )
    straight_frame = bands[main_count - 1 if side_links else 1][1]
    bands.append((straight.buffer(width / 2 + 0.009, cap_style="flat"), straight_frame))
    if side_links:
        # Preserve the observed junction heights and leave room to turn
        # across the main path onto each outgoing side walk.
        contacts = np.asarray([link.coords[0] for link in side_links])
        rows.append(contacts)
        openings = []
        for link in side_links:
            seam = side_opening(link, area, width)
            if seam is None:
                return None
            openings.append(seam)
            rows.append(shapely.get_coordinates(seam))
            bands.extend(_bands(link, width / 2 + 0.01))
        # Sample the boundaries of narrow gaps between parallel flights.
        # Otherwise Delaunay can cut across a re-entrant corner.
        rows.append(
            shapely.get_coordinates(shapely.segmentize(area.boundary, 0.15 * width))
        )
    if drainage or side_links:
        for i, centre in enumerate(course.coords[1:-1]):
            first, last = bands[i][1], bands[i + 1][1]
            # At most 3.75 degrees from a tested heading, so the
            # longitudinal projection stays below 0.0798 / cos(3.75°).
            angle = np.arctan2(last[0] @ first[1], last[0] @ first[0])
            steps = int(np.ceil(abs(angle) / (np.pi / 24)))
            for theta in np.linspace(0, angle, steps + 1)[1:-1]:
                x, y = np.cos(theta), np.sin(theta)
                bands.append(
                    (
                        shapely.Point(centre).buffer(radius),
                        np.array([[x, y], [-y, x]]) @ first,
                    )
                )
    grid = _bend_grid(area, rows, course.coords[1], bands[1][1])
    if grid is None:
        return None
    xy, faces = grid
    tol = CONTACT_TOLERANCE_M
    heights = WallGround.from_triangles(ground.vertices[ground.triangles]).heights(
        xy, tolerance=2 * tol
    )
    pinned = np.zeros(len(xy), dtype=bool)
    locations = shapely.points(xy)
    for seam, profile in zip(seams, profiles.values(), strict=True):
        at = shapely.dwithin(locations, seam, 2 * tol)
        knots = np.asarray(profile.coords)
        heights[at] = np.interp(
            shapely.line_locate_point(seam, locations[at]),
            shapely.line_locate_point(seam, shapely.points(knots[:, :2])),
            knots[:, 2],
        )
        pinned |= at
    if not np.isfinite(heights).all():
        return None
    if maximum_change_m is None:
        maximum_change_m = width / 2 if full_width else 0.5
    outlets = np.flatnonzero(pinned) if side_links else ()
    if side_links:
        # A fixed centre alone permits a sawtooth at the edge. The side
        # ramp needs one level section, including both exact corners.
        for contact, seam in zip(contacts, openings, strict=True):
            knot = np.linalg.norm(xy - contact, axis=1) <= tol
            if not knot.any():
                return None
            at = shapely.dwithin(locations, seam, 2 * tol)
            level = heights[knot][0]
            if np.any(abs(heights[at] - level) > maximum_change_m) or np.any(
                abs(heights[at & pinned] - level) > tol
            ):
                return None
            heights[at] = level
            pinned |= at
            pinned |= knot
    correction = fit_walk_grades(
        Mesh(np.c_[xy, heights], faces),
        area,
        bands,
        pinned,
        maximum_change_m,
        MAXIMUM_GRADE - 0.0002,
        CROSSING_CROSSFALL - 0.0002,
        surface_grade=limit,
        tie_bands=ties,
        strict_ties=full_width and not arms,
        minimize_peak=full_width,
        drainage=drainage,
        outlets=outlets,
    )
    if correction is None:
        return None
    fitted = Mesh(np.c_[xy, heights + correction], faces)
    for i, corner in enumerate(course.coords[1:-1]):
        if not _can_turn(fitted, corner, radius, bands[i][1], bands[i + 1][1]):
            return None
    if arms:
        panels = shapely.polygons(xy[faces])
        for node in nodes:
            disk = shapely.Point(node).buffer(clearance)
            near = shapely.intersects(panels, disk)
            if not near.any():
                return None
            gradients = _face_gradients(xy, faces[near], fitted.vertices[:, 2])
            if not np.all(np.linalg.norm(gradients, axis=1) <= CROSSING_CROSSFALL):
                return None
    step = pavement_seam_step(pavement, fitted, shapely.multilinestrings(seams))
    if step is None or step > tol:
        return None
    return fitted
