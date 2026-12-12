import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.polygons import polygonal_area

from .rail_ballast import SPACING_M
from .rail_diamond_geometry import ballast_area
from .rail_junction_beds import RailJunctionContact, fit_rail_junction_bed
from .rail_parameters import BALLAST_WIDTH, MAXIMUM_GRADE_CHANGE, MAXIMUM_RAIL_GRADE
from .rail_turnouts import STEM_TOLERANCE_M, TrackLayout
from .shared_rail import overlaps_tunnel_lead


def _approach(axis, pivot, indices, ends, replaced, recipe):
    band = axis.buffer(STEM_TOLERANCE_M)
    before, after = [], []
    for i in indices:
        owner, tail, formation = ends[i]
        if owner in replaced or formation.gauge_m != recipe.gauge_m:
            continue
        entry, next_point = np.asarray(tail.coords[:2])
        reach = min(
            recipe.sleeper_spacing_m * 2, np.linalg.norm(next_point - entry) / 2
        )
        cut = tail.interpolate(reach)
        if not band.covers(shapely.LineString((cut, shapely.Point(next_point)))):
            continue
        station = axis.project(shapely.Point(entry))
        at = axis.project(cut)
        if any(end.dwithin(cut, BALLAST_WIDTH) for end in formation.open_ends):
            continue
        match = (at, owner, substring(tail, reach, tail.length))
        if at < station <= pivot + STEM_TOLERANCE_M:
            before.append(match)
        elif station < at and station >= pivot - STEM_TOLERANCE_M:
            after.append(match)
    if len(before) == len(after) == 1 and before[0][1] != after[0][1]:
        return before[0], after[0]
    return None


def _transition_windows(axis, approaches, formations):
    (start, _, leading), (stop, _, trailing) = approaches
    yield substring(axis, start, stop), leading, trailing
    band = axis.buffer(STEM_TOLERANCE_M)
    reach = SPACING_M / 2
    while reach <= MAXIMUM_RAIL_GRADE / MAXIMUM_GRADE_CHANGE:
        extended = []
        for _, owner, tail in approaches:
            if tail.length <= reach + SPACING_M or not band.covers(
                substring(tail, 0, reach)
            ):
                return
            cut = tail.interpolate(reach)
            if any(
                end.dwithin(cut, BALLAST_WIDTH)
                for end in formations[owner][0].open_ends
            ):
                return
            extended.append(
                (axis.project(cut), owner, substring(tail, reach, tail.length))
            )
        (start, _, leading), (stop, _, trailing) = extended
        coordinates = np.array(substring(axis, start, stop).coords)
        coordinates[0] = leading.coords[0]
        coordinates[-1] = trailing.coords[0]
        yield shapely.LineString(coordinates), leading, trailing
        reach *= 2


def connect_turnout_routes(
    formations,
    turnouts,
    courses,
    extent,
    height,
    blocked,
    tunnels,
    overpasses,
    tunnel_leads,
    design_for,
):
    ends = []
    for i, (formation, _) in enumerate(formations):
        if formation.running_axes or formation.deck_hardware:
            continue
        axis = shapely.LineString(formation.centreline)
        ends.extend((i, tail, formation) for tail in (axis, axis.reverse()))
    index = shapely.STRtree([shapely.Point(tail.coords[0]) for _, tail, _ in ends])
    formation_areas = shapely.STRtree([bed.footprint for bed, _ in formations])
    replaced = {}
    for turn in turnouts:
        arms = [courses[i] for i in turn.members]
        junction = set.intersection(*({nodes[0], nodes[-1]} for nodes, _ in arms))
        if len(junction) != 1:
            continue
        nodes, line = arms[0]
        centre = shapely.Point(line.coords[0 if nodes[0] in junction else -1])
        nearby = index.query(centre, "dwithin", 2 * BALLAST_WIDTH)
        if len(nearby) < 2:
            continue
        for axis in (turn.main, turn.branch):
            design = design_for(axis)
            if design is None:
                continue
            recipe = design.track
            approaches = _approach(
                axis, axis.project(centre), nearby, ends, replaced, recipe
            )
            if approaches is None:
                continue
            a, b = (owner for _, owner, _ in approaches)
            for link, leading, trailing in _transition_windows(
                axis, approaches, formations
            ):
                outline = ballast_area((link,))
                if overlaps_tunnel_lead(outline, tunnel_leads):
                    continue
                contacts = (
                    RailJunctionContact(a, link, leading),
                    RailJunctionContact(b, link.reverse(), trailing),
                )
                seated = fit_rail_junction_bed(
                    TrackLayout((link,), ()),
                    formations,
                    a,
                    (),
                    contacts,
                    extent,
                    blocked,
                    height,
                    tunnels,
                    overpasses,
                    recipe,
                    formation_areas=formation_areas,
                )
                if seated is not None:
                    replaced.update(seated)
                    blocked = polygonal_area(blocked.union(outline, grid_size=1e-6))
                    break
            else:
                continue
            break
    for i, pieces in sorted(replaced.items(), reverse=True):
        formations[i : i + 1] = pieces
