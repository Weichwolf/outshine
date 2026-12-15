"""Fit mapped surface rail to a continuous formation above any covered road."""

from collections import defaultdict
from dataclasses import replace
from functools import cache, partial

import numpy as np
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from outshine.architecture.transport.bridge_passages import route_sections
from outshine.architecture.transport.elevated_rail import BALLAST_DEPTH, BALLAST_WIDTH
from outshine.architecture.transport.horizontal import corner
from outshine.architecture.transport.paired_rail_turnouts import paired_turnouts
from outshine.architecture.transport.rail_approaches import (
    RAIL_CONTACT_TOLERANCE_M,
    RailFormation,
    rail_neighbors,
)
from outshine.architecture.transport.rail_deck_alignment import (
    RailTerminal,
    align_deck_terminals,
    approach_contacts,
    deck_approach_height,
    deck_car_clearance,
    terminal_modes_for,
)
from outshine.architecture.transport.rail_deck_routes import bridge_track_layout
from outshine.architecture.transport.rail_design import (
    DEFAULT_RAIL_DESIGN,
    default_rail_design,
)
from outshine.architecture.transport.rail_diamond_seats import seat_ground_diamonds
from outshine.architecture.transport.rail_hardware import (
    RailRecipe,
    bake_rail_sleepers,
    build_rail_hardware,
)
from outshine.architecture.transport.rail_inferred_turnouts import (
    inferred_turnouts,
    reserve_stock_tracks,
)
from outshine.architecture.transport.rail_parameters import PLATFORM_REACH_M
from outshine.architecture.transport.rail_profiles import fit_ballast, profile_floor
from outshine.architecture.transport.rail_routes import surface_rail_courses
from outshine.architecture.transport.rail_station_loops import station_loops
from outshine.architecture.transport.rail_turnout_seats import (
    connect_turnout_routes,
    station_surface_joints,
)
from outshine.architecture.transport.rail_turnouts import (
    ALIGNMENT_ALLOWANCE_M,
    MINIMUM_TURN_RADIUS_M,
    TURN_CHORD_ERROR_M,
    TrackLayout,
    common_switch_stem,
    course_ends,
    track_layout,
    turnout_centre,
)
from outshine.architecture.transport.rail_vehicle import CAR_LENGTH_M
from outshine.architecture.transport.rail_water_spans import bank_rail_height
from outshine.architecture.transport.rail_yards import siding_ladders, yard_plans
from outshine.architecture.transport.shared_rail import (
    fit_rail_bed,
    fit_siding_ladders,
    ground_junction_rails,
    overlaps_tunnel_lead,
    rail_terminal_clearance,
    rail_tunnel_leads,
    shared_tunnel_rails,
)
from outshine.architecture.transport.tram_rails import (
    FLANGEWAY_WIDTH_M,
    RAIL_HEAD_WIDTH_M,
)
from outshine.architecture.transport.viaducts import viaduct_columns
from outshine.geometry.polygons import polygonal_area, polygons
from outshine.geometry.sampling import SurfaceSampler

SLEEPER_MARGIN_M = 0.10


def _separate_tunnel_lead(line, footprint, tunnel_leads):
    if tunnel_leads is None:
        return False
    return any(
        lead.disjoint(footprint) and line.covers(lead)
        for lead in tunnel_leads.geometries[tunnel_leads.query(line)]
    )


def surface_rail_axes(
    features,
    extent,
    decks,
    routes,
    *,
    overpasses=(),
    platforms=None,
    tunnel_leads=None,
    direct_terminals=(),
):
    if routes is not None and not decks:
        return routes
    ports, index = rail_neighbors(features)
    claims = [
        (
            deck.footprint,
            {
                shapely.normalize(line)
                for track in deck.tracks
                for port in (track.coords[0], track.coords[-1])
                if port not in direct_terminals
                for line in ports.get(port, ())
            },
        )
        for deck in decks
    ]
    if routes is not None:
        openings = shapely.union_all(
            [
                cover.lower_routes
                for cover in overpasses
                if getattr(cover, "at_grade", False)
            ],
            grid_size=1e-6,
        )
        if platforms is not None and not platforms.is_empty:
            openings = openings.union(platforms.buffer(PLATFORM_REACH_M))
        reserve = shapely.union_all(
            [
                part
                for footprint, claimed in claims
                for line in claimed
                for part in shapely.get_parts(
                    line.intersection(footprint)
                    if line.intersection(openings).length > BALLAST_WIDTH
                    or _separate_tunnel_lead(line, footprint, tunnel_leads)
                    else line
                )
                if part.geom_type == "LineString"
            ],
            grid_size=1e-6,
        )
        if reserve.is_empty:
            return routes
        return tuple(
            shapely.get_parts(shapely.difference(routes, reserve.buffer(1e-4)))
        )
    claimed = set().union(*(axes for _, axes in claims))
    lines = [
        index.geometries[i]
        for i in index.query(extent, "intersects")
        if index.geometries[i] not in claimed
    ]
    return shapely.get_parts(shapely.line_merge(shapely.MultiLineString(lines)))


def _independent_ballast(layout, height, tunnels, overpasses, contacts=()):
    station, sections, cells, _ = layout
    centre = sections.mean(axis=1)
    if overpasses:
        height = bank_rail_height(height, (shapely.LineString(centre),), overpasses)
    prior = height(centre) + BALLAST_DEPTH
    if not np.isfinite(prior).all():
        return None
    floor = profile_floor(cells, tunnels)
    ends = None
    if (
        overpasses
        and not contacts
        and all(getattr(cover, "at_grade", False) for cover in overpasses)
    ):
        # A station roof constrains clearance, not the height of a free track end.
        ends = (None, None)
    elif (overpasses and contacts) or any(
        getattr(cover, "at_grade", False) for cover in overpasses
    ):
        # Terrain samples at cropped ends can violate the grade before clearance is applied.
        approach = fit_ballast(station, sections, prior, floor)
        if approach is None:
            return None
        ends = approach.vertices[[0, -1], 2]
    pins = []
    for end, terminal in contacts:
        z = terminal.elevation
        if ends is not None:
            ends[end] = z
        next_index = 1 if end == 0 else -2
        step = abs(station[next_index] - station[end])
        pins.extend(((end, z), (next_index, z + step * terminal.outgoing_grade)))
    return fit_ballast(
        station, sections, prior, floor, overpasses, ends=ends, fixed_stations=pins
    )


def _fit_formation(
    layout,
    height,
    tunnels,
    platform,
    overpasses,
    *,
    contacts=(),
    verify_footprint=False,
    recipe=DEFAULT_RAIL_DESIGN.track,
):
    _, sections, _, footprint = layout
    centre = sections.mean(axis=1)
    # At a clipped end, use the full-width face to recover the tangent.
    # A very short first chord magnifies the rounding of the two midpoints.
    if len(centre) >= 4:
        for end, neighbor in ((0, 1), (-1, -2)):
            across = sections[end, 1] - sections[end, 0]
            chord = centre[neighbor] - centre[end]
            skew = chord @ across
            if abs(skew) > RAIL_CONTACT_TOLERANCE_M * np.linalg.norm(chord):
                centre[neighbor] -= across * (skew / (across @ across))
    hardware, _ = build_rail_hardware(centre, 0.0, recipe)
    if hardware is None:
        return None
    if (
        verify_footprint
        and not shapely.covers(
            footprint.buffer(RAIL_CONTACT_TOLERANCE_M), hardware.footprints
        ).all()
    ):
        return None
    mesh = _independent_ballast(layout, height, tunnels, overpasses, contacts)
    if mesh is None:
        return None
    formation = RailFormation(
        footprint,
        centre,
        SurfaceSampler(mesh, xy_tolerance_m=3e-6, height_tolerance_m=4e-6),
        gauge_m=recipe.gauge_m,
    )
    products = []
    for material, product in (
        ("rail head", hardware.rails),
        ("rail sleeper", bake_rail_sleepers(hardware.sleeper_transforms)),
    ):
        points = product.vertices.copy()
        if (
            platform is not None
            and shapely.intersects_xy(platform, *points[:, :2].T).any()
        ):
            return None
        sampled = np.concatenate(
            [
                formation.surface.sample(chunk[:, :2]).points_enu_m[:, 2]
                for chunk in np.array_split(points, 1 + len(points) // 65536)
            ]
        )
        if not np.isfinite(sampled).all():
            return None
        points[:, 2] += sampled
        products.append((material, points, product.triangles))
    return formation, products


def _fit_independent_tracks(
    candidates,
    blocked,
    occupied,
    height,
    tunnels,
    platforms,
    overpasses,
    *,
    terminals_by_point=None,
    spread_miters=False,
    trim_shoulders=False,
    design_for=default_rail_design,
):
    rejected, fitted = [], {}
    occupied = polygonal_area(occupied)
    for line in candidates:
        design = design_for(line)
        if design is None:
            continue
        layout = route_sections(line, BALLAST_WIDTH, spread_miters=spread_miters)
        if layout is None and not spread_miters:
            layout = route_sections(line, BALLAST_WIDTH, spread_miters=True)
        if layout is None:
            continue
        footprint = layout[-1]
        if footprint.intersection(blocked).area > 1e-6:
            continue
        contact = None
        if platforms.intersects(footprint):
            contact = polygonal_area(platforms.intersection(footprint, grid_size=1e-6))
            if not contact.is_empty:
                footprint = footprint.difference(contact, grid_size=1e-6)
                if footprint.geom_type != "Polygon" or not footprint.buffer(
                    2e-6
                ).covers(line):
                    continue
        overlap = footprint.intersection(occupied).area > 1e-6
        if overlap:
            if not trim_shoulders:
                rejected.append(line)
                continue
            footprint = footprint.difference(
                occupied.buffer(RAIL_CONTACT_TOLERANCE_M), grid_size=1e-6
            )
            if footprint.geom_type != "Polygon" or not footprint.buffer(
                RAIL_CONTACT_TOLERANCE_M
            ).covers(line):
                rejected.append(line)
                continue
        overhead = tuple(
            deck for deck in overpasses if deck.footprint.intersects(footprint)
        )
        product = _fit_formation(
            (*layout[:-1], footprint),
            height,
            tunnels,
            contact,
            overhead,
            contacts=[
                (end, terminals_by_point[line.coords[end]])
                for end in (0, -1)
                if terminals_by_point and line.coords[end] in terminals_by_point
            ],
            verify_footprint=overlap,
            recipe=design.track,
        )
        if product is not None:
            fitted[line] = product
            occupied = polygonal_area(occupied.union(footprint, grid_size=1e-6))
        elif trim_shoulders:
            rejected.append(line)
        elif overhead:
            obstruction = shapely.union_all([deck.footprint for deck in overhead])
            rejected.extend(
                _track_parts(line.difference(obstruction.buffer(BALLAST_WIDTH / 2)))
            )
    return fitted, rejected, occupied


def _usable_track(part):
    return (
        part.geom_type == "LineString"
        and part.is_simple
        and part.length >= BALLAST_WIDTH
    )


def _track_parts(geometry):
    return [part for part in shapely.get_parts(geometry) if _usable_track(part)]


def _track_priority(line):
    return -line.length, line.wkb


def _recovery_order(parts, network, extent):
    """Keep a clipped turnout's through track ahead of overlapping branch stubs."""
    ordered = sorted(parts, key=_track_priority)
    if len(ordered) < 2 or network is None or not network.turnouts:
        return ordered
    boundary = extent.boundary
    clipped = [
        i
        for i, line in enumerate(ordered)
        if line.boundary.dwithin(boundary, BALLAST_WIDTH / 2 + RAIL_CONTACT_TOLERANCE_M)
    ]
    if len(clipped) < 2:
        return ordered
    mains = shapely.STRtree([turn.main for turn in network.turnouts])
    shoulders = shapely.buffer(
        [ordered[i] for i in clipped],
        BALLAST_WIDTH / 2,
        cap_style="flat",
        join_style="mitre",
    )
    index = shapely.STRtree(shoulders)
    promoted = {}
    for slot, i in enumerate(clipped):
        line = ordered[i]
        candidates = mains.query(line, "dwithin", RAIL_CONTACT_TOLERANCE_M)
        if not any(
            mains.geometries[j].buffer(RAIL_CONTACT_TOLERANCE_M).covers(line)
            for j in candidates
        ):
            continue
        for j in sorted(index.query(shoulders[slot], "intersects")):
            other = clipped[j]
            if other >= i:
                break
            if shoulders[slot].intersection(shoulders[j]).area > 1e-6:
                promoted[i] = other
                break
    order = sorted(
        range(len(ordered)), key=lambda i: (promoted.get(i, i), i not in promoted)
    )
    return [ordered[i] for i in order]


def _station_candidates(lines, clearance):
    parts, sources = shapely.get_parts(
        shapely.intersection(lines, clearance), return_index=True
    )
    ranked = sorted(
        (
            (part, i)
            for part, i in zip(parts, sources, strict=True)
            if _usable_track(part)
        ),
        key=lambda entry: _track_priority(entry[0]),
    )
    candidates = [part for part, _ in ranked]
    groups = defaultdict(list)
    for slot, (_, i) in enumerate(ranked):
        coords = lines[i].coords
        groups[frozenset((coords[0], coords[-1]))].append(slot)

    # Compare alternatives between the same switches before clipping changes
    # their relative lengths. Keep unrelated tracks in their original slots.
    tree = None
    for slots in groups.values():
        members = {ranked[slot][1] for slot in slots}
        if len(members) < 2:
            continue
        if tree is None:
            tree = shapely.STRtree(lines)
        conflicts = {}
        for i in members:
            strip = lines[i].buffer(BALLAST_WIDTH, cap_style="flat")
            nearby = [j for j in tree.query(strip) if j not in members]
            overlap = shapely.intersection(tree.geometries[nearby], strip)
            conflicts[i] = float(shapely.length(overlap).sum())
        ordered = sorted(slots, key=lambda slot: conflicts[ranked[slot][1]])
        for slot, choice in zip(slots, ordered, strict=True):
            candidates[slot] = ranked[choice][0]
    return candidates


def _parts_in_clearance(lines, clearance):
    return _track_parts(shapely.intersection(lines, clearance))


def _recoverable_tracks(parts, approaches):
    """Keep short pieces only where an original approach can still connect."""
    terminals = None
    for part in parts:
        if part.length < CAR_LENGTH_M:
            if terminals is None:
                terminals = shapely.STRtree(shapely.boundary(approaches))
            if not terminals.query(
                part.boundary, "dwithin", RAIL_CONTACT_TOLERANCE_M
            ).size:
                continue
        yield part


def _round_blocked_bends(line, clearance, *, isolated=False):
    knots = np.asarray(line.coords)
    points = shapely.points(knots)
    clear = shapely.dwithin(clearance, points, RAIL_CONTACT_TOLERANCE_M)
    bends = np.flatnonzero(clear[:-2] & ~clear[1:-1] & clear[2:]) + 1
    if not len(bends) or (isolated and len(bends) != 1):
        return line
    segments = np.diff(knots, axis=0)
    lengths = np.linalg.norm(segments, axis=1)
    headings = np.arctan2(segments[:, 1], segments[:, 0])
    parts, start = [], 0
    for i in bends:
        if not clearance.dwithin(points[i], ALIGNMENT_ALLOWANCE_M):
            continue
        angle = (headings[i] - headings[i - 1] + np.pi) % (2 * np.pi) - np.pi
        if abs(angle) < 1e-5:
            continue
        run = min(lengths[i - 1 : i + 1])
        trim = ALIGNMENT_ALLOWANCE_M / np.tan(abs(angle) / 4)
        if isolated:
            # Preserve both tangents and avoid duplicate knots at the arc ends.
            if trim >= run - RAIL_CONTACT_TOLERANCE_M:
                continue
        else:
            trim = min(trim, run / 2)
        radius = trim / np.tan(abs(angle) / 2)
        if radius < MINIMUM_TURN_RADIUS_M:
            continue
        arc, _ = corner(
            knots,
            i,
            angle,
            headings[i - 1],
            trim,
            {"model": "circle", "radius_m": radius, "error_m": TURN_CHORD_ERROR_M},
        )
        if clearance.covers(shapely.LineString(arc)):
            parts.extend((knots[start:i], arc))
            start = i + 1
    if not parts:
        return line
    rounded = shapely.LineString(np.vstack((*parts, knots[start:])))
    return rounded if rounded.is_simple else line


def _ease_parallel_bends(candidates, centre_space, design_for):
    """Ease one crowded corner before the first bed claims both shoulders."""
    tree = shapely.STRtree(candidates)
    result = list(candidates)
    for i, axis in enumerate(candidates):
        if len(axis.coords) < 3:
            continue
        design = design_for(axis)
        if design is None:
            continue
        spacing = (BALLAST_WIDTH + design.track.sleeper_length_m) / 2 + SLEEPER_MARGIN_M
        for j in sorted(tree.query(axis, "dwithin", spacing)):
            if j == i:
                continue
            other = result[j]
            distance = axis.distance(other)
            if not spacing - ALIGNMENT_ALLOWANCE_M <= distance < spacing:
                continue
            keep = centre_space.difference(other.buffer(spacing))
            eased = _round_blocked_bends(axis, keep, isolated=True)
            if (
                eased is axis
                or eased.distance(other) < spacing
                or design_for(eased) != design
            ):
                continue
            changed = eased.difference(axis.buffer(RAIL_CONTACT_TOLERANCE_M))
            nearby = tree.query(
                changed, "dwithin", BALLAST_WIDTH + ALIGNMENT_ALLOWANCE_M
            )
            if any(
                k not in (i, j) and changed.dwithin(result[k], BALLAST_WIDTH)
                for k in nearby
            ):
                continue
            result[i] = eased
            break
    return result


def _rounded_track_parts(lines, clearance, design_for):
    candidates = {}
    for line in lines:
        rounded = _round_blocked_bends(line, clearance)
        if rounded is line:
            continue
        design = design_for(line)
        original = line.buffer(RAIL_CONTACT_TOLERANCE_M)
        for part in _parts_in_clearance((rounded,), clearance):
            if not original.covers(part):
                candidates[part] = design
    return candidates


def _overlapping_track_groups(axes, beds, overlaps):
    a, b = shapely.STRtree(overlaps).query(overlaps, "intersects")
    unique = a < b
    a, b = a[unique], b[unique]
    shares_bed = shapely.area(shapely.intersection(overlaps[a], overlaps[b])) > 1e-6
    a, b = a[shares_bed], b[shares_bed]
    if not len(a):
        return
    size = len(axes)
    joins = coo_matrix((np.ones(len(a)), (a, b)), shape=(size, size))
    _, membership = connected_components(joins, directed=False)
    for group in np.unique(membership[a]):
        members = membership == group
        outline = shapely.union_all(beds[members], grid_size=1e-6)
        if outline.geom_type == "Polygon":
            yield axes[members], outline


def _fixed_tracks(candidates, courses, network):
    if network is None or not network.turnouts:
        return candidates
    # Shared ballast locks the ends that must remain trimmable at a switch.
    centres = shapely.STRtree(
        [
            turnout_centre([courses[i] for i in turn.members])
            for turn in network.turnouts
        ]
    )
    reserved = set(
        centres.query(
            shapely.boundary(candidates), "dwithin", RAIL_CONTACT_TOLERANCE_M
        )[0]
    )
    return [line for i, line in enumerate(candidates) if i not in reserved]


def _parallel_track_groups(candidates, rejected, overpasses, design_for):
    axes = np.asarray(candidates, dtype=object)
    beds = shapely.buffer(axes, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre")
    if overpasses:
        span = shapely.union_all([deck.footprint for deck in overpasses])
        crossing = shapely.crosses(axes, span)
        covered = shapely.intersection(beds[crossing], span)
        for group, outline in _overlapping_track_groups(
            axes[crossing], beds[crossing], covered
        ):
            design = design_for(group[0])
            if design is not None:
                reach = (
                    design.track.sleeper_length_m + design.track.gauge_m
                ) / 2 + RAIL_HEAD_WIDTH_M
                yield group, outline, design.track, reach
    if rejected:
        for group, outline in _overlapping_track_groups(axes, beds, beds):
            if rejected.isdisjoint(group):
                continue
            design = design_for(group[0])
            if design is not None:
                yield group, outline, design.track, design.track.sleeper_length_m


def _parallel_approaches(axes, fitted, height, tunnels, overpasses):
    maximum = 0.0
    end_heights = (
        {} if any(getattr(cover, "at_grade", False) for cover in overpasses) else None
    )
    for axis in axes:
        if axis in fitted:
            bed = fitted[axis][0].surface.mesh
        else:
            layout = route_sections(axis, BALLAST_WIDTH)
            if layout is None:
                return None
            bed = _independent_ballast(layout, height, tunnels, overpasses)
            if bed is None:
                return None
        prior = height(bed.vertices[:, :2]) + BALLAST_DEPTH
        maximum = max(maximum, float(abs(bed.vertices[:, 2] - prior).max()))
        if end_heights is not None:
            end_heights[axis.coords[0]], end_heights[axis.coords[-1]] = bed.vertices[
                [0, -1], 2
            ]
    return maximum, end_heights


def _cropped_switch_ends(group, arms, crop, terminals):
    if len(group) != 2 or not len(arms):
        return None
    rim = crop.boundary
    for a in (group[0].coords[0], group[0].coords[-1]):
        if a in terminals or not rim.dwithin(
            shapely.Point(a), RAIL_CONTACT_TOLERANCE_M
        ):
            continue
        for b in (group[1].coords[0], group[1].coords[-1]):
            if b in terminals or np.linalg.norm(np.subtract(a, b)) >= BALLAST_WIDTH:
                continue
            if not rim.dwithin(shapely.Point(b), RAIL_CONTACT_TOLERANCE_M):
                continue
            matches = arms.query(shapely.Point(a), "dwithin", RAIL_CONTACT_TOLERANCE_M)
            for index in matches:
                arm = arms.geometries[index]
                other = arms.geometries[index ^ 1]
                if not other.dwithin(shapely.Point(b), RAIL_CONTACT_TOLERANCE_M):
                    continue
                stem = common_switch_stem(arm, other)
                if stem and crop.disjoint(arm.interpolate(stem)):
                    return a, b
    return None


def _fit_parallel_tracks(
    candidates,
    fitted,
    rejected,
    blocked,
    occupied,
    height,
    tunnels,
    overpasses,
    tunnel_leads,
    design_for,
    network,
    extent,
    terminals,
):
    found = []
    arms = shapely.STRtree(
        [
            axis
            for turn in (network.turnouts if network else ())
            for axis in (turn.main, turn.branch)
        ]
    )
    crop = extent.buffer(-BALLAST_WIDTH / 2)
    # A covered station can share ballast while its approach still anchors switches.
    surface_joints = station_surface_joints(overpasses)
    for group, outline, recipe, separation in _parallel_track_groups(
        candidates, rejected, overpasses, design_for
    ):
        if not all(
            (design := design_for(axis)) is not None and design.track == recipe
            for axis in group
        ):
            continue
        left, right = shapely.STRtree(group).query(
            group, "dwithin", separation + RAIL_CONTACT_TOLERANCE_M
        )
        shared = None
        if np.any(left != right):
            shared = _cropped_switch_ends(group, arms, crop, terminals)
            if (
                shared is None
                or group[0].distance(group[1])
                <= recipe.gauge_m + 2 * RAIL_HEAD_WIDTH_M + FLANGEWAY_WIDTH_M
            ):
                continue
        axes = tuple(group)
        replaced = {axis: fitted[axis][0].footprint for axis in axes if axis in fitted}
        other_beds = polygonal_area(
            occupied.difference(
                shapely.union_all(tuple(replaced.values())), grid_size=1e-6
            )
        )
        if outline.intersection(blocked).area > 1e-6:
            continue
        if outline.intersection(other_beds).area > 1e-6:
            clearance = recipe.sleeper_length_m / 2 + RAIL_CONTACT_TOLERANCE_M
            if shapely.dwithin(group, other_beds, clearance).any():
                continue
            outline = outline.difference(
                other_beds.buffer(RAIL_CONTACT_TOLERANCE_M), grid_size=1e-6
            )
            if outline.geom_type != "Polygon":
                continue
        if any(
            overlaps_tunnel_lead(
                axis.buffer(1e-6), tunnel_leads, surface_joints=surface_joints
            )
            for axis in axes
        ):
            continue
        below = tuple(
            t for t in tunnels if outline.intersects(t.footprint.difference(t.openings))
        )
        overhead = tuple(d for d in overpasses if outline.intersects(d.footprint))
        approaches = _parallel_approaches(axes, fitted, height, below, overhead)
        if approaches is None:
            continue
        adjustment, end_heights = approaches
        if shared is not None:
            if end_heights is None:
                end_heights = dict(
                    zip(shared, height(np.asarray(shared)) + BALLAST_DEPTH, strict=True)
                )
            a, b = shared
            end_heights[a] = end_heights[b] = (end_heights[a] + end_heights[b]) / 2
        bed = fit_rail_bed(
            outline,
            TrackLayout(axes, ()),
            axes,
            height,
            below,
            overhead,
            approach_adjustment_m=adjustment,
            end_heights=end_heights,
            recipe=recipe,
        )
        if bed is not None:
            found.append(bed.product())
            occupied = polygonal_area(other_beds.union(outline, grid_size=1e-6))
            rejected.difference_update(axes)
            for axis in replaced:
                del fitted[axis]
    return found, occupied


def surface_rail_blockers(blocked, overpasses):
    obstacles = (
        *blocked,
        *(
            deck.footprint.difference(deck.lower_routes, grid_size=1e-6)
            for deck in overpasses
        ),
        *(column for deck in overpasses for _, column in viaduct_columns(deck)),
    )
    areas = [area for obstacle in obstacles for area in polygons(obstacle)]
    return shapely.union_all(areas) if areas else shapely.Polygon()


def plan_surface_rail(
    features,
    extent,
    height,
    *,
    blocked,
    tunnels=(),
    decks=(),
    routes=None,
    courses=(),
    graph=None,
    platforms=None,
    overpasses=(),
    project=None,
    bridge_graph=None,
    reserved_deck_tracks=(),
    deck_approaches=None,
    reserved_beds=(),
    design_for=default_rail_design,
):
    fit = partial(
        _fit_tracks,
        features,
        extent,
        height,
        blocked=blocked,
        tunnels=tunnels,
        decks=decks,
        graph=graph,
        platforms=platforms,
        overpasses=overpasses,
        project=project,
        bridge_graph=bridge_graph,
        reserved_deck_tracks=reserved_deck_tracks,
        deck_approaches=deck_approaches,
        reserved_beds=reserved_beds,
        design_for=design_for,
    )
    baseline = fit(routes, courses)
    if (
        decks
        or tunnels
        or not courses
        or graph is None
        or routes is None
        or platforms is None
        or platforms.is_empty
    ):
        return baseline

    def switches(products):
        return {
            frozenset(t.members)
            for f, _ in products
            if f.layout
            for t in f.layout.turnouts
        }

    fitted = switches(baseline)
    for loop in station_loops(courses, routes, extent, platforms, design_for, fitted):
        candidate = fit(loop.routes, loop.courses, loop)
        if fitted < switches(candidate) and loop.supported_by(candidate):
            return candidate
    return baseline


def _fit_tracks(
    features,
    extent,
    height,
    routes,
    courses,
    loop=None,
    *,
    blocked,
    tunnels,
    decks,
    graph,
    platforms,
    overpasses,
    project,
    bridge_graph,
    reserved_deck_tracks,
    deck_approaches,
    reserved_beds,
    design_for,
):
    tunnel_leads = rail_tunnel_leads(courses, graph)
    modes = terminal_modes_for(courses) if decks and courses else None

    def align(axes):
        layout = TrackLayout(tuple(line for line in axes if not line.is_empty), ())
        return align_deck_terminals(layout, decks, modes)

    initial_alignment = None
    direct = frozenset()
    if modes and routes is not None:
        # A deck without a ramp can meet a tangent, grade-constrained ground track.
        initial_alignment = align(routes)
        reserved = {track.coords[end] for track, end in reserved_deck_tracks}
        reserved.update(lead.coords[-1] for lead in tunnel_leads.geometries)
        direct = initial_alignment[1] - reserved
    lines = surface_rail_axes(
        features,
        extent,
        decks,
        routes,
        overpasses=overpasses,
        platforms=platforms,
        tunnel_leads=tunnel_leads,
        direct_terminals=direct,
    )
    deck_junctions = bool(decks and courses and graph is not None)
    if not len(lines) and not deck_junctions:
        return ()
    blocked = surface_rail_blockers(blocked, overpasses)
    half = BALLAST_WIDTH / 2
    allowed = extent.buffer(-half).difference(blocked.buffer(half))
    platforms = shapely.Polygon() if platforms is None else platforms
    centre_space = allowed
    sleeper_clearance = RailRecipe().sleeper_length_m / 2 + SLEEPER_MARGIN_M
    if not platforms.is_empty:
        centre_space = allowed.difference(platforms.buffer(sleeper_clearance))
        shapely.prepare(platforms)
    beds = polygonal_area(shapely.union_all(reserved_beds))
    if not beds.is_empty:
        centre_space = centre_space.difference(
            beds.buffer(RailRecipe().sleeper_length_m / 2 + RAIL_CONTACT_TOLERANCE_M)
        )
    terminals_by_point = {}
    if modes:
        if initial_alignment is not None and lines is routes:
            aligned, terminals = initial_alignment
        else:
            aligned, terminals = align(lines)
        lines = aligned.ordinary
        centre_space = rail_terminal_clearance(
            lines, centre_space, blocked.union(platforms).union(beds), extent, terminals
        )
        terminals_by_point = {
            track.coords[end]: RailTerminal(
                float(deck.height(track.coords[end])) + BALLAST_DEPTH
            )
            for deck in decks
            for track in deck.tracks
            for end in (0, -1)
            if track.coords[end] in terminals
            and (track, end) not in reserved_deck_tracks
        }
    if deck_approaches:
        lines, contacts = approach_contacts(lines, deck_approaches)
        if contacts:
            centre_space = rail_terminal_clearance(
                lines,
                centre_space,
                blocked.union(platforms).union(beds),
                extent,
                contacts,
            )
            terminals_by_point.update(contacts)
    terrain = height
    height = deck_approach_height(height, lines, terminals_by_point)
    candidates = _station_candidates(lines, centre_space)
    found = []
    network = None
    inferred = None
    occupied = beds
    if len(candidates) > 1 and tunnels and courses and not decks:
        inferred = tuple(inferred_turnouts(courses, course_ends(courses), design_for))
        shared_blocked = blocked.union(shapely.union_all((beds, platforms)))
        shared_allowed, shared_candidates = allowed, candidates
        if not (platforms.is_empty and beds.is_empty):
            shared_allowed = extent.buffer(-half).difference(
                shared_blocked.buffer(half)
            )
            shared_candidates = _parts_in_clearance(lines, shared_allowed)
        found.extend(
            shared_tunnel_rails(
                shared_candidates,
                courses,
                shared_allowed,
                shared_blocked,
                tunnels,
                height,
                overpasses=overpasses,
                inferred=inferred,
            )
        )
        occupied = shapely.union_all([beds, *(f.footprint for f, _ in found)])
    if courses and graph is not None and (len(candidates) > 1 or deck_junctions):
        rail_blockers = polygonal_area(blocked.union(platforms))
        if decks and project is not None and graph.deck_rail_geometry is not None:
            alternate = replace(graph, rail_geometry=graph.deck_rail_geometry)

            @cache
            def joint_layout():
                context = alternate if bridge_graph is None else bridge_graph()
                return bridge_track_layout(context, project, ALIGNMENT_ALLOWANCE_M)

            found.extend(
                ground_junction_rails(
                    tuple(surface_rail_courses(alternate, project)),
                    alternate,
                    centre_space,
                    rail_blockers,
                    height,
                    tunnels,
                    overpasses,
                    occupied,
                    extent=extent,
                    decks=decks,
                    deck_crossings_only=True,
                    reserved_deck_tracks=reserved_deck_tracks,
                    joint_deck_layout=joint_layout,
                )
            )
            occupied = shapely.union_all([beds, *(f.footprint for f, _ in found)])

        def fit_junctions(selected, layout, designed=()):
            return ground_junction_rails(
                selected,
                graph,
                centre_space,
                rail_blockers,
                height,
                tunnels,
                overpasses,
                occupied,
                decks=decks,
                deck_contact_required=len(candidates) <= 1,
                extent=extent,
                network=layout,
                designed_turnouts=designed,
            )

        if loop is not None:
            found.extend(fit_junctions(courses, loop.layout, (loop.node,)))
            if not found:
                return ()
            occupied = shapely.union_all([beds, *(f.footprint for f, _ in found)])
        plans = (
            ()
            if decks or tunnels
            else yard_plans(
                courses, lines, graph, rail_blockers.union(beds), design_for
            )
        )
        # The bed fit checks overhead clearance at the actual intersection.
        for yard in plans:
            required = yard.turnout_members_in(extent.buffer(-half))
            if not required:
                continue
            yard_layout = track_layout(
                yard.courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths
            )
            yard_beds = fit_junctions(yard.courses, yard_layout, yard.turnouts)
            fitted_turnouts = {
                frozenset(turnout.members)
                for formation, _ in yard_beds
                if formation.layout is not None
                for turnout in formation.layout.turnouts
            }
            if required <= fitted_turnouts:
                courses, network = yard.courses, yard_layout
                candidates = _station_candidates(yard.lines, centre_space)
                found.extend(yard_beds)
                break
        if network is None:
            network = track_layout(
                courses, ALIGNMENT_ALLOWANCE_M, paths=graph.rail_paths
            )
            found.extend(fit_junctions(courses, network))
        occupied = shapely.union_all([beds, *(f.footprint for f, _ in found)])
    approaches = candidates
    if network is not None:
        if inferred is None:
            inferred = tuple(
                inferred_turnouts(courses, course_ends(courses), design_for)
            )
        candidates = reserve_stock_tracks(candidates, inferred, occupied)
    for products, claimed in paired_turnouts(
        courses,
        candidates,
        decks,
        terminals_by_point,
        extent,
        (blocked, platforms, occupied),
        terrain,
        tunnels,
        overpasses,
        design_for,
    ):
        found.extend(products)
        occupied = shapely.union_all([occupied, *(f.footprint for f, _ in products)])
        candidates = [line for line in candidates if line not in claimed]
    candidates = _ease_parallel_bends(candidates, centre_space, design_for)
    fitted, rejected, occupied = _fit_independent_tracks(
        candidates,
        blocked,
        occupied,
        height,
        tunnels,
        platforms,
        overpasses,
        terminals_by_point=terminals_by_point,
        design_for=design_for,
    )
    if len(candidates) > 1 and (overpasses or rejected):
        retry = set(rejected)
        parallels, occupied = _fit_parallel_tracks(
            _fixed_tracks(candidates, courses, network),
            fitted,
            retry,
            blocked.union(platforms),
            occupied,
            height,
            tunnels,
            overpasses,
            tunnel_leads,
            design_for,
            network,
            extent,
            terminals_by_point,
        )
        rejected = [axis for axis in rejected if axis in retry]
        found.extend(parallels)
    found.extend(fitted.values())
    if rejected:
        shoulders, rejected, occupied = _fit_independent_tracks(
            sorted(rejected, key=_track_priority),
            blocked,
            occupied,
            height,
            tunnels,
            platforms,
            overpasses,
            trim_shoulders=True,
            terminals_by_point=terminals_by_point,
            design_for=design_for,
        )
        found.extend(shoulders.values())
    if rejected:
        other_beds = (
            occupied if beds.is_empty else occupied.difference(beds, grid_size=1e-6)
        )
        keep = centre_space.difference(other_beds.buffer(half))
        rounded = _rounded_track_parts(rejected, keep, design_for)
        if rounded:
            fitted_bends, _, occupied = _fit_independent_tracks(
                sorted(rounded, key=_track_priority),
                blocked,
                occupied,
                height,
                tunnels,
                platforms,
                overpasses,
                spread_miters=True,
                terminals_by_point=terminals_by_point,
                design_for=rounded.get,
            )
            found.extend(fitted_bends.values())
            bends = shapely.union_all(
                [formation.footprint for formation, _ in fitted_bends.values()]
            )
            keep = keep.difference(bends.buffer(half))
            centre_space = centre_space.difference(bends.buffer(half))
        narrow = centre_space.difference(other_beds.buffer(sleeper_clearance))
        parts = []
        for line in _parts_in_clearance(rejected, narrow):
            full = _parts_in_clearance((line,), keep)
            if line.length - sum(part.length for part in full) >= BALLAST_WIDTH:
                parts.append(line)
            else:
                parts.extend(full)
        sweep = deck_car_clearance(parts, fitted, decks)
        if not sweep.is_empty:
            parts = _track_parts(shapely.difference(parts, sweep.buffer(half)))
        recovered, _, _ = _fit_independent_tracks(
            _recovery_order(_recoverable_tracks(parts, approaches), network, extent),
            blocked,
            occupied,
            height,
            tunnels,
            platforms,
            overpasses,
            spread_miters=True,
            trim_shoulders=True,
            terminals_by_point=terminals_by_point,
            design_for=design_for,
        )
        found.extend(recovered.values())
    if not found or network is None:
        return found
    reserved = polygonal_area(shapely.union_all([blocked, beds, platforms]))
    if network.diamonds:
        seat_ground_diamonds(
            found,
            network.diamonds,
            extent,
            height,
            reserved,
            tunnels,
            overpasses,
            design_for,
            courses=courses,
        )
    connect_turnout_routes(
        found,
        network.turnouts,
        courses,
        extent,
        height,
        reserved,
        tunnels,
        overpasses,
        tunnel_leads,
        design_for,
        inferred=inferred,
    )
    if not decks and not tunnels:
        fit_siding_ladders(
            found,
            siding_ladders(courses, graph, reserved, design_for, extent),
            extent,
            height,
            reserved,
            overpasses,
        )
    return found
