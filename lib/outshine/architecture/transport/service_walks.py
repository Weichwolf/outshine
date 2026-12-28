"""Keep public footways continuous across closed service pavement."""

from itertools import combinations, groupby, product

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    at_grade_width,
    replace_terrain_patch,
    route_area,
)
from outshine.terrain.wall_ground import WallGround

from .crossing_approaches import (
    _APPROACH_SPACING_M,
    _WALK_OPTIONS,
    _approach_mesh,
    _local_surfaces,
)
from .ground_crosswalks import _walk_can_cross
from .heights import _face_gradients
from .passage_guards import DROP_M
from .passage_pavement import PROFILE_REACH_M
from .paved_walk_routes import find_paved_walk
from .pavement_junction_fit import JUNCTION_BUDGET
from .pavement_links import (
    LINK_SPACING_M,
    _excess_rise,
    fit_pavement_link,
    minimum_tie_length,
)
from .retained_bends import fit_retained_bend
from .retaining_contacts import pavement_retaining_contacts
from .return_walks import return_walks
from .road_grade_contacts import pavement_edge_profile, surface_index
from .route_class import closed_service_road, route_class
from .walk_approach_grades import PASSAGE_WIDTH_M

# Limit the transition outside the pedestrian strip to a 1:3 slope.
_MAXIMUM_VERGE_GRADE = 1 / 3


def service_walk_courses(routes, extent):
    roads = [
        (part, width)
        for line, tags in routes
        if closed_service_road(tags) and (width := at_grade_width(tags))
        for part in shapely.get_parts(line)
        if part.intersects(extent)
    ]
    if not roads:
        return
    index = shapely.STRtree([axis for axis, _ in roads])
    for line, tags in routes:
        if route_class(tags) != "path" or not _walk_can_cross(tags):
            continue
        width = at_grade_width(tags)
        if not width or width <= PASSAGE_WIDTH_M:
            continue
        parts = shapely.get_parts(line.intersection(extent))
        for leg in shapely.get_segments(parts[shapely.get_type_id(parts) == 1]):
            spans = []
            for i in index.query(leg, "crosses"):
                axis, breadth = roads[i]
                for span in shapely.get_parts(
                    leg.intersection(axis.buffer(breadth / 2))
                ):
                    if span.geom_type == "LineString" and span.crosses(axis):
                        ends = shapely.get_point(span, [0, -1])
                        start, stop = sorted(shapely.line_locate_point(leg, ends))
                        if start > width and stop + width < leg.length:
                            spans.append((start - width, stop + width))
            if not spans:
                continue
            # First carry the walk through the gaps. If a gap is blocked,
            # independent contacts can still be recovered.
            if len(spans) > 1:
                yield (
                    substring(leg, min(a for a, _ in spans), max(b for _, b in spans)),
                    width,
                )
            for a, b in sorted(spans):
                yield substring(leg, a, b), width


def _pavement_mesh(surfaces, window):
    local = _local_surfaces(surfaces, window, PAVED_WALK_MATERIALS)
    xyz = np.concatenate([v[f] for v, f, _ in local.values()]).reshape(-1, 3)
    return Mesh(xyz, np.arange(len(xyz)).reshape(-1, 3))


def _direct_walk(course, surfaces):
    window = course.buffer(PASSAGE_WIDTH_M)
    mesh = _pavement_mesh(surfaces, window)
    return (
        find_paved_walk(
            mesh,
            window,
            course.coords[0],
            course.coords[-1],
            **(_WALK_OPTIONS | {"maximum_traces": 1}),
        )
        is not None
    )


def service_walk_fits(
    course, width, surfaces, reserved, *, routes=(), drainage_paths=None
):
    budget = JUNCTION_BUDGET.max_vertices * _APPROACH_SPACING_M**2
    if course.length * width > budget:
        return
    strip = course.buffer(PASSAGE_WIDTH_M / 2)
    if strip.intersects(reserved) or _direct_walk(course, surfaces):
        return
    # Preserve the ground if the pavement alone can absorb the change.
    # Otherwise fold the verge into the fit without adding any pavement.
    for breadth, soil in ((1.5 * width, ()), (2 * width, SOIL_MATERIALS)):
        if course.length * breadth > budget:
            return
        fit = _approach_mesh(
            course,
            breadth,
            surfaces,
            reserved,
            soil,
            terminal_inset=0,
            surface_grade=_MAXIMUM_VERGE_GRADE,
        )
        if fit is None:
            continue
        staged, area = fit
        if area.covers(strip) and _direct_walk(course, surfaces | staged):
            yield staged, area, None
    # Try shorter edits first. Each end can stop independently. Reserve
    # half of any extra reach for continuing the full-width walk.
    bends = _BendSearch(course, width, surfaces, reserved, routes, drainage_paths)
    for factors in sorted(product((1, 2, 3, 4), repeat=2), key=sum):
        retained = _retained_service_walk(course, width, surfaces, reserved, factors)
        if retained is not None:
            yield from _continue_steep_walk(
                course, width, surfaces, reserved, factors, bends
            )
            yield retained
    # Preserve the original short, minimum-excess option as a last resort.
    retained = _retained_service_walk(course, width, surfaces, reserved, None)
    if retained is not None:
        yield retained


def _walk_obstruction(local, area):
    return any(
        shapely.intersects(local[name][2], area).any()
        for name in local
        if name not in (*PAVED_WALK_MATERIALS, *SOIL_MATERIALS)
    )


def _blocked_pavement(area, width, surfaces, reserved, *, course=None):
    limit = np.hypot(
        _WALK_OPTIONS["maximum_grade"] + 1e-7, _WALK_OPTIONS["maximum_crossfall"] + 1e-7
    )
    if area.intersects(reserved):
        return False
    local = _local_surfaces(surfaces, area.buffer(width), tuple(surfaces))
    if _walk_obstruction(local, area):
        return False
    cover = []
    for name in PAVED_WALK_MATERIALS:
        v, f, panels = local[name]
        hits = shapely.area(shapely.intersection(panels, area)) > CONTACT_TOLERANCE_M**2
        if not hits.any():
            continue
        if course is None:
            slopes = _face_gradients(v[:, :2], f[hits], v[:, 2])
            if np.any(np.linalg.norm(slopes, axis=1) <= limit):
                return False
        elif cover:
            # A second finish can mark a separate crossing or side access.
            return False
        cover.extend(panels[hits])
    if not shapely.union_all(cover).buffer(CONTACT_TOLERANCE_M).covers(area):
        return False
    # A locally passable triangle does not provide a continuous exit along
    # a mapped walk. Require the same swept passage as the finished fit.
    return course is None or not _direct_walk(course, surfaces)


def _blocked_reach(start, outward, width, surfaces, reserved, *, to_bend=None):
    """Count tie lengths before a usable continuation or protected boundary."""
    step = 1.5 * width
    # Keep one width clear at a bend and stop at the first possible exit.
    count = int(JUNCTION_BUDGET.max_vertices * _APPROACH_SPACING_M**2 / (width * step))
    if to_bend is not None:
        count = min(count, max(0, int((to_bend - width) / step)))
    for i in range(count):
        ends = start + np.array([[i * step], [(i + 1) * step + width]]) * outward
        axis = shapely.LineString(ends)
        area = axis.buffer(width / 2, cap_style="flat")
        if not _blocked_pavement(
            area, width, surfaces, reserved, course=axis if to_bend is not None else None
        ):
            return i
    return count


def _shorter_ties(seams, outward, width, surfaces, factors, extra):
    """Keep the footprint fixed and recover walking length at extended ends."""
    original = (np.asarray(factors) + 1) * (0.75 * width)
    lengths = original.copy()
    for i in np.flatnonzero(extra):
        point = seams[i] + outward[i] * (extra[i] * 1.5 * width)
        across = outward[i, ::-1] * [-1, 1]
        seam = shapely.LineString(point + np.array([[-0.5], [0.5]]) * width * across)
        mesh = _pavement_mesh(surfaces, seam.buffer(width))
        profile = pavement_edge_profile(mesh, surface_index(mesh), seam)
        if profile is None:
            return
        length = max(minimum_tie_length(profile), PASSAGE_WIDTH_M / 2)
        lengths[i] = LINK_SPACING_M * np.ceil(length / LINK_SPACING_M)
    # The continuous bound ignores triangles and rounded passage ends.
    # Allow up to two additional rows before restoring the original ties.
    choices = [
        {min(limit, length + rows * LINK_SPACING_M) for rows in range(3)}
        for limit, length in zip(original, lengths, strict=True)
    ]
    yield from sorted(
        set(product(*choices)) - {tuple(original)}, key=lambda pair: (sum(pair), pair)
    )


def _mapped_turns(routes, course, width):
    for line, tags in routes:
        if (
            route_class(tags) != "path"
            or not _walk_can_cross(tags)
            or at_grade_width(tags) != width
            or not line.dwithin(course, CONTACT_TOLERANCE_M)
        ):
            continue
        for part in shapely.get_parts(line):
            if part.geom_type != "LineString":
                continue
            xy = shapely.get_coordinates(part)
            for i, leg in enumerate(shapely.get_segments(part)):
                if not leg.buffer(CONTACT_TOLERANCE_M).covers(course):
                    continue
                before = (xy[i], xy[i - 1]) if i else None
                after = (xy[i + 1], xy[i + 2]) if i + 2 < len(xy) else None
                # Pair only the two neighbours of this same mapped segment.
                if before:
                    yield before, after
                if after:
                    yield after, before


def _opposite_turn(other, seam, width, surfaces, reserved):
    corner, tip = other
    if not width <= np.linalg.norm(seam - corner) <= 2.5 * width:
        return None
    length = np.linalg.norm(tip - corner)
    step = 1.5 * width
    if length <= step + width:
        return None
    direction = (tip - corner) / length
    count = _blocked_reach(corner, direction, width, surfaces, reserved)
    reach = min(count * step, length - width)
    if reach <= step:
        return None
    return corner, corner + reach * direction, corner + (reach - step) * direction


def _next_seams(turn, end, tip, width, surfaces, reserved):
    """Try to recover a tilted end within one more tie on the same leg."""
    along = (end - turn) / np.linalg.norm(end - turn)
    across = along[::-1] * [-1, 1]
    reach = min(1.5 * width, np.linalg.norm(tip - end) - width)
    if reach < LINK_SPACING_M:
        return
    window = shapely.LineString([end, end + reach * along]).buffer(width)
    mesh = _pavement_mesh(surfaces, window)
    index = surface_index(mesh)
    for run in np.arange(int(reach / LINK_SPACING_M) + 1) * LINK_SPACING_M:
        point = end + run * along
        seam = shapely.LineString(point + np.array([[-0.5], [0.5]]) * width * across)
        profile = pavement_edge_profile(mesh, index, seam)
        if profile is None:
            return
        excluded = _excess_rise(profile, run) > 0
        if run == 0:
            if not excluded:
                return
            continue
        if excluded or run < PASSAGE_WIDTH_M / 2:
            continue
        strip = route_area(shapely.LineString([end, point]), width)
        local = _local_surfaces(surfaces, strip.buffer(width), tuple(surfaces))
        if strip.intersects(reserved) or _walk_obstruction(local, strip):
            return
        yield point


def _bend_options(tie, walk, seams, layouts):
    # A single passable face need not cover a complete row. Try to
    # include the old seam in the walk before keeping the shorter ports.
    passage = shapely.LineString([*walk.coords[:-1], tie.coords[-1]])
    for point in seams:
        extended = shapely.LineString([*tie.coords[:-1], point])
        if not extended.is_simple:
            break
        yield from _terminal_options(extended, passage, layouts)
    yield from _terminal_options(tie, walk, layouts)
    for mode in ("ports", None):
        yield tie, walk, mode, ()


def _terminal_options(tie, walk, layouts):
    for arms in layouts:
        node = arms[0][0].coords[0]
        joint = shapely.LineString([node, *tie.coords[1:]])
        through = shapely.LineString([node, *walk.coords[1:]])
        yield joint, through, "rows", arms
    yield tie, walk, "rows", ()


def _nearby_paths(routes, point, width):
    for line, tags in routes:
        if (
            route_class(tags) != "path"
            or not _walk_can_cross(tags)
            or at_grade_width(tags) != width
            or not line.dwithin(point, width / 2)
        ):
            continue
        for part in shapely.get_parts(line):
            if part.geom_type == "LineString":
                yield from shapely.get_segments(part)


def service_walk_returns(area, width, routes, surfaces, extent, reserved):
    """Offer new alignments for steep exits of an accepted retained walk."""
    for leg in _nearby_paths(routes, area, width):
        ends = shapely.get_point(leg, [0, -1])
        inside = shapely.contains(area, ends)
        if inside.sum() != 1 or not 3 * width < leg.length <= PROFILE_REACH_M:
            continue
        axis = leg if inside[0] else leg.reverse()
        mesh = _pavement_mesh(surfaces, axis.buffer(width))
        if not len(mesh.triangles):
            continue
        levels = WallGround.from_triangles(mesh.vertices[mesh.triangles]).heights(
            np.asarray(axis.coords)
        )
        strip = route_area(axis, width)

        def clear(footprint, strip=strip):
            local = _local_surfaces(surfaces, footprint, tuple(surfaces))
            if _walk_obstruction(local, footprint):
                return False
            # Only the selected arm may be replaced.
            extra = footprint.difference(strip.buffer(CONTACT_TOLERANCE_M))
            return not any(
                shapely.intersects(local[k][2], extra).any()
                for k in PAVED_WALK_MATERIALS
            )

        yield from return_walks(axis, levels, width, extent, reserved, clear=clear)


def _linked_forks(routes, axis, node, choices, width, surfaces, reserved):
    """Keep an entire short link and both exits of the next fork."""
    for i, end in enumerate(axis.coords):
        opposite = choices[1 - i]
        distance = np.linalg.norm(end - node)
        if not opposite or not CONTACT_TOLERANCE_M < distance <= 3 * width:
            continue
        link = shapely.LineString([node, end])
        strip = route_area(link, width)
        local = _local_surfaces(surfaces, strip.buffer(width), tuple(surfaces))
        if strip.intersects(reserved) or _walk_obstruction(local, strip):
            continue
        exits = []
        for leg in _nearby_paths(routes, shapely.Point(end), width):
            if leg.equals(axis):
                continue
            if leg.coords[0] == end:
                exits.append(leg.coords[-1])
            elif leg.coords[-1] == end:
                exits.append(leg.coords[0])
        if len(set(exits)) != 2 or len(exits) != 2:
            continue
        # A short internal link needs no seam. Preserve an existing usable
        # walk if the two forks can already be reached from one another.
        if not choices[i] and _direct_walk(link, surfaces):
            continue
        # Refine the seam search on the two new exits. A long step can
        # cross both the last clear row and the first steep pavement face.
        branches = tuple(
            _clear_arm(
                np.array(end),
                target,
                width,
                surfaces,
                reserved,
                spacing=LINK_SPACING_M / 4,
            )
            for target in exits
        )
        if all(branches):
            for arm in opposite:
                yield ((link, link), arm, *branches)


def _arm_choices(node, end, width, surfaces, reserved):
    arm = _clear_arm(node, end, width, surfaces, reserved)
    if arm is None:
        return ()
    longer = _clear_arm(node, end, width, surfaces, reserved, extend=arm)
    return (longer, arm) if longer != arm else (arm,)


def _terminal_layouts(routes, corner, tip, width, surfaces, reserved):
    """Try a connected fork before stopping short of its side access."""
    stem = shapely.LineString([corner, tip])
    point = shapely.Point(tip)
    for axis in _nearby_paths(routes, point, width):
        if not axis.intersects(stem) or not route_area(axis, width).covers(point):
            continue
        crossing = axis.intersection(stem)
        if crossing.geom_type != "Point":
            continue
        node = np.array(crossing.coords[0])
        if np.linalg.norm(node - tip) >= width:
            continue
        choices = tuple(
            _arm_choices(node, end, width, surfaces, reserved) for end in axis.coords
        )
        forks = _linked_forks(routes, axis, node, choices, width, surfaces, reserved)
        variants = sorted(
            product(*choices), key=lambda pair: -sum(walk.length for _, walk in pair)
        )
        layouts = (*forks, *variants)
        if layouts:
            return layouts
    return ()


def _seam_within_grade(profile):
    # The pinned piecewise-linear profile fixes the directional
    # derivative of every incident face along that interval.
    diff = np.diff(profile.coords, axis=0)
    return np.all(
        abs(diff[:, 2]) <= _MAXIMUM_VERGE_GRADE * np.linalg.norm(diff[:, :2], axis=1)
    )


def _clear_arm(
    node, end, width, surfaces, reserved, *, spacing=LINK_SPACING_M, extend=None
):
    distance = np.linalg.norm(end - node)
    if distance <= 1.5 * width:
        return None
    direction = (end - node) / distance
    reach = min(3 * width, distance - width / 2)
    runs = np.arange(reach, width, -spacing)
    if extend is None:
        # A regular step can miss the start of a fitted crossing by almost
        # one row. Try its fixed edge before retreating down the approach.
        strip = route_area(shapely.LineString([node, node + reach * direction]), width)
        overlap = strip.intersection(reserved)
        if not overlap.is_empty:
            stations = (shapely.get_coordinates(overlap) - node) @ direction
            stop = stations.min() - CONTACT_TOLERANCE_M
            if stop > width:
                runs = np.r_[stop, runs[runs < stop]]
    else:
        original, walk = extend
        if original.length < 3 * width - CONTACT_TOLERANCE_M:
            return extend
        # Keep the existing transition length and use the whole gain
        # for walking. Look at most one more tie ahead of the old seam.
        available = min(1.5 * width, distance - width / 2 - reach)
        spacing = LINK_SPACING_M / 4
        runs = reach + spacing * np.arange(int(available / spacing), 0, -1)
    across = direction[::-1] * [-1, 1]
    sides = np.array([[width / 2 + CONTACT_TOLERANCE_M], [width]]) * across
    # Never trade an existing usable arm for a new turn. Search back
    # from two tie lengths until both verges clear the next opening.
    for run in runs:
        edge = node + run * direction
        if extend is not None:
            gain = shapely.LineString([original.coords[-1], edge])
            if not _blocked_pavement(
                route_area(gain, width), width, surfaces, reserved
            ):
                continue
        leg = shapely.LineString([node, edge])
        strip = route_area(leg, width)
        if strip.intersects(reserved):
            continue
        local = _local_surfaces(surfaces, strip.buffer(width), tuple(surfaces))
        if _walk_obstruction(local, strip):
            continue
        rim = shapely.multilinestrings([edge + sides, edge - sides])
        if any(
            shapely.intersects(local[name][2], rim).any()
            for name in PAVED_WALK_MATERIALS
        ):
            continue
        seam = shapely.LineString(edge + np.array([[-0.5], [0.5]]) * width * across)
        mesh = _pavement_mesh(surfaces, seam.buffer(width))
        profile = pavement_edge_profile(mesh, surface_index(mesh), seam)
        if profile is None or not _seam_within_grade(profile):
            continue
        if _direct_walk(leg, surfaces):
            return extend
        # Keep at least a half-width for the turn and a full tie where possible.
        port = (
            np.clip(run - 1.5 * width, width / 2, width)
            if extend is None
            else walk.length + (run - reach)
        )
        return leg, shapely.LineString([node, node + port * direction])
    return extend


def _connected_arms(arms, surfaces):
    """Try the most complete connections first, including the original fallback."""
    exits = []
    for leg, walk in arms:
        if leg == walk:
            continue
        start, end = np.asarray(leg.coords)
        beyond = end + (end - start) * (PASSAGE_WIDTH_M / 2 / leg.length)
        if _direct_walk(shapely.LineString([end, beyond]), surfaces):
            exits.append(leg)
    for count in range(len(exits), -1, -1):
        yield from combinations(exits, count)


def _connection_choices(layouts, surfaces):
    # Exhaust all seam variants at the same connectivity before giving
    # up an exit. For ties retain the longest walking ports first.
    choices = (
        (arms, connected)
        for arms in layouts
        for connected in _connected_arms(arms, surfaces)
    )
    return sorted(choices, key=lambda pair: -len(pair[1]))


def _full_width_fits(options, straight, width, surfaces, reserved, drainage_paths):
    def junction(option):
        patch, passage, mode, arms = option
        return patch, passage, mode, len(arms)

    for (patch, passage, mode, _), group in groupby(options, junction):
        layouts = (arms for _, _, _, arms in group)
        args = patch, passage, width, surfaces, reserved, True
        settings = {
            "straight": straight,
            "full_width": True,
            "outer": mode,
        }
        for arms, connected in _connection_choices(layouts, surfaces):
            settings["arms"] = arms
            settings["connected"] = connected
            fit = _retained_patch(*args, **settings)
            if fit is None:
                continue
            yield fit
            # The site rejected this candidate. Retry the same ports
            # with the original spill paths held before losing the junction.
            if arms and drainage_paths is not None:
                staged, area, _ = fit
                paths = drainage_paths(surfaces, surfaces | staged, area)
                if paths:
                    repaired = _retained_patch(*args, **settings, drainage=paths)
                    if repaired is not None:
                        yield repaired


class _BendSearch:
    """Search one service crossing against unchanged pavement and reservations."""

    def __init__(self, course, width, surfaces, reserved, routes, drainage_paths):
        self.turns = tuple(_mapped_turns(routes, course, width))
        self.width = width
        self.surfaces = surfaces
        self.reserved = reserved
        self.routes = routes
        self.drainage_paths = drainage_paths
        self.tried = set()

    def _full_width(self, tie, walk, tip, opposite_tip):
        # Both bends replace the variable straight ties. Changing their
        # lengths can only affect the narrower options below.
        pair = tie, walk, tuple(tip), tuple(opposite_tip)
        if pair in self.tried:
            return
        self.tried.add(pair)
        _, corner, turn, end = np.asarray(tie.coords)
        site = self.width, self.surfaces, self.reserved
        layouts = _terminal_layouts(self.routes, corner, tip, *site)
        seams = _next_seams(turn, end, opposite_tip, *site)
        options = _bend_options(tie, walk, seams, layouts)
        yield from _full_width_fits(
            options, shapely.LineString([corner, turn]), *site, self.drainage_paths
        )

    def fits(self, straight, ports):
        width, surfaces, reserved = self.width, self.surfaces, self.reserved
        for (corner, tip), other in self.turns:
            distance = np.linalg.norm(straight - corner, axis=1)
            near = np.argmin(distance)
            # A blocked extension stops one width plus less than one step
            # before the bend. Keep another width clear at the next junction.
            if not width <= distance[near] <= 2.5 * width:
                continue
            outer = shapely.LineString([tip, corner])
            if outer.length <= 2.5 * width:
                continue
            start = outer.interpolate(width)
            tie = shapely.LineString([start.coords[0], corner, straight[1 - near]])
            through = shapely.LineString(
                [outer.interpolate(2.5 * width).coords[0], corner, ports[1 - near]]
            )
            if not tie.is_simple or _direct_walk(
                shapely.get_segments(through)[0], surfaces
            ):
                continue
            axis = shapely.LineString(ports)
            if other is not None:
                extension = _opposite_turn(
                    other, straight[1 - near], width, surfaces, reserved
                )
                if extension is not None:
                    turn, end, port = extension
                    longer = shapely.LineString([*tie.coords[:-1], turn, end])
                    if longer.is_simple:
                        walk = shapely.LineString([*through.coords[:-1], turn, port])
                        yield from self._full_width(longer, walk, tip, other[1])
                        fit = _retained_patch(
                            longer, walk, width, surfaces, reserved, True, straight=axis
                        )
                        if fit is not None:
                            yield fit
            fit = _retained_patch(
                tie, through, width, surfaces, reserved, True, straight=axis
            )
            if fit is not None:
                yield fit


def _continue_steep_walk(course, width, surfaces, reserved, factors, bends):
    ends = shapely.get_coordinates(course)
    outward = np.array([[-1], [1]]) * (ends[1] - ends[0]) / course.length
    seams = ends + outward * np.asarray(factors)[:, None] * (1.5 * width)

    def continuation(point, direction):
        distances = ((corner - point) @ direction for (corner, _), _ in bends.turns)
        limit = min((run for run in distances if run >= 0), default=None)
        return _blocked_reach(
            point, direction, width, surfaces, reserved, to_bend=limit
        )

    a, b = map(continuation, seams, outward)
    for extra in sorted(
        {(a, b), (a, 0), (0, b)} - {(0, 0)}, key=lambda x: (sum(x), x), reverse=True
    ):
        args = course, width, surfaces, reserved, factors, extra
        straight = seams + outward * np.asarray(extra)[:, None] * (1.5 * width)
        choices = _shorter_ties(seams, outward, width, surfaces, factors, extra)
        for ties in (*choices, None):
            fit = _retained_service_walk(*args, ties=ties)
            if fit is None:
                continue
            if bends.turns:
                lengths = ties or (np.asarray(factors) + 1) * (0.75 * width)
                ports = straight - outward * np.asarray(lengths)[:, None]
                yield from bends.fits(straight, ports)
            yield fit


def _retained_service_walk(
    course, width, surfaces, reserved, factors, extra=(0, 0), *, ties=None
):
    """Seat a through walk on low side walls between two unchanged seams."""
    ends = shapely.get_coordinates(course)
    direction = (ends[1] - ends[0]) / course.length
    offset = np.array([[-1.5], [1.5]]) * width * direction
    reach = offset * np.asarray(factors or (1, 1))[:, None]
    extension = offset * np.asarray(extra)[:, None]
    tie = shapely.LineString(ends + reach + extension)
    ports = ends + (reach - offset) / 2 + extension
    if ties is not None:
        ports = (
            shapely.get_coordinates(tie) + np.array([[ties[0]], [-ties[1]]]) * direction
        )
    through = shapely.LineString(ports)
    return _retained_patch(tie, through, width, surfaces, reserved, factors is not None)


def _rounded_fork(area, collar, paving, arms, width, local):
    """Include paved inside corners, never an unplanned exit or island."""
    tol = CONTACT_TOLERANCE_M
    limit = area.buffer(tol)
    if limit.covers(paving):
        return area
    if not arms:
        return None
    extra = paving.difference(limit)
    if extra.distance(collar.boundary) <= tol or _walk_obstruction(
        local, extra.buffer(-tol)
    ):
        return None
    branch = shapely.multilinestrings([leg for leg, _ in arms])
    if not route_area(branch, width).convex_hull.covers(extra):
        return None
    outline = area.union(paving).simplify(tol / 3)
    if outline.geom_type != "Polygon":
        return None
    ring = outline.exterior
    # Overlaid edges can enclose roundoff slivers. The exterior alone
    # must still be supported by the original pavement, including holes.
    if not paving.buffer(tol).covers(shapely.Polygon(ring)):
        return None
    # Sample the actual curves before allocating the interior rows. A
    # chord across a re-entrant edge would cut through the paved corner.
    outside = ~shapely.dwithin(shapely.points(ring.coords), area, tol)
    curved = outside[1:] | outside[:-1]
    edges = shapely.get_segments(ring)
    edges[curved] = shapely.segmentize(edges[curved], LINK_SPACING_M / 2)
    return shapely.remove_repeated_points(
        shapely.Polygon(shapely.get_coordinates(edges))
    )


def _retained_patch(
    tie,
    through,
    width,
    surfaces,
    reserved,
    strict,
    *,
    straight=None,
    full_width=False,
    outer=None,
    arms=(),
    connected=(),
    drainage=(),
):
    def footprint(breadth):
        if not arms:
            return route_area(tie, breadth)
        branch = shapely.LineString([arm.coords[-1] for arm, _ in arms[:2]])
        area = route_area(tie, breadth).union(route_area(branch, breadth))
        for arm, _ in arms[2:]:
            area = area.union(route_area(arm, breadth))
        return area

    area = footprint(width)
    if area.intersects(reserved):
        return None
    # A wall across a branching footway would cut off its side access.
    collar = footprint(2 * width)
    local = _local_surfaces(surfaces, collar.buffer(width), tuple(surfaces))
    tol = CONTACT_TOLERANCE_M
    material = None
    for name in PAVED_WALK_MATERIALS:
        cover = shapely.union_all(local[name][2], grid_size=1e-6)
        if not cover.intersects(collar):
            continue
        if material is not None or not cover.buffer(tol).covers(area):
            return None
        area = _rounded_fork(
            area, collar, cover.intersection(collar), arms, width, local
        )
        if area is None or area.intersects(reserved):
            return None
        material = name
    if material is None:
        return None
    xyz = np.concatenate([v[f] for v, f, _ in local.values()]).reshape(-1, 3)
    ground = Mesh(xyz, np.arange(len(xyz)).reshape(-1, 3))
    if straight is None:
        fitted = fit_pavement_link(
            tie,
            area,
            width,
            surfaces,
            maximum_change_m=0.5,
            through=through,
            strict_ties=strict,
            surface_grade=_MAXIMUM_VERGE_GRADE,
        )
    else:
        pavement = Mesh(*local[material][:2])
        fitted = fit_retained_bend(
            tie,
            area,
            width,
            through,
            straight,
            pavement,
            ground,
            _MAXIMUM_VERGE_GRADE,
            full_width=full_width,
            outer=outer,
            arms=arms,
            connected=connected,
            drainage=drainage,
        )
    if fitted is None:
        return None
    walls = pavement_retaining_contacts(fitted, ground, area.boundary.buffer(tol))
    if walls is None:
        return
    # Only a cut can put the guard entirely outside the walking strip.
    # Installation must seat it before committing either surface.
    drop = walls[0][:, :, 2] - walls[1]
    if np.any(drop >= DROP_M) or (not full_width and np.any(-drop >= DROP_M)):
        return None
    # Remove the old side edges up to the same tolerance used to rule out
    # branches. Nearly coincident tilted edges can leave long slivers.
    cut = footprint(width + 2 * tol)
    if arms:
        cut = cut.union(area)
    staged = {
        material: replace_terrain_patch(
            *surfaces[material], fitted.vertices, fitted.triangles, footprint=cut
        )
    }
    if not all(
        _direct_walk(leg, surfaces | staged)
        for leg in [*shapely.get_segments(through), *(walk for _, walk in arms)]
    ):
        return None
    return staged, area, walls
