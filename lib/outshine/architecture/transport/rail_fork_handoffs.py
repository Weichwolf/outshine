"""Fit a bridge turnout back to an existing ordinary rail formation."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.affinity import affine_transform
from shapely.ops import substring

from outshine.geometry.mesh_crop import crop_triangles

from .bridge_passages import PROFILE_SPACING_M
from .rail_approaches import RAIL_CONTACT_TOLERANCE_M, RailFormation
from .rail_ballast import RailBallastAnchor
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH, MAXIMUM_RAIL_GRADE
from .rail_turnouts import ALIGNMENT_ALLOWANCE_M
from .shared_rail import fit_rail_bed, retained_bed_ends


@dataclass(frozen=True, slots=True)
class RailForkHandoff:
    formation: RailFormation
    deck_anchor: RailBallastAnchor
    blocked: shapely.Geometry
    extent: shapely.Polygon
    support: shapely.Geometry


def _matching_axis(terminal, retained):
    tolerance = RAIL_CONTACT_TOLERANCE_M
    centre, inside = np.asarray(terminal.continuation.coords[:2])
    outward = centre - inside
    outward /= np.linalg.norm(outward)
    point = shapely.Point(centre)
    if not retained.footprint.dwithin(point, tolerance):
        return None
    axis = shapely.LineString(retained.centreline)
    if not axis.is_simple or not axis.dwithin(point, tolerance):
        return None
    start = axis.project(point)
    probe = min(PROFILE_SPACING_M, start, axis.length - start)
    if probe <= tolerance:
        return None
    tangent = np.subtract(
        axis.interpolate(start + probe).coords[0],
        axis.interpolate(start - probe).coords[0],
    )
    tangent /= np.linalg.norm(tangent)
    if abs(tangent @ outward) < np.cos(ALIGNMENT_ALLOWANCE_M / (BALLAST_WIDTH / 2)):
        return None
    if tangent @ outward < 0:
        axis = axis.reverse()
        start = axis.length - start
    if not retained.footprint.buffer(tolerance).covers(terminal.section):
        return None
    return axis, start


def _longer_layout(layout, branch):
    def extend(axis):
        if axis.coords[0] == branch.coords[0]:
            return extend(axis.reverse()).reverse()
        if axis.coords[-1] != branch.coords[0]:
            return axis
        return shapely.remove_repeated_points(
            shapely.LineString([*axis.coords, *branch.coords[1:]]),
            tolerance=RAIL_CONTACT_TOLERANCE_M,
        )

    return replace(
        layout,
        ordinary=tuple(extend(axis) for axis in layout.ordinary),
        turnouts=tuple(
            replace(switch, main=extend(switch.main), branch=extend(switch.branch))
            for switch in layout.turnouts
        ),
    )


def _retained_tail(formation, products, tail, anchor):
    centre, inner = np.asarray(anchor.continuation.coords[:2])
    forward = centre - inner
    forward /= np.linalg.norm(forward)
    frame = np.stack((forward, forward[::-1] * [-1, 1]))
    local = affine_transform(formation.footprint, (*frame.ravel(), *(-frame @ centre)))
    _, low, end, high = local.bounds
    margin = RAIL_CONTACT_TOLERANCE_M
    window = shapely.box(0, low - margin, end + margin, high + margin)
    half = affine_transform(window, (*frame.T.ravel(), *centre))
    extent = formation.footprint.intersection(half)
    if extent.geom_type != "Polygon" or not extent.buffer(margin).covers(tail):
        return None
    cropped = []
    for material, vertices, faces in products:
        points = vertices.copy()
        points[:, :2] = (points[:, :2] - centre) @ frame.T
        points, triangles = crop_triangles(points, faces, window.bounds)
        points[:, :2] = points[:, :2] @ frame + centre
        cropped.append((material, points, triangles))
    return (
        replace(
            formation,
            footprint=extent,
            centreline=np.asarray(tail.coords),
            open_ends=(*formation.open_ends, anchor.section),
        ),
        tuple(cropped),
    )


def _extension(terminal, axis, start, stop, retained, blocked):
    half = BALLAST_WIDTH / 2
    collar = substring(axis, max(0.0, start - BALLAST_WIDTH), stop).buffer(
        half, cap_style="flat", join_style="mitre"
    )
    if blocked.intersection(collar).area > 1e-6 or not retained.footprint.buffer(
        RAIL_CONTACT_TOLERANCE_M
    ).covers(collar):
        return None
    branch = list(substring(axis, start, stop).coords)
    branch[0] = terminal.continuation.coords[0]
    centre, inner = np.asarray(branch)[[-1, -2]]
    direction = inner - centre
    direction /= np.linalg.norm(direction)
    section = shapely.LineString(
        centre + np.array([-half, half])[:, None] * direction[::-1] * [-1, 1]
    )
    return (
        shapely.LineString(branch),
        collar,
        RailBallastAnchor(
            shapely.LineString((centre, inner)), section, retained.surface
        ),
    )


def fit_rail_fork_handoff(
    plan, previous, height, tunnels, overpasses, *, deck, deck_height
):
    formation = plan.formation
    if formation.layout is None or formation.layout.diamonds:
        return None
    crop = plan.extent.buffer(-BALLAST_WIDTH / 2).boundary
    try:
        ends = retained_bed_ends(formation, (plan.deck_anchor,), crop=crop)
    except ValueError:
        return None
    matches = []
    for end in ends:
        for retained, products in previous:
            if retained.running_axes or retained.gauge_m != formation.gauge_m:
                continue
            axis = _matching_axis(end, retained)
            if axis is not None:
                matches.append((end, retained, products, *axis))
    if len(matches) != 1:
        return None
    ((terminal, retained, products, axis, start),) = matches
    xy = np.asarray([terminal.continuation.coords[0]])
    rise = abs(
        formation.surface.partition_heights(xy)[0]
        - retained.surface.partition_heights(xy)[0]
    )
    origin = np.asarray([plan.deck_anchor.continuation.coords[0]])
    adjustment = abs(
        plan.deck_anchor.retained.partition_heights(origin)[0]
        - height(origin)[0]
        - BALLAST_DEPTH
    )
    if not np.isfinite([rise, adjustment]).all():
        return None
    minimum = max(BALLAST_WIDTH, rise / MAXIMUM_RAIL_GRADE)
    for run in (minimum, 1.5 * minimum, 2 * minimum):
        stop = start + run
        if stop + PROFILE_SPACING_M >= axis.length:
            break
        join = _extension(terminal, axis, start, stop, retained, plan.blocked)
        if join is None:
            continue
        branch, collar, anchor = join
        outline = formation.footprint.union(collar, grid_size=1e-6)
        if outline.geom_type != "Polygon":
            continue
        layout = _longer_layout(formation.layout, branch)
        fit = fit_rail_bed(
            outline,
            layout,
            layout.axes,
            height,
            tuple(
                t
                for t in tunnels
                if outline.intersects(t.footprint.difference(t.openings))
            ),
            tuple(d for d in overpasses if outline.intersects(d.footprint)),
            approach_adjustment_m=adjustment,
            anchors=(plan.deck_anchor, anchor),
            fixed_deck=(deck, lambda xy: deck_height(xy) + BALLAST_DEPTH),
        )
        if fit is not None:
            tail = _retained_tail(
                retained, products, substring(axis, stop, axis.length), anchor
            )
            if tail is not None:
                return fit, tail
    return None
