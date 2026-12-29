"""Grade a planned pedestrian link between two retained pavement seams."""

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import PAVED_WALK_MATERIALS
from outshine.terrain.wall_ground import WallGround

from .bridge_junctions import patch_mesh
from .crossing_approaches import _bands
from .passage_pavement import MAXIMUM_GRADE
from .pavement_crossing_fit import CROSSING_CROSSFALL, WALK_GRADE_MARGIN
from .pavement_junction_fit import JUNCTION_BUDGET, fit_walk_grades
from .relative_walk_approaches import _clearance_radius
from .road_grade_contacts import (
    pavement_edge_profile,
    pavement_seam_step,
    surface_index,
)
from .walk_approach_grades import PASSAGE_WIDTH_M

LINK_SPACING_M = 0.4 * PASSAGE_WIDTH_M


def minimum_tie_length(profile):
    """Lower bound from all pairs of transverse seam knots."""
    xyz = shapely.get_coordinates(profile, include_z=True)
    station = np.linalg.norm(xyz[:, :2] - xyz[0, :2], axis=1)
    # For each direction of rise, subtract the allowed crossfall and
    # compare with the lowest adjusted height seen earlier on the seam.
    adjusted = xyz[:, 2, None] * [1, -1] - CROSSING_CROSSFALL * station[:, None]
    rise = (adjusted - np.minimum.accumulate(adjusted, axis=0)).max()
    return max(0.0, rise - 2 * CONTACT_TOLERANCE_M) / (2 * MAXIMUM_GRADE)


def _excess_rise(profile, length):
    return 2 * MAXIMUM_GRADE * (minimum_tie_length(profile) - length)


def fit_pavement_link(
    course,
    footprint,
    width,
    surfaces,
    *,
    maximum_change_m,
    drainage=(),
    landing=None,
    departure=None,
    through=None,
    strict_ties=False,
    surface_grade=None,
):
    spacing = LINK_SPACING_M
    if (
        footprint.geom_type != "Polygon"
        or footprint.is_empty
        or width <= PASSAGE_WIDTH_M
        or not course.is_simple
        or not 0 < course.length * width <= spacing**2 * JUNCTION_BUDGET.max_vertices
        or shapely.get_num_coordinates(course) ** 2 > JUNCTION_BUDGET.max_vertices
    ):
        return None
    points = shapely.get_coordinates(course)
    surface_axes = None
    if through is not None:
        # Keep the lattice aligned with the straight walk. The bounding
        # box of a diagonal in world coordinates includes unrelated land.
        if len(points) != 2:
            return None
        along = (points[1] - points[0]) / course.length
        axes = np.stack((along, along[::-1] * [-1, 1]))
        # With |p| <= g, the chord from (0, b) to (g, sqrt(b² - g²))
        # bounds |q| inside the slope disk. Larger inherited caps need
        # no steeper chord. Elastic ties still need the full diamond.
        weight = 1.0
        if strict_ties and surface_grade > MAXIMUM_GRADE:
            weight = MAXIMUM_GRADE / (
                surface_grade + np.sqrt(surface_grade**2 - MAXIMUM_GRADE**2)
            )
        surface_axes = np.array([[weight, 1], [weight, -1]]) @ axes / np.sqrt(2)
        origin = np.zeros(2)

        def project(shape):
            # Use the same reduction for the first and last vertex of every ring.
            return shapely.transform(
                shape, lambda xy: np.einsum("ij,kj->ik", xy - points[0], axes)
            )

    elif landing is not None:
        # Snap the turning floor and its approach relative to the fixed seam.
        # Moving the map window must not change which side of a grade limit
        # a pinned edge falls on.
        origin = np.zeros(2)

        def project(shape):
            return shapely.transform(shape, lambda xy: xy - points[0])

    else:
        origin = points[0]

        def project(shape):
            return shape

    patch = project(footprint)
    low, high = np.asarray(patch.bounds).reshape(2, 2)
    if np.prod(np.ceil((high - low) / spacing) + 2) > JUNCTION_BUDGET.max_vertices:
        return None
    bounds = footprint.buffer(width).bounds
    local = {
        name: crop_triangles(*surface, bounds) for name, surface in surfaces.items()
    }
    xyz = np.concatenate(
        [local[name][0][local[name][1]] for name in PAVED_WALK_MATERIALS]
    ).reshape(-1, 3)
    pavement = Mesh(xyz, np.arange(len(xyz)).reshape(-1, 3))
    index = surface_index(pavement)
    along = np.stack((points[1] - points[0], points[-1] - points[-2]))
    lateral = along[:, ::-1] * [-1, 1] / np.linalg.norm(along, axis=1)[:, None]
    seams = shapely.linestrings(
        points[[0, -1], None] + width * np.array([[-0.5], [0.5]]) * lateral[:, None]
    )
    if landing is not None:
        seams = seams[:1]
    if departure is not None:
        if not departure.buffer(CONTACT_TOLERANCE_M).covers(seams[0]):
            return None
        seams[0] = departure
    profiles = tuple(pavement_edge_profile(pavement, index, seam) for seam in seams)
    if any(profile is None for profile in profiles):
        return None
    if strict_ties:
        ports = shapely.get_coordinates(through)
        lengths = np.linalg.norm(points - ports, axis=1)
        for profile, length in zip(profiles, lengths, strict=True):
            if _excess_rise(profile, length) > 0:
                return None
    contact_heights = shapely.get_z(
        shapely.line_interpolate_point(profiles, 0.5, normalized=True)
    )
    if landing is not None:
        contact_heights = np.append(contact_heights, landing.level)
    reachable_rise = course.length * MAXIMUM_GRADE + 2 * CONTACT_TOLERANCE_M
    if np.ptp(contact_heights) > reachable_rise:
        return None
    if through is None:
        bands = _bands(course, _clearance_radius(PASSAGE_WIDTH_M) + 0.006)
    else:
        # Keep the full width up to each port and round only the swept
        # passage beyond it. Leave the corners free to meet the end seams.
        deck = through.buffer(_clearance_radius(width) + 0.009, cap_style="flat")
        passage = through.buffer(_clearance_radius(PASSAGE_WIDTH_M) + 0.009)
        bands = ((deck.union(passage), axes),)
    breaks = [project(region.boundary) for region, _ in bands]
    if through is None:
        breaks.extend(map(project, (*seams, *shapely.force_2d(profiles))))
    else:
        # Construct the straight strip and both profiles in the same
        # frame. Independently rotating collinear edges can move a knot
        # just outside the patch and cut across a change in crossfall.
        strip = shapely.box(0, -width / 2, course.length, width / 2)
        if patch.hausdorff_distance(strip) > CONTACT_TOLERANCE_M or patch.interiors:
            return None
        patch = strip
        for x, profile in zip((0, course.length), profiles, strict=True):
            knots = shapely.get_coordinates(project(shapely.force_2d(profile)))
            knots[:, 0] = x
            knots[[0, -1], 1] = [-width / 2, width / 2]
            breaks.append(shapely.LineString(knots))
    if landing is not None:
        breaks.append(project(landing.floor.boundary))
    lattice = patch_mesh(
        patch,
        lambda xy: np.zeros(len(xy)),
        origin,
        spacing,
        breaks=breaks,
    )
    if not 0 < len(lattice.vertices) <= JUNCTION_BUDGET.max_vertices:
        return None
    xy = lattice.vertices[:, :2]
    if through is not None:
        # The lattice rounds local coordinates. Restore the exact far seam
        # before cutting the old walk so narrow gaps cannot span the path.
        xy = xy.copy()
        end = xy[:, 0] == xy[:, 0].max()
        xy[end, 0] = course.length
        xy = xy @ axes + points[0]
    elif landing is not None:
        xy = xy + points[0]
    locations = shapely.points(xy)
    triangles = lattice.triangles
    height = WallGround(local).heights(xy, tolerance=2 * CONTACT_TOLERANCE_M)
    pinned = np.zeros(len(xy), dtype=bool)
    for seam, profile in zip(seams, profiles, strict=True):
        at = shapely.dwithin(locations, seam, 2 * CONTACT_TOLERANCE_M)
        if not at.any():
            return None
        knots = shapely.get_coordinates(profile, include_z=True)
        station = shapely.line_locate_point(seam, shapely.points(knots[:, :2]))
        offset = shapely.line_locate_point(seam, locations[at])
        height[at] = np.interp(offset, station, knots[:, 2])
        if through is None and len(seam.coords) == 2:
            # Rounding an oblique edge can turn three collinear ties into
            # a fully pinned face with a fictitious transverse slope.
            collapsed = at[triangles].all(axis=1)
            if collapsed.any():
                xy = xy.copy()
                xy[at] = shapely.get_coordinates(shapely.line_interpolate_point(seam, offset))
                triangles = triangles[~collapsed]
        pinned |= at
    if not np.isfinite(height).all():
        return None
    if landing is not None:
        on_floor = shapely.dwithin(locations, landing.floor, 2 * CONTACT_TOLERANCE_M)
        if np.any(pinned & on_floor) or np.any(
            abs(height[on_floor] - landing.level) > maximum_change_m
        ):
            return None
        height[on_floor] = landing.level
        pinned |= on_floor | shapely.dwithin(
            locations, landing.rim, 2 * CONTACT_TOLERANCE_M
        )
    mesh = Mesh(np.c_[xy, height], triangles)
    if strict_ties:
        # A pinned transverse edge fixes the derivative on the adjoining
        # triangle. Confine any steeper inherited slope to the first two
        # grid rows at that end. The longitudinal limit stays hard.
        limits = np.full(len(mesh.triangles), surface_grade)
        for seam in seams:
            distance = shapely.distance(locations, seam)
            edge = np.flatnonzero(distance <= 2 * CONTACT_TOLERANCE_M)
            edge = edge[np.argsort(xy[edge] @ axes[1])]
            run = np.diff(xy[edge] @ axes[1])
            if not len(run) or np.any(run <= 0):
                return None
            slope = np.max(abs(np.diff(height[edge]) / run))
            if slope > surface_grade:
                near = (
                    distance[mesh.triangles].min(axis=1)
                    <= spacing + CONTACT_TOLERANCE_M
                )
                limits[near] = slope + WALK_GRADE_MARGIN
        surface_grade = limits
    margin = 0 if through is None else WALK_GRADE_MARGIN
    correction = fit_walk_grades(
        mesh,
        footprint,
        bands,
        pinned,
        maximum_change_m,
        MAXIMUM_GRADE - margin,
        CROSSING_CROSSFALL - margin,
        surface_grade=surface_grade,
        surface_axes=surface_axes,
        strict_ties=strict_ties,
        drainage=drainage,
    )
    if correction is None:
        return None
    fitted = Mesh(np.c_[xy, height + correction], mesh.triangles)
    if through is not None:
        step = pavement_seam_step(pavement, fitted, shapely.multilinestrings(seams))
        if step is None or step > CONTACT_TOLERANCE_M:
            return None
    return fitted
