"""Generate a single bed and switch assembly for overlapping ground tracks."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.polygons import polygons
from outshine.geometry.sampling import SurfaceSampler

from .rail_ballast import (
    MAXIMUM_RAIL_BED_COURSES,
    RailBallastAnchor,
    fit_connected_rail_ballast,
    fit_shared_ballast,
)
from .rail_deck_alignment import align_deck_terminals, terminal_modes_for
from .rail_deck_crossing import fit_deck_crossing
from .rail_diamond_geometry import ballast_area, seat_diamonds_at_turnouts
from .rail_formation import RailFormation
from .rail_hardware import RailRecipe, rail_foot_reach
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH, RAIL_CONTACT_TOLERANCE_M
from .rail_switch_hardware import (
    DEFAULT_RECIPE,
    SwitchHardware,
    plan_switch_hardware,
    switch_meshes,
)
from .rail_turnouts import (
    ALIGNMENT_ALLOWANCE_M,
    STEM_TOLERANCE_M,
    TrackLayout,
    common_switch_stem,
    crossover_pairs,
    minimum_switch_stem,
    track_layout,
)
from .tram_rails import FLANGEWAY_WIDTH_M, RAIL_HEAD_WIDTH_M

SLEEPER_HALF_WIDTH_M = (
    DEFAULT_RECIPE.sleeper_length_m / 2 + 2 * RAIL_CONTACT_TOLERANCE_M
)


@dataclass(frozen=True, slots=True)
class _TrackBed:
    layout: TrackLayout
    formation: RailFormation
    hardware: SwitchHardware
    recovered_group: bool = False
    recipe: RailRecipe = DEFAULT_RECIPE

    def product(self):
        return self.formation, switch_meshes(
            self.hardware,
            self.layout,
            self.formation.footprint,
            self.formation.surface.mesh,
            self.recipe,
        )


def _clip_axes(axes, domain):
    parts = shapely.get_parts(shapely.intersection(axes, domain))
    return parts[
        (shapely.get_type_id(parts) == 1) & (shapely.length(parts) >= BALLAST_WIDTH)
    ]


def _separate_turnout_joints(layout, recipe):
    """Keep the frog on the diverging switch, before the next common stem."""
    turns = list(layout.turnouts)
    stems = {turn.main.coords[0]: i for i, turn in enumerate(turns)}
    ends = Counter(axis.coords[k] for axis in layout.axes for k in (0, -1))
    clearance = recipe.gauge_m + RAIL_HEAD_WIDTH_M + FLANGEWAY_WIDTH_M
    for i in range(len(turns)):
        for name, other in (("main", "branch"), ("branch", "main")):
            axis = getattr(turns[i], name)
            tip = axis.coords[-1]
            j = stems.get(tip)
            if j is None or i == j or ends[tip] != 3:
                continue
            adjacent = getattr(turns[i], other)
            if not adjacent.dwithin(shapely.Point(tip), clearance):
                continue
            main, branch = turns[j].main, turns[j].branch
            if branch.coords[0] != tip:
                continue
            # Move only along the identical straight lead of both following arms.
            lead, longer = sorted(
                (shapely.LineString(line.coords[:2]) for line in (main, branch)),
                key=lambda line: line.length,
            )
            if not longer.dwithin(shapely.Point(lead.coords[-1]), STEM_TOLERANCE_M):
                continue
            overlap = lead.intersection(adjacent.buffer(clearance))
            distance = overlap.length + recipe.sleeper_width_m / 2
            if distance + minimum_switch_stem(recipe) >= lead.length:
                continue
            joint = lead.interpolate(distance).coords[0]
            if adjacent.dwithin(shapely.Point(joint), clearance):
                continue
            turns[i] = replace(
                turns[i], **{name: shapely.LineString([*axis.coords, joint])}
            )
            turns[j] = replace(
                turns[j],
                main=shapely.LineString([joint, *main.coords[1:]]),
                branch=shapely.LineString([joint, *branch.coords[1:]]),
            )
            del stems[tip]
    return replace(layout, turnouts=tuple(turns))


def fit_rail_bed(
    outline,
    layout,
    axes,
    height,
    tunnels,
    overpasses,
    *,
    approach_adjustment_m=0.0,
    anchors=(),
    end_heights=None,
    fixed_deck=None,
    recipe=DEFAULT_RECIPE,
):
    if (
        len(layout.turnouts) > 1
        and not anchors
        and end_heights is None
        and fixed_deck is None
        and tuple(axes) == layout.axes
    ):
        layout = _separate_turnout_joints(layout, recipe)
        axes = layout.axes
    hardware = plan_switch_hardware(layout, axes, outline, recipe)
    if hardware is None:
        return None
    try:
        mesh, _ = fit_shared_ballast(
            outline,
            axes,
            height,
            tunnels,
            overpasses=overpasses,
            approach_adjustment_m=approach_adjustment_m,
            anchors=anchors,
            allow_turnout_earthwork=bool(layout.turnouts),
            end_heights=end_heights,
            fixed_deck=fixed_deck,
        )
        surface = SurfaceSampler(mesh, xy_tolerance_m=3e-6, height_tolerance_m=4e-6)
    except ValueError:
        return None
    centre = np.asarray(max(axes, key=shapely.length).coords)
    running = layout.running_axes(hardware.positions)
    refittable = layout if tuple(axes) == layout.axes else None
    return _TrackBed(
        layout,
        RailFormation(
            outline,
            centre,
            surface,
            running,
            tuple(anchor.section for anchor in anchors),
            refittable,
            gauge_m=recipe.gauge_m,
        ),
        hardware,
        recipe=recipe,
    )


def retained_bed_ends(formation, connections, *, crop=None):
    tolerance = RAIL_CONTACT_TOLERANCE_M
    rim = formation.footprint.boundary.buffer(tolerance)
    joined = shapely.points([s.continuation.coords[0] for s in connections])
    anchors = {}
    for axis in formation.layout.axes:
        for inward in (axis, shapely.reverse(axis)):
            points = np.asarray(inward.coords)
            position = shapely.Point(points[0])
            if (
                not rim.covers(position)
                or shapely.dwithin(joined, position, tolerance).any()
                or (crop is not None and crop.dwithin(position, tolerance))
            ):
                continue
            direction = points[1] - points[0]
            direction /= np.linalg.norm(direction)
            normal = direction[::-1] * [1, -1]
            section = shapely.LineString(
                points[0] + np.array([-1, 1])[:, None] * normal * BALLAST_WIDTH / 2
            )
            if not rim.covers(section):
                if crop is not None:
                    # A truncated shoulder cannot supply a full external join.
                    continue
                raise ValueError("existing rail bed has an incomplete terminal section")
            point = tuple(points[0])
            if point in anchors and not anchors[point].section.equals_exact(
                section, tolerance
            ):
                raise ValueError(
                    "existing rail bed disagrees on the terminal direction"
                )
            anchors[point] = RailBallastAnchor(
                inward, section, formation.surface, reference_inward=True
            )
    return tuple(anchors.values())


def refit_rail_bed(formation, connections, height, tunnels, overpasses):
    layout = formation.layout
    outline = formation.footprint
    hardware = plan_switch_hardware(layout, layout.axes, outline)
    if hardware is None:
        return None
    below = tuple(
        t for t in tunnels if outline.intersects(t.footprint.difference(t.openings))
    )
    try:
        mesh, bores = fit_connected_rail_ballast(
            outline,
            layout.axes,
            height,
            below,
            connections,
            overpasses=overpasses,
            anchors=retained_bed_ends(formation, connections),
        )
        surface = SurfaceSampler(mesh, xy_tolerance_m=3e-6, height_tolerance_m=4e-6)
    except ValueError:
        return None
    bed = _TrackBed(layout, replace(formation, surface=surface), hardware)
    return bed.product(), bores


def seat_bridge_approaches(formation, connections, extent, height, tunnels, overpasses):
    crop = extent.buffer(-BALLAST_WIDTH / 2).boundary
    try:
        pins = retained_bed_ends(formation, connections, crop=crop)
    except ValueError:
        return None
    points = np.asarray([anchor.continuation.coords[0] for anchor in connections])
    heights = np.asarray(
        [
            a.retained.partition_heights(p[None, :])[0]
            for a, p in zip(connections, points, strict=True)
        ]
    )
    adjustment = np.max(np.abs(heights - height(points) - BALLAST_DEPTH))
    if not np.isfinite(adjustment):
        return None
    outline, layout = formation.footprint, formation.layout
    return fit_rail_bed(
        outline,
        layout,
        layout.axes,
        height,
        tuple(
            t for t in tunnels if outline.intersects(t.footprint.difference(t.openings))
        ),
        tuple(d for d in overpasses if outline.intersects(d.footprint)),
        anchors=(*connections, *pins),
        approach_adjustment_m=float(adjustment),
    )


def _contains_switch(axes):
    if len(axes) != 2:
        return False
    main, branch = axes
    stem = common_switch_stem(main, branch)
    return (
        stem >= minimum_switch_stem(DEFAULT_RECIPE)
        and min(main.length, branch.length) - stem >= BALLAST_WIDTH
    )


def _local_switch_outlines(turnouts, allowed, blocked, covered):
    for switch in turnouts:
        paths = (switch.main, switch.branch)
        if not any(path.intersects(covered) for path in paths):
            continue
        axes = _clip_axes(paths, allowed)
        if not len(axes):
            continue
        beds = shapely.buffer(
            axes, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"
        )
        outline = shapely.union_all(beds, grid_size=1e-6).difference(blocked)
        for part in shapely.get_parts(outline):
            if part.geom_type != "Polygon" or not part.intersects(covered):
                continue
            local = _clip_axes(paths, part.buffer(2e-6).intersection(allowed))
            if _contains_switch(local):
                yield replace(switch, main=local[0], branch=local[1]), part


def _diamond_patch(diamond, allowed):
    pivot = diamond.axes[0].intersection(diamond.axes[1])
    axes = _clip_axes(diamond.axes, allowed)
    axes = tuple(axes[shapely.dwithin(axes, pivot, STEM_TOLERANCE_M)])
    if len(axes) != 2 or not axes[0].crosses(axes[1]):
        return None
    outline = ballast_area(axes)
    if outline.geom_type != "Polygon":
        return None
    return replace(diamond, axes=axes), outline


def _plain_ground_patches(axes):
    for axis in axes:
        outline = axis.buffer(BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre")
        yield TrackLayout((axis,), ()), outline


def _track_fragments_outside_switch(switch, allowed):
    stem = common_switch_stem(switch.main, switch.branch)
    if stem == 0.0:
        return ()
    tip = switch.main.interpolate(stem)
    if allowed.covers(tip):
        return ()
    branch = substring(switch.branch, switch.branch.project(tip), switch.branch.length)
    axes = _clip_axes((switch.main, branch), allowed)
    if not shapely.is_simple(axes).all():
        return ()
    clearance = DEFAULT_RECIPE.gauge_m + RAIL_HEAD_WIDTH_M + FLANGEWAY_WIDTH_M
    a, b = shapely.STRtree(axes).query(axes, "dwithin", clearance)
    return np.delete(axes, np.unique(a[a != b]))


def _crop_crossovers(network, extent):
    """Keep both through tracks when a cropped crossover cannot clear its stock rail."""
    fixed, omitted = [], set()
    clearance = DEFAULT_RECIPE.gauge_m + RAIL_HEAD_WIDTH_M + FLANGEWAY_WIDTH_M
    for pair, link in crossover_pairs(network.turnouts):
        if not extent.covers(shapely.Point(pair[0].branch.coords[-1])):
            continue
        for turn in pair:
            stem = common_switch_stem(turn.main, turn.branch)
            if not stem or extent.covers(turn.main.interpolate(stem)):
                continue
            main = turn.main.intersection(extent)
            branch = turn.branch.intersection(extent)
            if not main.dwithin(branch, clearance):
                continue
            fixed.extend(pair)
            omitted.add(link)
            break
    if not fixed:
        return network, omitted
    removed = {turn.members for turn in fixed}
    return replace(
        network,
        ordinary=network.ordinary + tuple(turn.main for turn in fixed),
        turnouts=tuple(t for t in network.turnouts if t.members not in removed),
    ), omitted


def _ground_patches(layout, allowed, blocked):
    for diamond in layout.diamonds:
        patch = _diamond_patch(diamond, allowed)
        if patch is not None:
            local, outline = patch
            yield TrackLayout((), (), (local,)), outline
    for turnout in layout.turnouts:
        local = tuple(_local_switch_outlines((turnout,), allowed, blocked, allowed))
        if local:
            for switch, outline in local:
                yield TrackLayout((), (switch,)), outline
        else:
            yield from _plain_ground_patches(
                _track_fragments_outside_switch(turnout, allowed)
            )
    yield from _plain_ground_patches(_clip_axes(layout.ordinary, allowed))


def _is_track_junction(layout, recovered_turnouts):
    return bool(layout.diamonds) or any(
        frozenset(switch.members) in recovered_turnouts for switch in layout.turnouts
    )


def _junction_components(patches, recovered_turnouts, deck_terminals=()):
    outlines = shapely.STRtree([outline for _, outline in patches])
    assigned = set()
    for index, (layout, _) in enumerate(patches):
        if index in assigned:
            continue
        if not _is_track_junction(layout, recovered_turnouts) and not any(
            axis.coords[0] in deck_terminals or axis.coords[-1] in deck_terminals
            for axis in layout.axes
        ):
            continue
        component, pending = {index}, [index]
        while pending:
            outline = outlines.geometries[pending.pop()]
            neighbours = set(outlines.query(outline, "dwithin", STEM_TOLERANCE_M))
            pending.extend(neighbours - component)
            component.update(neighbours)
        assigned.update(component)
        yield [patches[i] for i in sorted(component)]


def _combined_layout(patches):
    return TrackLayout(
        tuple(axis for layout, _ in patches for axis in layout.ordinary),
        tuple(switch for layout, _ in patches for switch in layout.turnouts),
        tuple(diamond for layout, _ in patches for diamond in layout.diamonds),
    )


def _patch_courses(layout, tracks):
    if layout.turnouts:
        return frozenset(layout.turnouts[0].members)
    if layout.diamonds:
        return layout.diamonds[0].members
    (axis,) = layout.ordinary
    nearby = tracks.query(axis, "dwithin", STEM_TOLERANCE_M)
    matches = [
        i for i in nearby if tracks.geometries[i].buffer(STEM_TOLERANCE_M).covers(axis)
    ]
    return frozenset(matches) if len(matches) == 1 else frozenset()


def _adjoining_track_patches(patches, memberships):
    contacts = defaultdict(list)
    for i, ((layout, _), members) in enumerate(zip(patches, memberships, strict=True)):
        if layout.turnouts:
            switch = layout.turnouts[0]
            ends = [(switch.main, 0, 1), (switch.main, -1, -2), (switch.branch, -1, -2)]
        else:
            ends = [
                (axis, end, inward)
                for axis in layout.axes
                for end, inward in ((0, 1), (-1, -2))
            ]
        for axis, end, inward in ends:
            point = axis.coords[end]
            tangent = np.subtract(axis.coords[inward], point)
            tangent /= np.linalg.norm(tangent)
            contacts[point].append((i, tangent, members))
    neighbours = defaultdict(list)
    for point, ends in contacts.items():
        if len(ends) != 2:
            continue
        (a, u, first), (b, v, second) = ends
        if (
            a != b
            and first & second
            and np.linalg.norm(u + v) * BALLAST_WIDTH <= RAIL_CONTACT_TOLERANCE_M
        ):
            neighbours[a].append((b, point))
            neighbours[b].append((a, point))
    return neighbours


def _independent_sleeper_seats(area, tracks, members):
    indices = [
        i
        for i in tracks.query(area, "dwithin", SLEEPER_HALF_WIDTH_M)
        if i not in members
    ]
    seats = shapely.buffer(
        tracks.geometries[indices],
        SLEEPER_HALF_WIDTH_M,
        cap_style="flat",
        join_style="mitre",
    )
    return indices, seats


def _independent_sleeper_envelopes(area, tracks, members):
    _, seats = _independent_sleeper_seats(area, tracks, members)
    return shapely.union_all(seats)


def _rail_foot_envelopes(axes):
    return shapely.buffer(
        axes,
        rail_foot_reach(DEFAULT_RECIPE.gauge_m),
        cap_style="flat",
        join_style="mitre",
    )


def _trim_turnout_shoulders(outline, original, axes, tracks, members):
    extension = outline.difference(original, grid_size=1e-6)
    seats = _independent_sleeper_envelopes(extension, tracks, members)
    trim = extension.intersection(seats, grid_size=1e-6)
    if trim.area <= 1e-6:
        return outline
    bearing = _rail_foot_envelopes(axes)
    if np.any(shapely.area(shapely.intersection(bearing, trim)) > 1e-6):
        return None
    clipped = outline.difference(
        shapely.union_all(list(polygons(trim))), grid_size=1e-6
    )
    return clipped if clipped.geom_type == "Polygon" else None


def _turnout_ends(turnout):
    return turnout.main.coords[0], turnout.main.coords[-1], turnout.branch.coords[-1]


def _turnout_before_obstruction(patch, tracks, members, contact):
    layout, outline = patch
    if not layout.turnouts:
        return None
    seats = _independent_sleeper_envelopes(outline, tracks, members)
    if seats.is_empty:
        return None
    reach = rail_foot_reach(DEFAULT_RECIPE.gauge_m) + 2 * RAIL_CONTACT_TOLERANCE_M
    allowed = outline.difference(seats.buffer(reach, join_style="mitre"))
    if shapely.covers(allowed.buffer(RAIL_CONTACT_TOLERANCE_M), layout.axes).all():
        return None
    switches = tuple(_local_switch_outlines(layout.turnouts, allowed, seats, allowed))
    if len(switches) != 1:
        return None
    ((switch, area),) = switches
    if not any(
        previous == contact
        and np.linalg.norm(np.subtract(current, previous)) <= RAIL_CONTACT_TOLERANCE_M
        for previous, current in zip(
            _turnout_ends(layout.turnouts[0]), _turnout_ends(switch), strict=True
        )
    ):
        return None
    return TrackLayout((), (switch,)), area


def _fit_turnout_group(
    patches,
    blocked,
    tracks,
    tunnel_leads,
    height,
    tunnels,
    overpasses,
    anchor,
    design_for,
    members,
    fixed_deck,
):
    layout = _combined_layout(patches)
    outline = shapely.union_all([area for _, area in patches], grid_size=1e-6)
    if outline.geom_type != "Polygon" or outline.intersection(blocked).area > 1e-6:
        return None
    if len(patches) > 1:
        outline = _trim_turnout_shoulders(
            outline, patches[0][1], layout.axes, tracks, members
        )
        if outline is None:
            return None
    if overlaps_tunnel_lead(outline, tunnel_leads):
        return None
    if any(_turnout_rail_conflicts(outline, layout.axes, tracks)):
        return None
    for axis in layout.axes:
        design = design_for(axis)
        if design is None or design.track != DEFAULT_RECIPE:
            return None
    below = tuple(
        tunnel
        for tunnel in tunnels
        if outline.intersects(tunnel.footprint.difference(tunnel.openings))
    )
    points = np.asarray([anchor.continuation.coords[0]])
    retained = anchor.retained.partition_heights(points)[0]
    allowance = abs(float(retained - height(points)[0] - BALLAST_DEPTH))
    if not np.isfinite(allowance):
        return None
    return fit_rail_bed(
        outline,
        layout,
        layout.axes,
        height,
        below,
        tuple(deck for deck in overpasses if outline.intersects(deck.footprint)),
        anchors=(anchor,),
        approach_adjustment_m=allowance,
        fixed_deck=fixed_deck,
    )


def _turnout_rail_conflicts(outline, axes, tracks):
    band = shapely.union_all(axes).buffer(ALIGNMENT_ALLOWANCE_M + STEM_TOLERANCE_M)
    for index in tracks.query(outline, "intersects"):
        outside = tracks.geometries[index].intersection(outline).difference(band)
        if outside.length > STEM_TOLERANCE_M:
            yield index, outside


def _turnout_sleeper_conflicts(extension, axes, tracks, members):
    bearing = shapely.union_all(_rail_foot_envelopes(axes)).intersection(
        extension, grid_size=1e-6
    )
    indices, seats = _independent_sleeper_seats(bearing, tracks, members)
    overlap = shapely.intersection(bearing, seats)
    for index, contact in zip(indices, overlap, strict=True):
        if contact.area > 1e-6:
            course = tracks.geometries[index]
            yield index, course.intersection(contact.buffer(SLEEPER_HALF_WIDTH_M))


def _track_patch_group(patches, seeds, memberships, tracks):
    course_patches = defaultdict(list)
    for index, members in enumerate(memberships):
        for member in members:
            course_patches[member].append(index)
    covered = tuple(
        shapely.union_all(layout.axes).buffer(ALIGNMENT_ALLOWANCE_M + STEM_TOLERANCE_M)
        for layout, _ in patches
    )
    group = list(seeds)
    selected = set(seeds)
    original = patches[seeds[0]][1]
    while True:
        outline = shapely.union_all([patches[i][1] for i in group], grid_size=1e-6)
        axes = tuple(axis for i in group for axis in patches[i][0].axes)
        if outline.geom_type != "Polygon" or len(axes) > MAXIMUM_RAIL_BED_COURSES:
            return ()
        conflicts = [*_turnout_rail_conflicts(outline, axes, tracks)]
        extension = outline.difference(original, grid_size=1e-6)
        if not extension.is_empty:
            members = frozenset().union(*(memberships[i] for i in group))
            conflicts.extend(
                _turnout_sleeper_conflicts(extension, axes, tracks, members)
            )
        if not conflicts:
            return tuple(group) if len(group) > len(seeds) else ()
        additions = set()
        for source, section in conflicts:
            covering = [
                index
                for index in course_patches[source]
                if index not in selected
                and covered[index].intersection(section).length > STEM_TOLERANCE_M
            ]
            if not covering:
                return ()
            additions.update(covering)
        group.extend(sorted(additions))
        selected.update(additions)


def fit_anchored_ground_turnouts(
    courses,
    graph,
    extent,
    blocked,
    height,
    tunnels,
    overpasses,
    anchor,
    design_for,
    *,
    fixed_deck=None,
    recover_group=False,
):
    terminal = anchor.continuation.coords[0]
    mapped = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths)
    anchored = tuple(
        turnout for turnout in mapped.turnouts if terminal in _turnout_ends(turnout)
    )
    if not anchored:
        return None
    mapped = seat_diamonds_at_turnouts(mapped, DEFAULT_RECIPE, fixed_terminal=terminal)
    half = BALLAST_WIDTH / 2
    allowed = extent.buffer(-half).difference(blocked.buffer(half))
    allowed = rail_terminal_clearance(
        TrackLayout((), anchored).axes, allowed, blocked, extent, {terminal}
    )
    patches = list(_ground_patches(mapped, allowed, blocked))
    seeds = [
        i
        for i, (layout, _) in enumerate(patches)
        if layout.turnouts
        and any(terminal in (axis.coords[0], axis.coords[-1]) for axis in layout.axes)
    ]
    if len(seeds) != 1:
        return None
    (seed,) = seeds
    tracks = shapely.STRtree([line for _, line in courses])
    leads = rail_tunnel_leads(courses, graph)

    memberships = [_patch_courses(layout, tracks) for layout, _ in patches]

    def members_of(group):
        return frozenset().union(*(memberships[i] for i in group))

    def fit(group):
        return _fit_turnout_group(
            [patches[i] for i in group],
            blocked,
            tracks,
            leads,
            height,
            tunnels,
            overpasses,
            anchor,
            design_for,
            members_of(group),
            fixed_deck,
        )

    selected = [seed]
    bed = fit(selected)
    recovered = False
    if bed is None and recover_group:
        group = _track_patch_group(patches, selected, memberships, tracks)
        if group:
            selected = list(group)
            bed = fit(selected)
            recovered = bed is not None
    if bed is None:
        return None
    neighbours = _adjoining_track_patches(patches, memberships)
    visited = set(selected)
    pending = selected.copy()
    while pending:
        for i, contact in neighbours[pending.pop()]:
            if i in visited:
                continue
            visited.add(i)
            group = [*selected, i]
            candidate = fit(group)
            if candidate is None and (recover_group or patches[i][0].diamonds):
                compound = _track_patch_group(patches, group, memberships, tracks)
                if compound:
                    candidate = fit(compound)
                    if candidate is not None:
                        group = compound
                        recovered = True
            local = None
            if candidate is None:
                original = patches[i]
                local = _turnout_before_obstruction(
                    original, tracks, members_of(group), contact
                )
                if local is not None:
                    patches[i] = local
                    candidate = fit(group)
                    if candidate is None:
                        patches[i] = original
            if candidate is not None:
                if local is not None:
                    ends = shapely.points(_turnout_ends(local[0].turnouts[0]))
                    neighbours[i] = [
                        (j, point)
                        for j, point in neighbours[i]
                        if shapely.dwithin(
                            ends, shapely.Point(point), RAIL_CONTACT_TOLERANCE_M
                        ).any()
                    ]
                additions = group[len(selected) :]
                visited.update(additions)
                pending.extend(additions)
                selected = list(group)
                bed = candidate
    return replace(bed, recovered_group=True) if recovered else bed


def rail_tunnel_leads(courses, graph):
    rail_mouths = {
        portal.ground
        for portal in (() if graph is None else graph.portals)
        if portal.structure.domain[0] == "rail"
        and portal.structure.domain[2] == "tunnel"
        and (portal.enter_modes or portal.exit_modes)
    }
    # Orient every reservation from the portal towards the surface junction.
    return shapely.STRtree(
        [
            line if end == 0 else line.reverse()
            for nodes, line in courses
            for end in (0, -1)
            if nodes[end] in rail_mouths
        ]
    )


def overlaps_tunnel_lead(outline, tunnel_leads, *, surface_joints=()):
    nearby = tunnel_leads.geometries[tunnel_leads.query(outline, "intersects")]
    if surface_joints:
        nearby = [lead for lead in nearby if lead.coords[0] not in surface_joints]
    return np.any(
        shapely.length(shapely.intersection(nearby, outline)) > STEM_TOLERANCE_M
    )


def _recovered_turnouts(courses, geometry, designed=()):
    ends = {node: set() for node in designed}
    if geometry is not None:
        ends.update(
            (node, set()) for route in geometry.crossovers for node in route.turnouts
        )
        ends.update((node, set()) for node in geometry.terminal_joins)
    if not ends:
        return set()
    for i, (nodes, _) in enumerate(courses):
        for node in (nodes[0], nodes[-1]):
            if node in ends:
                ends[node].add(i)
    return {frozenset(members) for members in ends.values() if len(members) == 3}


def deck_ballast_anchors(axes, outline, decks, terminal_modes):
    if not decks:
        return ()
    ends = {}
    for axis in axes:
        for course in (axis, shapely.reverse(axis)):
            ends.setdefault(course.coords[0], []).append(course)
    boundary = outline.boundary.buffer(RAIL_CONTACT_TOLERANCE_M)
    anchors, ambiguous = {}, set()
    for deck in decks:
        supported = deck.footprint.buffer(RAIL_CONTACT_TOLERANCE_M)
        for track in deck.tracks:
            for inward in (track, shapely.reverse(track)):
                point = inward.coords[0]
                if (
                    point not in ends
                    or point in ambiguous
                    or deck.mode not in terminal_modes.get(point, ())
                ):
                    continue
                start, neighbour = np.asarray(inward.coords[:2])
                tangent = neighbour - start
                length = np.linalg.norm(tangent)
                tangent /= length
                normal = tangent[::-1] * [-1, 1]
                edge = start + np.array([-1, 1])[:, None] * normal * BALLAST_WIDTH / 2
                section = shapely.LineString(edge)
                if not boundary.covers(section):
                    continue
                reference = np.vstack((edge, edge + min(0.25, length) * tangent))
                if not supported.covers(shapely.Polygon(reference[[0, 1, 3, 2]])):
                    continue
                [course, *_] = ends[point]
                outgoing = np.asarray(course.coords[1]) - start
                outgoing /= np.linalg.norm(outgoing)
                if (
                    np.linalg.norm(tangent + outgoing) * BALLAST_WIDTH
                    > RAIL_CONTACT_TOLERANCE_M
                ):
                    continue
                height = float(deck.height(start)) + BALLAST_DEPTH
                if point in anchors:
                    if (
                        abs(anchors[point].retained.mesh.vertices[0, 2] - height)
                        > RAIL_CONTACT_TOLERANCE_M
                    ):
                        ambiguous.add(point)
                        del anchors[point]
                    continue
                retained = SurfaceSampler(
                    Mesh(np.c_[reference, np.full(4, height)], [[0, 1, 3], [0, 3, 2]]),
                    xy_tolerance_m=RAIL_CONTACT_TOLERANCE_M,
                )
                anchors[point] = RailBallastAnchor(course, section, retained)
    return tuple(anchors.values())


def anchor_adjustment(anchors, height):
    if not anchors:
        return 0.0
    points = np.array([a.continuation.coords[0] for a in anchors])
    levels = np.array([a.retained.mesh.vertices[0, 2] for a in anchors])
    return float(np.max(np.abs(levels - height(points) - BALLAST_DEPTH)))


def rail_terminal_clearance(axes, allowed, blocked, extent, terminals):
    if not terminals:
        return allowed
    leads = []
    for axis in axes:
        for course in (axis, shapely.reverse(axis)):
            point = course.coords[0]
            if point not in terminals or allowed.covers(shapely.Point(point)):
                continue
            parts = shapely.get_parts(course.intersection(allowed))
            stations = [
                course.project(shapely.Point(end))
                for part in parts
                if part.geom_type == "LineString" and not part.is_empty
                for end in (part.coords[0], part.coords[-1])
            ]
            if not stations:
                continue
            reach = min(course.length, min(stations) + 8 * STEM_TOLERANCE_M)
            lead = substring(course, 0, reach)
            footprint = lead.buffer(
                BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"
            )
            if (
                extent.covers(footprint)
                and footprint.intersection(blocked).area <= 1e-6
            ):
                leads.append(lead.buffer(2 * RAIL_CONTACT_TOLERANCE_M))
    return allowed.union(shapely.union_all(leads)) if leads else allowed


def ground_junction_rails(
    courses,
    graph,
    allowed,
    blocked,
    height,
    tunnels,
    overpasses,
    occupied,
    *,
    extent,
    decks=(),
    deck_contact_required=False,
    deck_crossings_only=False,
    reserved_deck_tracks=(),
    joint_deck_layout=None,
    network=None,
    designed_turnouts=(),
):
    if network is None:
        network = track_layout(courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths)
    recovered_turnouts = _recovered_turnouts(
        courses, graph.rail_geometry, designed_turnouts
    )
    if not decks and not _is_track_junction(network, recovered_turnouts):
        return ()
    omitted = set()
    if not decks:
        network, omitted = _crop_crossovers(network, extent)
    tracks = shapely.STRtree(
        [line for i, (_, line) in enumerate(courses) if i not in omitted]
    )
    tunnel_leads = rail_tunnel_leads(courses, graph)
    fitted = []
    terminal_modes = terminal_modes_for(courses) if decks else {}
    network, deck_terminals = align_deck_terminals(network, decks, terminal_modes)
    allowed = rail_terminal_clearance(
        network.axes, allowed, blocked, extent, deck_terminals
    )
    patches = tuple(_ground_patches(network, allowed, blocked))
    for component in _junction_components(patches, recovered_turnouts, deck_terminals):
        outline = shapely.union_all([area for _, area in component], grid_size=1e-6)
        if (
            outline.geom_type != "Polygon"
            or outline.intersection(blocked, grid_size=1e-6).area > 1e-6
            or outline.intersection(occupied, grid_size=1e-6).area > 1e-6
            or overlaps_tunnel_lead(outline, tunnel_leads)
        ):
            continue
        layout = _combined_layout(component)
        band = shapely.union_all(layout.axes).buffer(
            ALIGNMENT_ALLOWANCE_M + STEM_TOLERANCE_M
        )
        relevant = tracks.geometries[tracks.query(outline, "intersects")]
        if any(
            axis.intersection(outline).difference(band).length > STEM_TOLERANCE_M
            for axis in relevant
        ):
            continue
        below = tuple(
            t for t in tunnels if outline.intersects(t.footprint.difference(t.openings))
        )
        if deck_crossings_only:
            if layout.diamonds:
                product = fit_deck_crossing(
                    outline,
                    layout,
                    decks,
                    extent,
                    height,
                    tunnels,
                    overpasses,
                    reserved_deck_tracks,
                    joint_layout=joint_deck_layout,
                    blocked=blocked,
                    occupied=occupied,
                )
                if product is not None:
                    fitted.append(product)
                    occupied = occupied.union(product[0].footprint, grid_size=1e-6)
            continue
        anchors = deck_ballast_anchors(layout.axes, outline, decks, terminal_modes)
        if not anchors and (
            deck_contact_required or not _is_track_junction(layout, recovered_turnouts)
        ):
            continue
        anchored = {anchor.continuation.coords[0] for anchor in anchors}
        if any(
            turn.main.coords[0] in deck_terminals
            and turn.main.coords[0] not in anchored
            and not _contains_switch((turn.main, turn.branch))
            for turn in layout.turnouts
        ):
            continue
        bed = fit_rail_bed(
            outline,
            layout,
            layout.axes,
            height,
            below,
            overpasses,
            approach_adjustment_m=anchor_adjustment(anchors, height),
            anchors=anchors,
        )
        if bed is not None:
            fitted.append(bed.product())
            occupied = occupied.union(outline, grid_size=1e-6)
    return fitted


def _recover_switch_beds(
    layout, allowed, blocked, height, tunnels, claimed, overpasses, inferred
):
    covered = shapely.union_all([t.footprint.difference(t.openings) for t in tunnels])
    fixed = shapely.union_all([bed.formation.footprint for bed in claimed])
    fitted = []
    # A long common stem can cross a tunnel well before the actual switch.
    # Leave intervening merges to the surface solver, which also fits the bore floor.
    merges = defaultdict(list)
    for proposal in inferred:
        if not covered.intersects(proposal.joint):
            merges[proposal.members[0]].append(proposal.joint)
    for switch, outline in _local_switch_outlines(
        layout.turnouts, allowed, blocked, covered
    ):
        if any(
            switch.main.dwithin(joint, STEM_TOLERANCE_M)
            and switch.branch.dwithin(joint, STEM_TOLERANCE_M)
            for member in switch.members
            for joint in merges.get(member, ())
        ):
            continue
        if outline.intersection(fixed).area > 1e-6:
            continue
        neighbours = [
            bed
            for bed in fitted
            if outline.intersection(bed.formation.footprint).area > 1e-6
        ]
        footprint = shapely.union_all(
            [outline, *(bed.formation.footprint for bed in neighbours)], grid_size=1e-6
        )
        if (
            footprint.geom_type != "Polygon"
            or footprint.intersection(blocked).area > 1e-6
        ):
            continue
        group = TrackLayout(
            (), (*(turn for bed in neighbours for turn in bed.layout.turnouts), switch)
        )
        bed = fit_rail_bed(footprint, group, group.axes, height, tunnels, overpasses)
        if bed is not None:
            replaced = {id(item) for item in neighbours}
            fitted = [item for item in fitted if id(item) not in replaced]
            fitted.append(bed)
    return fitted


def shared_tunnel_rails(
    candidates,
    courses,
    allowed,
    blocked,
    tunnels,
    height,
    *,
    overpasses=(),
    inferred=(),
):
    beds = shapely.buffer(
        candidates, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"
    )
    target = shapely.union_all([tunnel.footprint for tunnel in tunnels])
    components = shapely.get_parts(shapely.union_all(beds, grid_size=1e-6))
    near_cover = components[shapely.intersects(components, target)]
    if not len(near_cover):
        return ()
    layout = track_layout(courses, ALIGNMENT_ALLOWANCE_M)
    if not layout.turnouts:
        return ()
    patches = tuple(_ground_patches(layout, allowed, blocked))
    result = []
    for outline in near_cover:
        if outline.intersection(blocked).area > 1e-6:
            continue
        boundary = outline.buffer(1e-6)
        source = shapely.covered_by(candidates, boundary)
        if np.count_nonzero(source) < 2:
            continue
        local = _combined_layout(
            [
                (patch, area)
                for patch, area in patches
                if all(boundary.covers(axis) for axis in patch.axes)
            ]
        )
        if not local.turnouts and not local.diamonds:
            continue
        bed = fit_rail_bed(outline, local, local.axes, height, tunnels, overpasses)
        if bed is not None:
            result.append(bed)
    recovered = _recover_switch_beds(
        layout, allowed, blocked, height, tunnels, result, overpasses, inferred
    )
    return [bed.product() for bed in (*result, *recovered)]


def fit_siding_ladders(found, ladders, extent, height, reserved, overpasses):
    """Reconnect plain siding beds only when all switches fit without losing track."""
    half = BALLAST_WIDTH / 2
    for courses in ladders:
        proposed = track_layout(courses, ALIGNMENT_ALLOWANCE_M, allow_crossovers=False)
        if len(proposed.turnouts) * 2 + 1 != len(courses):
            continue
        band = shapely.union_all([line for _, line in courses]).buffer(
            DEFAULT_RECIPE.gauge_m / 2
        )
        candidates = {
            i: shapely.LineString(b.centreline)
            for i, (b, _) in enumerate(found)
            if not (
                b.layout
                or b.running_axes
                or b.open_ends
                or b.deck_hardware
                or b.replaced_road
            )
            and b.gauge_m == DEFAULT_RECIPE.gauge_m
            and band.covers(shapely.LineString(b.centreline))
        }
        if len(candidates) < 2:
            continue
        fixed = shapely.union_all(
            [
                reserved,
                *(b.footprint for i, (b, _) in enumerate(found) if i not in candidates),
            ]
        )
        allowed = extent.buffer(-half).difference(fixed.buffer(half))
        patches = list(
            _local_switch_outlines(proposed.turnouts, allowed, fixed, allowed)
        )
        switches = tuple(t for t, _ in patches)
        if len(switches) != len(proposed.turnouts) or not _joined_ladder(switches):
            continue
        layout = TrackLayout((), switches)
        area = shapely.union_all([a for _, a in patches], grid_size=1e-6)
        if area.geom_type != "Polygon" or area.intersection(fixed).area > 1e-6:
            continue
        touched = [
            i
            for i in candidates
            if area.intersection(found[i][0].footprint).area > 1e-6
        ]
        corridor = shapely.union_all(layout.axes).buffer(DEFAULT_RECIPE.gauge_m / 2)
        if len(touched) < 2 or not all(corridor.covers(candidates[i]) for i in touched):
            continue
        bed = fit_rail_bed(area, layout, layout.axes, height, (), overpasses)
        if bed is not None:
            for i in reversed(touched):
                del found[i]
            found.append(bed.product())


def _joined_ladder(switches):
    ends = {}
    for switch in switches:
        boundary = shapely.MultiPoint(
            [switch.main.coords[0], switch.main.coords[-1], switch.branch.coords[-1]]
        )
        for member in switch.members:
            if member in ends and not boundary.dwithin(ends[member], STEM_TOLERANCE_M):
                return False
            ends[member] = boundary
    return len(ends) == 2 * len(switches) + 1
