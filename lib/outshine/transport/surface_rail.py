"""Fit mapped surface rail to a continuous formation above any covered road."""

from dataclasses import replace
from functools import cache
from types import SimpleNamespace

import numpy as np
import shapely
from scipy.optimize import linprog
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler
from outshine.transport.bridge_passages import route_sections
from outshine.transport.elevated_rail import BALLAST_DEPTH, BALLAST_WIDTH
from outshine.transport.passage_pavement import (
    PavementProfile,
    profile_triangles,
    triangle_weights,
)
from outshine.transport.rail_approaches import (
    MAXIMUM_GRADE_CHANGE,
    MAXIMUM_RAIL_GRADE,
    RAIL_CONTACT_TOLERANCE_M,
    RailFormation,
    rail_neighbors,
)
from outshine.transport.rail_ballast import (
    overpass_ballast_limits,
    tunnel_roof_contacts,
)
from outshine.transport.rail_deck_routes import bridge_track_layout
from outshine.transport.rail_hardware import (
    RailRecipe,
    bake_rail_sleepers,
    build_rail_hardware,
)
from outshine.transport.rail_routes import surface_rail_courses
from outshine.transport.rail_turnouts import ALIGNMENT_ALLOWANCE_M, TrackLayout
from outshine.transport.shared_rail import (
    fit_rail_bed,
    ground_junction_rails,
    overlaps_tunnel_lead,
    rail_tunnel_leads,
    shared_tunnel_rails,
)
from outshine.transport.tram_rails import RAIL_HEAD_WIDTH_M
from outshine.transport.viaducts import viaduct_columns

PLATFORM_SLEEPER_MARGIN_M = 0.10


def profile_floor(cells, tunnels):
    floor = np.full(len(cells), -np.inf)
    cells_index = shapely.STRtree(cells)
    for tunnel in tunnels:
        cell, _, bounds = tunnel_roof_contacts(tunnel, cells_index)
        np.maximum.at(floor, cell, bounds)
    return np.maximum(np.r_[-np.inf, floor], np.r_[floor, -np.inf])


def fit_ballast(station, sections, prior, floor, overpasses=()):
    count = len(station)
    index = np.arange(count)
    edges = np.c_[index[:-1], index[1:]]
    steps = np.diff(station)
    target = np.c_[index, index + count]
    xyz = sections.reshape(-1, 2)
    faces = profile_triangles(count, width=2)
    pavement = PavementProfile(
        xyz, faces, np.repeat(index, 2), np.zeros(len(xyz)), prior
    )
    guides = SimpleNamespace(sections=sections)
    panels, gains, _ = pavement.longitudinal_grade_terms(guides)
    grade = gains[:, None] * [-1, 1]
    curvature = np.c_[1 / steps[:-1], -1 / steps[:-1] - 1 / steps[1:], 1 / steps[1:]]
    batches = [
        (target, np.tile([1, -1], (count, 1)), prior),
        (target, np.tile([-1, -1], (count, 1)), -prior),
        (edges[panels], grade, np.full(len(panels), MAXIMUM_RAIL_GRADE)),
        (edges[panels], -grade, np.full(len(panels), MAXIMUM_RAIL_GRADE)),
        (
            np.c_[index[:-2], index[1:-1], index[2:]],
            curvature,
            MAXIMUM_GRADE_CHANGE * (steps[:-1] + steps[1:]) / 2,
        ),
        (
            np.c_[index[:-2], index[1:-1], index[2:]],
            -curvature,
            MAXIMUM_GRADE_CHANGE * (steps[:-1] + steps[1:]) / 2,
        ),
    ]
    limits = [(float(z) if np.isfinite(z) else None, None) for z in floor]
    if overpasses:
        triangles = xyz[faces]
        surface = shapely.STRtree(shapely.polygons(triangles))
        for face, xy, ceiling in overpass_ballast_limits(overpasses, surface):
            batches.append(
                (faces[face] // 2, triangle_weights(triangles[face], xy), ceiling)
            )
        if any(floor[i] > prior[i] for i in (0, -1)):
            return None
        limits[0] = (prior[0], prior[0])
        limits[-1] = (prior[-1], prior[-1])
    limits.extend([(0, None)] * count)
    rows, columns, data, rhs = [], [], [], []
    offset = 0
    for indices, weights, bounds in batches:
        rows.append(np.repeat(offset + np.arange(len(indices)), indices.shape[1]))
        columns.append(indices.ravel())
        data.append(weights.ravel())
        rhs.append(bounds)
        offset += len(bounds)
    matrix = coo_matrix(
        (np.concatenate(data), (np.concatenate(rows), np.concatenate(columns))),
        shape=(offset, 2 * count),
    ).tocsr()
    fit = linprog(
        np.r_[np.zeros(count), np.ones(count)],
        A_ub=matrix,
        b_ub=np.concatenate(rhs),
        bounds=limits,
        method="highs",
        options={"time_limit": 2.0},
    )
    if not fit.success:
        return None
    return Mesh(np.c_[xyz, np.repeat(fit.x[:count], 2)], faces[:, ::-1])


def _surface_lines(features, extent, decks, routes):
    if routes is not None and not decks:
        return routes
    ports, index = rail_neighbors(features)
    claimed = {
        shapely.normalize(line)
        for deck in decks
        for track in deck.tracks
        for port in (track.coords[0], track.coords[-1])
        for line in ports.get(port, ())
    }
    if routes is not None:
        if not claimed:
            return routes
        reserve = shapely.union_all(list(claimed)).buffer(1e-4)
        return tuple(shapely.get_parts(shapely.difference(routes, reserve)))
    lines = [
        index.geometries[i]
        for i in index.query(extent, "intersects")
        if index.geometries[i] not in claimed
    ]
    return shapely.get_parts(shapely.line_merge(shapely.MultiLineString(lines)))


def _independent_ballast(layout, height, tunnels, overpasses):
    station, sections, cells, _ = layout
    centre = sections.mean(axis=1)
    prior = height(centre) + BALLAST_DEPTH
    if not np.isfinite(prior).all():
        return None
    return fit_ballast(
        station,
        sections,
        prior,
        profile_floor(cells, tunnels),
        overpasses,
    )


def _fit_formation(
    layout, height, tunnels, platform, overpasses, *, verify_footprint=False
):
    _, sections, _, footprint = layout
    centre = sections.mean(axis=1)
    hardware, _ = build_rail_hardware(centre, 0.0)
    if hardware is None:
        return None
    if (
        verify_footprint
        and not shapely.covers(
            footprint.buffer(RAIL_CONTACT_TOLERANCE_M), hardware.footprints
        ).all()
    ):
        return None
    mesh = _independent_ballast(layout, height, tunnels, overpasses)
    if mesh is None:
        return None
    formation = RailFormation(
        footprint,
        centre,
        SurfaceSampler(mesh, xy_tolerance_m=3e-6, height_tolerance_m=4e-6),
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
    spread_miters=False,
    trim_shoulders=False,
):
    rejected, fitted = [], {}
    for line in sorted(candidates, key=lambda part: (-part.length, part.wkb)):
        layout = route_sections(line, BALLAST_WIDTH, spread_miters=spread_miters)
        if layout is None:
            continue
        footprint = layout[-1]
        if footprint.intersection(blocked).area > 1e-6:
            continue
        contact = None
        if platforms.intersects(footprint):
            contact = platforms.intersection(footprint)
            footprint = footprint.difference(contact, grid_size=1e-6)
            if footprint.geom_type != "Polygon" or not footprint.buffer(2e-6).covers(
                line
            ):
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
            verify_footprint=overlap,
        )
        if product is not None:
            fitted[line] = product
            occupied = occupied.union(footprint, grid_size=1e-6)
        elif trim_shoulders:
            rejected.append(line)
        elif overhead:
            obstruction = shapely.union_all([deck.footprint for deck in overhead])
            rejected.extend(
                _track_parts(line.difference(obstruction.buffer(BALLAST_WIDTH / 2)))
            )
    return fitted, rejected, occupied


def _track_parts(geometry):
    return [
        part
        for part in shapely.get_parts(geometry)
        if part.geom_type == "LineString"
        and part.is_simple
        and part.length >= BALLAST_WIDTH
    ]


def _parts_in_clearance(lines, clearance):
    return _track_parts(shapely.intersection(lines, clearance))


def _parallel_overpass_groups(candidates, overpasses):
    span = shapely.union_all([deck.footprint for deck in overpasses])
    crossing = np.asarray(candidates, dtype=object)[shapely.crosses(candidates, span)]
    if len(crossing) < 2:
        return
    beds = shapely.buffer(
        crossing, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"
    )
    covered = shapely.intersection(beds, span)
    a, b = shapely.STRtree(covered).query(covered, "intersects")
    unique = a < b
    a, b = a[unique], b[unique]
    overlap = shapely.area(shapely.intersection(covered[a], covered[b])) > 1e-6
    a, b = a[overlap], b[overlap]
    if not len(a):
        return
    size = len(crossing)
    joins = coo_matrix((np.ones(len(a)), (a, b)), shape=(size, size))
    _, membership = connected_components(joins, directed=False)
    recipe = RailRecipe()
    head_to_sleeper = (recipe.sleeper_length_m + recipe.gauge_m) / 2 + RAIL_HEAD_WIDTH_M
    for group in np.unique(membership[a]):
        axes = crossing[membership == group]
        left, right = shapely.STRtree(axes).query(axes, "dwithin", head_to_sleeper)
        if np.any(left != right):
            continue
        outline = shapely.union_all(beds[membership == group], grid_size=1e-6)
        if outline.geom_type == "Polygon":
            yield tuple(axes), outline


def _approach_adjustment(axes, fitted, height, tunnels, overpasses):
    maximum = 0.0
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
    return maximum


def _fit_parallel_overpasses(
    candidates, fitted, blocked, occupied, height, tunnels, overpasses, tunnel_leads
):
    found = []
    for axes, outline in _parallel_overpass_groups(candidates, overpasses):
        replaced = {axis: fitted[axis][0].footprint for axis in axes if axis in fitted}
        other_beds = occupied.difference(
            shapely.union_all(tuple(replaced.values())), grid_size=1e-6
        )
        if outline.intersection(blocked).area > 1e-6:
            continue
        if outline.intersection(other_beds).area > 1e-6 or any(
            overlaps_tunnel_lead(axis.buffer(1e-6), tunnel_leads) for axis in axes
        ):
            continue
        below = tuple(
            t for t in tunnels if outline.intersects(t.footprint.difference(t.openings))
        )
        overhead = tuple(d for d in overpasses if outline.intersects(d.footprint))
        adjustment = _approach_adjustment(axes, fitted, height, below, overhead)
        if adjustment is None:
            continue
        bed = fit_rail_bed(
            outline,
            TrackLayout(axes, ()),
            axes,
            height,
            below,
            overhead,
            approach_adjustment_m=adjustment,
        )
        if bed is not None:
            found.append(bed.product())
            occupied = other_beds.union(outline, grid_size=1e-6)
            for axis in replaced:
                del fitted[axis]
    return found, occupied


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
):
    lines = _surface_lines(features, extent, decks, routes)
    deck_junctions = bool(decks and courses and graph is not None)
    if not len(lines) and not deck_junctions:
        return ()
    blocked = shapely.union_all(
        [
            *blocked,
            *(
                deck.footprint.difference(deck.lower_routes, grid_size=1e-6)
                for deck in overpasses
            ),
            *(column for deck in overpasses for _, column in viaduct_columns(deck)),
        ]
    )
    half = BALLAST_WIDTH / 2
    allowed = extent.buffer(-half).difference(blocked.buffer(half))
    platforms = shapely.Polygon() if platforms is None else platforms
    centre_space = allowed
    if not platforms.is_empty:
        sleeper_clearance = (
            RailRecipe().sleeper_length_m / 2 + PLATFORM_SLEEPER_MARGIN_M
        )
        centre_space = allowed.difference(platforms.buffer(sleeper_clearance))
        shapely.prepare(platforms)
    candidates = _parts_in_clearance(lines, centre_space)
    found = []
    occupied = shapely.Polygon()
    if len(candidates) > 1 and tunnels and courses and not decks:
        shared_blocked, shared_allowed, shared_candidates = blocked, allowed, candidates
        if not platforms.is_empty:
            shared_blocked = blocked.union(platforms)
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
            )
        )
        occupied = shapely.union_all([formation.footprint for formation, _ in found])
    if courses and graph is not None and (len(candidates) > 1 or deck_junctions):
        rail_blockers = blocked.union(platforms)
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
            occupied = shapely.union_all(
                [formation.footprint for formation, _ in found]
            )
        found.extend(
            ground_junction_rails(
                courses,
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
            )
        )
        occupied = shapely.union_all([formation.footprint for formation, _ in found])
    fitted, rejected, occupied = _fit_independent_tracks(
        candidates, blocked, occupied, height, tunnels, platforms, overpasses
    )
    if len(candidates) > 1 and overpasses:
        parallels, occupied = _fit_parallel_overpasses(
            candidates,
            fitted,
            blocked.union(platforms),
            occupied,
            height,
            tunnels,
            overpasses,
            rail_tunnel_leads(courses, graph),
        )
        found.extend(parallels)
    found.extend(fitted.values())
    if rejected:
        shoulders, rejected, occupied = _fit_independent_tracks(
            rejected,
            blocked,
            occupied,
            height,
            tunnels,
            platforms,
            overpasses,
            trim_shoulders=True,
        )
        found.extend(shoulders.values())
    if rejected:
        keep = centre_space.difference(occupied.buffer(half))
        parts = _parts_in_clearance(rejected, keep)
        recovered, _, _ = _fit_independent_tracks(
            parts,
            blocked,
            occupied,
            height,
            tunnels,
            platforms,
            overpasses,
            spread_miters=True,
        )
        found.extend(recovered.values())
    return found
