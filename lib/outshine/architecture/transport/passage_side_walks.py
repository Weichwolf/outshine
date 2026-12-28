"""Fit a step-free side return while retaining the whole junction edge."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.terrain.wall_ground import WallGround

from .crossing_approaches import _local_surfaces
from .heights import _face_gradients
from .passage_pavement import MAXIMUM_GRADE, face_difference_bounds
from .pavement_crossing_fit import CROSSING_CROSSFALL
from .return_walks import transverse_returns
from .road_grade_contacts import pavement_edge_profile, surface_index
from .stair_guards import COMPACT_POST_WIDTH_M
from .tunnel_guards import RAMP_GUARD_OFFSET_M
from .walk_approach_grades import PASSAGE_WIDTH_M


@dataclass(frozen=True, slots=True)
class SideReturn:
    link: shapely.LineString
    course: shapely.LineString
    footprint: shapely.Polygon
    floor: Mesh
    width_m: float
    seam: shapely.LineString


def _fan_bounds(bounds, count):
    """Intersect the left prefix, right suffix and closing triangle at each knot."""
    left, right, closing = np.split(bounds, [count - 1, 2 * (count - 1)])
    return np.maximum.reduce(
        (
            np.r_[-np.inf, np.maximum.accumulate(left)],
            np.r_[np.maximum.accumulate(right[::-1])[::-1], -np.inf],
            closing,
        )
    )


def _apron(profile, edge, along, target):
    """Find a feasible split of the seam between the two landing corners."""
    count = len(profile)
    i = np.arange(count - 1)
    fans = [
        np.column_stack((i + 1, i, np.full_like(i, corner)))
        for corner in (count, count + 1)
    ]
    closing = np.column_stack(
        (np.full(count, count), np.full(count, count + 1), np.arange(count))
    )
    faces = np.vstack((*fans, closing))
    v = np.vstack((profile, np.c_[edge, np.zeros(2)]))
    axes = np.column_stack((along, along[::-1] * [-1, 1]))
    bias = _face_gradients(v[:, :2], faces, v[:, 2]) @ axes
    gain = _face_gradients(v[:, :2], faces, np.r_[np.zeros(count), 1.0, 1.0]) @ axes
    lo, hi = -np.inf, np.inf
    for a, b, limit in zip(
        gain.T, bias.T, (MAXIMUM_GRADE, CROSSING_CROSSFALL), strict=True
    ):
        low, high = face_difference_bounds(
            len(a), np.arange(len(a)), a, b, limit - 1e-7
        )
        low[(abs(a) <= 1e-12) & (abs(b) > limit)] = np.inf
        lo = np.maximum(lo, _fan_bounds(low, count))
        hi = np.minimum(hi, -_fan_bounds(-high, count))
    feasible = np.flatnonzero((lo <= hi) & np.isfinite(lo))
    if not len(feasible):
        return None
    pivot = feasible[np.argmin(abs(feasible - count // 2))]
    level = np.clip(target, lo[pivot], hi[pivot])
    selected = np.r_[np.where(i < pivot, i, i + count - 1), 2 * (count - 1) + pivot]
    if np.any(
        abs(bias[selected] + level * gain[selected])
        > [MAXIMUM_GRADE, CROSSING_CROSSFALL]
    ):
        return None
    v[-2:, 2] = level
    return Mesh(v, faces[selected])


def _join_apron(apron, pad, across):
    # The retaining-wall pass needs a shared interior edge here.
    # Both transverse layouts start with the two pad corners.
    count = len(apron.vertices) - 2
    first = pad.vertices[:2]
    corners_at_pad = np.argsort(first[:, :2] @ across)
    mapping = np.r_[np.arange(count), count + corners_at_pad]
    vertices = np.vstack((apron.vertices[:-2], pad.vertices))
    faces = np.vstack((mapping[apron.triangles], pad.triangles + count))
    return Mesh(vertices, faces)


def side_opening(link, area, width):
    """Find the full-width contact where a branch clears the main pavement."""
    start, end = np.asarray(link.coords)
    if link.length <= 3 * width or not area.covers(shapely.Point(start)):
        return None
    along = (end - start) / link.length
    across = along[::-1] * [-1, 1]
    corners = []
    for offset in (-width / 2, width / 2):
        rail = shapely.LineString(np.asarray(link.coords) + offset * across)
        hit = rail.intersection(area.boundary)
        if hit.geom_type != "Point" or hit.is_empty or rail.project(hit) >= width:
            return None
        corners.append(hit.coords[0])
    seam = shapely.LineString(corners)
    if area.boundary.buffer(CONTACT_TOLERANCE_M).covers(seam):
        return seam


def side_return(link, area, floor, width, pavement, reserved, surfaces):
    """Consider wider pairs first. Leave the terminal building opening for joint design."""
    seam = side_opening(link, area, width)
    if seam is None:
        return None
    profile = pavement_edge_profile(floor, surface_index(floor), seam)
    if profile is None:
        return None
    start, end = np.asarray(link.coords)
    along = (end - start) / link.length
    across = along[::-1] * [-1, 1]
    z = WallGround.from_triangles(pavement.vertices[pavement.triangles]).heights(
        end[None]
    )[0]
    knots = np.asarray(profile.coords)
    if not np.isfinite(z):
        return None
    # Keep the straight option whenever the seam height range still
    # admits the rise over the entire arm.
    rise = abs(z - np.clip(z, knots[:, 2].min(), knots[:, 2].max()))
    if rise <= MAXIMUM_GRADE * link.length:
        return None
    allowance = RAMP_GUARD_OFFSET_M + COMPACT_POST_WIDTH_M
    strip = link.buffer(width / 2 + CONTACT_TOLERANCE_M, cap_style="square")
    minimum = PASSAGE_WIDTH_M + 2 * allowance
    reach = 2 * link.length + np.max(abs(z - knots[:, 2])) / MAXIMUM_GRADE
    window = link.buffer(reach)
    local = _local_surfaces(surfaces, window, set(surfaces) - set(SOIL_MATERIALS))
    panels = [shape for _, _, shapes in local.values() for shape in shapes]
    blocked = shapely.STRtree(panels)
    # Search a centimetre grid in order of width lost, then apron length.
    for loss in range(int(np.floor((width - minimum) * 100 + 1e-8)) + 1):
        span = width - loss / 100
        for offset in range(round(100 * allowance) + 1):
            origin = start + (width + offset / 100) * along
            axis = shapely.LineString([origin, end])
            edge = origin + np.array([[-0.5], [0.5]]) * span * across
            apron = _apron(knots, edge, along, z)
            if apron is None:
                continue
            for plan in transverse_returns(axis, (apron.vertices[-1, 2], z), span):
                if plan.footprint.distance(area) < 2 * allowance:
                    continue
                extra = plan.footprint.difference(strip)
                if extra.dwithin(reserved, allowance) or len(
                    blocked.query(extra, "intersects")
                ):
                    continue
                patch = shapely.Polygon([*seam.coords, *edge[::-1]])
                footprint = plan.footprint.union(patch)
                if footprint.geom_type != "Polygon":
                    continue
                joined = _join_apron(apron, plan.floor, across)
                course = shapely.LineString([start, *plan.course.coords[1:]])
                return SideReturn(link, course, footprint, joined, span, seam)
    return None
