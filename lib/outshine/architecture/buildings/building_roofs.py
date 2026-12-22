"""Pitched roof surfaces within mapped building envelopes."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.architecture.buildings.modelling import (
    SkeletonBudgetExceeded,
    SkeletonLimits,
    prepare_hip,
)
from outshine.architecture.buildings.section_roofs import RoofSection, section_vertices

from .gable_windows import JAMB_CLEARANCE_M, GableWindow, fit_gable_window
from .roof_edges import FASCIA_DEPTH_M, GABLE_OVERHANG_M, GableOverhang, extended_gable

DEFAULT_PITCH = np.tan(np.deg2rad(28))
MIN_GABLE_AREA = 55.0
FLAT_FALLBACK_TYPES = {"garage", "industrial", "parking", "shed", "warehouse"}
HIP_LIMITS = SkeletonLimits(vertices=96, nodes=384)


@dataclass(frozen=True)
class Gable:
    eave: float
    section: RoofSection


@dataclass(frozen=True)
class PitchedRoof:
    eave: float
    surface: np.ndarray
    ends: np.ndarray
    windows: tuple[GableWindow, ...] = ()
    overhang: GableOverhang | None = None


def _gable_axes(footprints, heights, tags, rows):
    """Choose roof directions from the same oriented rectangles as individual gables."""
    shapes = np.asarray([tags[i].get("roof:shape", tags[i].get("roof_shape")) for i in rows], dtype=object)
    inferred = np.fromiter((s is None for s in shapes), bool, len(rows))
    allowed = np.fromiter(
        (tags[i].get("building", tags[i].get("class")) not in FLAT_FALLBACK_TYPES for i in rows),
        bool, len(rows),
    )
    height = heights[rows]
    lots = footprints[rows]
    area = shapely.area(lots)
    infer = allowed & (height >= 6) & (height <= 27) & (area >= MIN_GABLE_AREA) & (area <= 1100)
    selected = np.where(inferred, infer, ((shapes == "gable") | (shapes == "gabled")) & (height >= 5.5))
    selected &= shapely.get_num_interior_rings(lots) == 0
    envelopes = shapely.minimum_rotated_rectangle(shapely.convex_hull(lots[selected]))
    size = shapely.area(envelopes)
    valid = size > 0
    if not valid.any():
        return rows[:0], np.empty((0, 2))
    # A degenerate rectangle can be a line or point without four corners.
    ids = np.flatnonzero(selected)[valid]
    corners = shapely.get_coordinates(envelopes[valid]).reshape(-1, 5, 2)
    edges = np.diff(corners, axis=1)
    widths = np.linalg.norm(edges, axis=2)
    short, long = widths.min(axis=1), widths.max(axis=1)
    regular = (area[ids] >= 0.86 * size[valid]) & (short >= 4.5) & (long >= 1.16 * short)
    take = np.flatnonzero(~inferred[ids] | regular)
    if not len(take):
        return rows[:0], np.empty((0, 2))
    rows = rows[ids[take]]
    across = np.fromiter((tags[i].get("roof:orientation") == "across" for i in rows), bool, len(rows))
    edge = np.where(across, widths[take].argmax(axis=1), widths[take].argmin(axis=1))
    axes = edges[take, edge] / widths[take, edge, None]
    for axis, i in zip(axes, rows, strict=True):
        if "roof:direction" in tags[i]:
            direction = _roof_number(tags[i]["roof:direction"])
            if np.isfinite(direction):
                bearing = np.deg2rad(direction)
                axis[:] = np.sin(bearing), np.cos(bearing)
    axes[(axes[:, 0] < 0) | ((axes[:, 0] == 0) & (axes[:, 1] < 0))] *= -1
    return rows, axes


def _gable_plans(footprints, bottoms, tops, tags, rows, minimum_rise):
    """Measure spans across complete footprints before constructing any roof meshes."""
    if not len(rows):
        return {}
    rows, axes = _gable_axes(footprints, tops - bottoms, tags, rows)
    if not len(rows):
        return {}
    xy, owner = shapely.get_coordinates(footprints[rows], return_index=True)
    run = xy[:, 0] * axes[owner, 0] + xy[:, 1] * axes[owner, 1]
    starts = np.r_[0, np.flatnonzero(np.diff(owner)) + 1]
    first, last = np.minimum.reduceat(run, starts), np.maximum.reduceat(run, starts)
    height = tops[rows] - bottoms[rows]
    rise = np.minimum(np.minimum((last - first) * 0.5 * DEFAULT_PITCH, height * 0.27), 4.5)
    for j, i in enumerate(rows):
        if "roof:height" in tags[i]:
            value = _roof_number(tags[i]["roof:height"])
            if np.isfinite(value):
                rise[j] = value
    eaves = tops[rows] - rise
    keep = (rise >= 0.55) & (rise <= height - 3.0)
    # Local shared roofs still need the hip fallback if gable construction fails.
    if minimum_rise is not None:
        keep &= tops[rows] - eaves >= minimum_rise[rows]
    result = {}
    for j in np.flatnonzero(keep):
        i, left, right, eave = rows[j], first[j], last[j], eaves[j]
        knots = ((left, eave), ((left + right) / 2, tops[i]), (right, eave))
        result[i] = Gable(eave, RoofSection(knots, tuple(axes[j])))
    return result


def _roof_number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return np.nan


def gable_plan(footprint, bottom, top, tags):
    plans = _gable_plans(
        np.asarray([footprint]), np.asarray([bottom]), np.asarray([top]), [tags], np.array([0]), None,
    )
    return plans.get(0)


def gable_ends(footprint, plan, windows=None, neighbours=()):
    axis = np.asarray(plan.section.axis_xy)
    middle = plan.section.knots[1][0]
    knots = np.asarray(plan.section.knots)
    xy = np.asarray(shapely.orient_polygons(footprint).exterior.coords)
    run = xy[:, 0] * axis[0] + xy[:, 1] * axis[1]
    eave = plan.eave
    triangles = []
    for a, b, u, v in zip(xy[:-1], xy[1:], run[:-1], run[1:], strict=True):
        if min(u, v) < middle < max(u, v):
            crossing = a + (b - a) * ((middle - u) / (v - u))
            if windows is not None:
                fitted = fit_gable_window(footprint, a, b, crossing, plan, neighbours)
                if fitted is not None:
                    window, wall = fitted
                    windows.append(window)
                    triangles.extend(wall.reshape(-1, 3, 3))
                    continue
            sections = [(a, crossing, u, middle), (crossing, b, middle, v)]
        else:
            sections = [(a, b, u, v)]
        for left, right, start, stop in sections:
            za, zb = np.interp([start, stop], knots[:, 0], knots[:, 1])
            lower_a, lower_b = [*left, eave], [*right, eave]
            upper_b, upper_a = [*right, zb], [*left, za]
            if zb > eave + 1e-8:
                triangles.append((lower_a, lower_b, upper_b))
            if za > eave + 1e-8:
                triangles.append((lower_a, upper_b, upper_a))
    return np.asarray(triangles).reshape(-1, 3)


def compile_gable(footprint, plan, windows=None, neighbours=()):
    try:
        vertices = section_vertices(footprint, plan.section)
    except (ValueError, shapely.GEOSException):
        return None
    return vertices, gable_ends(footprint, plan, windows, neighbours)


def hip_roof(footprint, bottom, top, tags):
    try:
        plan = prepare_hip(footprint, method="contour", limits=HIP_LIMITS)
    except (ValueError, SkeletonBudgetExceeded, shapely.GEOSException):
        return None
    rise = _roof_number(tags.get("roof:height"))
    if not np.isfinite(rise):
        rise = min(plan.distances_m.max() * DEFAULT_PITCH, (top - bottom) * 0.27, 4.5)
    if not 0.55 <= rise <= top - bottom - 3.0:
        return None
    eave = top - rise
    triangles = shapely.get_parts(
        shapely.constrained_delaunay_triangles([facet.polygon for facet in plan.facets])
    )
    xy = (
        shapely.get_coordinates(shapely.orient_polygons(triangles))
        .reshape(-1, 4, 2)[:, :3]
        .reshape(-1, 2)
    )
    elevations = dict(
        zip(
            map(tuple, plan.positions_m),
            eave + plan.distances_m * plan.factor(rise, "byHeight"),
            strict=True,
        )
    )
    surface = np.column_stack((xy + plan.origin, [elevations[tuple(p)] for p in xy]))
    return PitchedRoof(eave, surface, np.empty((0, 3)))


def pitched_roof(
    footprint, bottom, top, tags, *, gable, infer_hip, sites, group, tops, fits=None, overhangs=True
):
    shape = tags.get("roof:shape", tags.get("roof_shape"))
    if gable is not None:
        # Check regional eaves before fitting windows and triangulating.
        # Keep the hip fallback when a failed gable could change the rise.
        if fits is not None and not infer_hip and not fits(gable.eave):
            return None
        # Regional shells consume the gable wall and its openings, but
        # omit the projecting rim. Only nearby jamb obstacles matter then.
        reach = 4 * GABLE_OVERHANG_M if overhangs else 2 * JAMB_CLEARANCE_M
        near = sites.query(footprint, "dwithin", distance=reach)
        adjacent = [i for i in near if i not in group]

        def obstacles(level):
            return tuple(sites.geometries[i] for i in adjacent if tops[i] >= level)

        # A wing can reach the soffit while leaving the attic wall exposed.
        rim = None
        if overhangs:
            extended = extended_gable(gable.section)
            underside = min(z for _, z in extended.knots) - FASCIA_DEPTH_M
            rim = GableOverhang(footprint, extended, obstacles(underside))
        windows = []
        mesh = compile_gable(footprint, gable, windows, obstacles(gable.eave))
        if mesh is not None:
            if fits is not None and infer_hip and not fits(gable.eave):
                return None
            return PitchedRoof(gable.eave, *mesh, tuple(windows), rim)
    if shape == "hipped" or (
        shape is None
        and infer_hip
        and 10 <= top - bottom <= 27
        and 120 <= footprint.area <= 5500
        and tags.get("building", tags.get("class")) not in FLAT_FALLBACK_TYPES
    ):
        roof = hip_roof(footprint, bottom, top, tags)
        if roof is not None and (fits is None or fits(roof.eave)):
            return roof
    return None


def shared_roof_components(footprints, tops, tags, eligible, contacts):
    links = [[] for _ in footprints]
    for a, b in contacts:
        if not eligible[a] or not eligible[b] or abs(tops[a] - tops[b]) > 0.75:
            continue
        ta, tb = tags[a], tags[b]
        shape = ta.get("roof:shape", ta.get("roof_shape"))
        if shape not in (None, "hipped", "gabled", "gable") or shape != tb.get(
            "roof:shape", tb.get("roof_shape")
        ):
            continue
        if any(
            key.startswith("roof:") and key != "roof:shape"
            for record in (ta, tb)
            for key in record
        ):
            continue
        if any(
            t.get("building", t.get("class")) in FLAT_FALLBACK_TYPES for t in (ta, tb)
        ):
            continue
        x, y = footprints[a], footprints[b]
        if min(x.area, y.area) < MIN_GABLE_AREA:
            continue
        contact = x.intersection(y)
        if contact.length >= 1.2 and contact.area <= min(
            4.0, x.area * 0.05, y.area * 0.05
        ):
            links[a].append(b)
            links[b].append(a)
    seen = set()
    for i, adjacent in enumerate(links):
        if not adjacent or i in seen:
            continue
        group = [i]
        seen.add(i)
        for j in group:
            for k in links[j]:
                if k not in seen:
                    seen.add(k)
                    group.append(k)
        if 2 <= len(group) <= 12 and np.ptp(tops[group]) <= 0.75:
            yield group


def plan_roofs(
    footprints, bottoms, tops, tags, eligible, *, minimum_rise=0.0, infer_hip=True, overhangs=True
):
    eaves = np.array(tops, dtype=float)
    tops = np.asarray(tops)
    bottoms = np.asarray(bottoms)
    eligible = np.asarray(eligible, dtype=bool)
    if not np.any(eligible):
        return eaves, []
    tree = shapely.STRtree(footprints)
    minimum_rise = np.broadcast_to(minimum_rise, tops.shape)
    roofs = []

    def place(footprint, group, gable):
        i = group[0]
        top = tops[group].min()
        threshold = minimum_rise[group].max()

        def fits(eave):
            if top - eave < threshold:
                return False
            adjacent = tree.query(footprint, "intersects")
            adjacent = adjacent[(tops[adjacent] > eave) & (bottoms[adjacent] < top)]
            for j in adjacent:
                if j in group:
                    continue
                other = footprints[j]
                props = tags[j]
                shape = props.get("roof:shape", props.get("roof_shape"))
                flat_appendage = (
                    bottoms[j] <= eave
                    and tops[j] >= top
                    and shape in (None, "flat")
                    and other.area < MIN_GABLE_AREA
                )
                if not flat_appendage and footprint.intersection(other).area > 1e-6:
                    return False
            return True

        roof = pitched_roof(
            footprint,
            bottoms[group].max(),
            top,
            tags[i],
            gable=gable,
            infer_hip=infer_hip,
            sites=tree,
            tops=tops,
            group=group,
            fits=fits,
            overhangs=overhangs,
        )
        if roof is None:
            return
        eaves[group] = roof.eave
        roofs.append((i, roof))

    if infer_hip:
        pairs = tree.query(footprints, "intersects").T
        contacts = pairs[pairs[:, 0] < pairs[:, 1]]
        for group in shared_roof_components(footprints, tops, tags, eligible, contacts):
            footprint = shapely.union_all([footprints[i] for i in group])
            if isinstance(footprint, shapely.Polygon):
                plan = gable_plan(footprint, bottoms[group].max(), tops[group].min(), tags[group[0]])
                place(footprint, group, plan)
    rows = np.flatnonzero(eligible & (eaves == tops))
    plans = _gable_plans(np.asarray(footprints), bottoms, tops, tags, rows, None if infer_hip else minimum_rise)
    for i in rows:
        if infer_hip or i in plans or tags[i].get("roof:shape", tags[i].get("roof_shape")) == "hipped":
            place(footprints[i], [i], plans.get(i))
    return eaves, roofs
