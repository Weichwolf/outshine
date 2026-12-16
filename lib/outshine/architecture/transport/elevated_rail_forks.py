"""Connect elevated railway tracks to their mapped ground forks."""

from dataclasses import replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.route_sections import PROFILE_SPACING_M
from outshine.terrain.ground_surface import indexed_surface_elevations

from .rail_approaches import RAIL_CONTACT_TOLERANCE_M
from .rail_bridge_forks import (
    bridge_fork_mouths,
    matches_fork_legs,
    seat_rail_bridge_fork,
)
from .rail_deck_routes import deck_turnout_courses
from .rail_hardware import rail_foot_reach
from .rail_parameters import BALLAST_WIDTH, MAXIMUM_RAIL_GRADE
from .rail_turnouts import ALIGNMENT_ALLOWANCE_M, TURN_CHORD_ERROR_M
from .tram_rails import RAIL_HEAD_WIDTH_M


def _coincident_deck_tracks(deck, track, approaches, mouths):
    band = track.buffer(ALIGNMENT_ALLOWANCE_M)
    recipe = deck.track_recipe(track)
    return tuple(
        other
        for other in deck.tracks
        if other != track
        and deck.track_recipe(other) == recipe
        and not track.boundary.intersection(other.boundary).is_empty
        and band.covers(other)
        and all((other, end) not in approaches for end in (0, -1))
        and all(
            (level, end) not in mouths
            for level, _ in deck.layer_footprints
            for end in (other.coords[0], other.coords[-1])
        )
    )


def connect_elevated_rail_forks(
    source,
    decks,
    approaches,
    courses,
    graph,
    extent,
    blocked,
    height,
    tunnels,
    overpasses,
    *,
    check_ground=False,
):
    mouths = bridge_fork_mouths(source, graph)
    if not mouths:
        return ()
    occupied = shapely.union_all([blocked, *(deck.footprint for deck in decks)])
    reach = BALLAST_WIDTH + PROFILE_SPACING_M
    found = []
    for deck in decks:
        if deck.mode != "rail":
            continue
        other_decks = shapely.union_all(
            [other.footprint for other in decks if other is not deck]
        )
        for track in deck.tracks:
            if track.length <= 2 * reach:
                continue
            recipe = deck.track_recipe(track)
            for end, axis in ((-1, track), (0, track.reverse())):
                if (track, end) in approaches:
                    continue
                tip = shapely.Point(axis.coords[-1])
                options = [
                    mouths[level, tip.coords[0]]
                    for level, area in deck.layer_footprints
                    if (level, tip.coords[0]) in mouths
                    and area.dwithin(tip, RAIL_CONTACT_TOLERANCE_M)
                ]
                if len(options) != 1:
                    continue
                (fork,) = options
                if not matches_fork_legs(fork, courses, source, recipe):
                    continue
                aliases = _coincident_deck_tracks(deck, track, approaches, mouths)
                stem = substring(axis, axis.length - reach, axis.length)
                owned = {
                    line
                    for planned in found
                    if planned.deck is deck
                    for _, line in planned.formation.deck_hardware
                }
                alternatives = [
                    (crossover, attached)
                    for crossover in deck.turnouts
                    if crossover.track != track
                    and crossover.track not in owned
                    and crossover.track not in aliases
                    and all((crossover.track, end) not in approaches for end in (0, -1))
                    and (
                        attached := deck_turnout_courses(
                            courses, graph.portals, crossover.turnout
                        )
                    )
                    is not None
                ]
                alternatives.append((None, courses))
                for crossover, attached in alternatives:
                    reserved = {track, *aliases}
                    if crossover is not None:
                        reserved.add(crossover.track)
                    protected = shapely.union_all(
                        [
                            other_decks,
                            *(
                                line.buffer(
                                    deck.track_recipe(line).sleeper_length_m / 2
                                    if crossover is None
                                    else rail_foot_reach(
                                        deck.track_recipe(line).gauge_m
                                    ),
                                    cap_style="flat",
                                    join_style="mitre",
                                )
                                for line in deck.tracks
                                if line not in reserved
                            ),
                        ]
                    )
                    product = seat_rail_bridge_fork(
                        source,
                        deck,
                        track,
                        stem,
                        fork,
                        attached,
                        graph,
                        extent,
                        occupied,
                        height,
                        tunnels,
                        overpasses,
                        support=deck.footprint,
                        protected=protected,
                        recover_group=True,
                        crossover=crossover,
                        check_ground=check_ground,
                    )
                    if product is not None:
                        break
                if product is not None:
                    if aliases:
                        formation = replace(
                            product.formation,
                            deck_hardware=(
                                *product.formation.deck_hardware,
                                *((id(deck), a) for a in aliases),
                            ),
                        )
                        product = replace(product, formation=formation, aliases=aliases)
                    found.append(product)
                    occupied = occupied.union(product.land_bed, grid_size=1e-6)
    return tuple(found)


def _rail_head_sampler(beds):
    meshes = MeshBuffers()
    for _, products in beds:
        for material, points, faces in products:
            if material == "rail head":
                meshes.add(material, points, faces)
    return (
        indexed_surface_elevations(meshes["rail head"])
        if "rail head" in meshes
        else None
    )


def _head_points(xy, direction, gauge):
    lateral = direction[:, ::-1] * [-1, 1] / np.linalg.norm(direction, axis=1)[:, None]
    return xy[:, None, :] + lateral[:, None, :] * (
        np.array([-1, 1])[None, :, None] * (gauge + RAIL_HEAD_WIDTH_M) / 2
    )


def _heads_on_axis(axis, stations, step, gauge):
    xy, behind, ahead = (
        shapely.get_coordinates(
            shapely.line_interpolate_point(axis, np.clip(at, 0, axis.length))
        )
        for at in (stations, stations - step, stations + step)
    )
    return _head_points(xy, ahead - behind, gauge)


def _aligned_heads(index, samples, gauge, after, margin):
    points = shapely.points(samples)
    tolerance = ALIGNMENT_ALLOWANCE_M + TURN_CHORD_ERROR_M + RAIL_CONTACT_TOLERANCE_M
    for j in index.query(points[len(points) // 2], "dwithin", tolerance):
        candidate = index.geometries[j]
        if not shapely.dwithin(candidate, points, tolerance).all():
            continue
        mapped = shapely.line_locate_point(candidate, points)
        delta = np.diff(mapped)
        if not ((delta > margin).all() or (delta < -margin).all()):
            continue
        projected = shapely.get_coordinates(
            shapely.line_interpolate_point(candidate, mapped)
        )
        forward = np.diff(samples, axis=0)
        carried = np.diff(projected, axis=0)
        along = np.einsum("ij,ij->i", forward, carried)
        if np.any(
            along
            < 0.95 * np.linalg.norm(forward, axis=1) * np.linalg.norm(carried, axis=1)
        ):
            continue
        heads = _heads_on_axis(candidate, mapped, margin, gauge)
        z = after(heads.reshape(-1, 2)).reshape(-1, 2)
        if np.isfinite(z).all():
            yield z


def _sample_intervals(mask):
    return np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2)


def _continuous_rail_samples(
    axis, gauge, before, after, rebuilt, running, *, gaps=None
):
    margin = min(RAIL_CONTACT_TOLERANCE_M, axis.length / 4)
    count = max(2, int(np.ceil(axis.length / RAIL_HEAD_WIDTH_M)) + 1)
    stations = np.linspace(margin, axis.length - margin, count)
    xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
    heads = _heads_on_axis(axis, stations, margin, gauge)
    old = before(heads.reshape(-1, 2)).reshape(count, 2)
    new = after(heads.reshape(-1, 2)).reshape(count, 2)
    covered = np.isfinite(old).all(axis=1)
    inside = shapely.intersects_xy(rebuilt, *xy.T)
    missing = covered & ~np.isfinite(new).all(axis=1)
    if missing.any() and len(running.geometries):
        for first, stop in _sample_intervals(missing):
            if not inside[first:stop].all():
                continue
            test = slice(max(0, first - 1), min(count, stop + 1))
            options = list(_aligned_heads(running, xy[test], gauge, after, margin))
            if len(options) != 1:
                continue
            new[first:stop] = options[0][first - test.start : stop - test.start]
            missing[first:stop] = False
    if missing.any():
        if gaps is not None:
            gaps.extend(
                substring(
                    axis, stations[max(0, first - 1)], stations[min(count - 1, stop)]
                )
                for first, stop in _sample_intervals(missing & inside)
            )
        return False
    adjacent = np.flatnonzero(covered[:-1] & covered[1:] & ~(inside[:-1] & inside[1:]))
    rise = (
        MAXIMUM_RAIL_GRADE * np.diff(stations)[adjacent] + 8 * RAIL_CONTACT_TOLERANCE_M
    )
    old_grade = np.abs((old[adjacent + 1] - old[adjacent]).mean(axis=1))
    new_grade = np.abs((new[adjacent + 1] - new[adjacent]).mean(axis=1))
    return bool(np.all(new_grade[old_grade <= rise] <= rise[old_grade <= rise]))


def preserves_ground_rail_routes(fork, previous, proposed, *, gaps=None):
    influence = shapely.union_all(
        [fork.land_bed, *(formation.footprint for formation, _ in fork.retained_ground)]
    ).buffer(BALLAST_WIDTH)
    rebuilt = fork.land_bed.union(fork.deck_bed)
    shapely.prepare(rebuilt)
    affected = tuple(
        (f, products) for f, products in previous if f.footprint.intersects(influence)
    )
    before = _rail_head_sampler(affected)
    if before is None:
        return True
    scope = shapely.union_all([influence, *(f.footprint for f, _ in affected)])
    after = _rail_head_sampler(
        fits for fits in proposed if fits[0].footprint.intersects(scope)
    )
    if after is None:
        return False
    active = tuple(dict.fromkeys(map(shapely.normalize, fork.formation.running_axes)))
    merged = shapely.line_merge(shapely.MultiLineString(active))
    running = shapely.STRtree(shapely.get_parts(merged))
    checks = (
        _continuous_rail_samples(
            axis, formation.gauge_m, before, after, rebuilt, running, gaps=gaps
        )
        for formation, _ in affected
        for axis in (
            formation.running_axes or (shapely.LineString(formation.centreline),)
        )
    )
    return all(checks if gaps is None else list(checks))
