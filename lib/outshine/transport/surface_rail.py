"""Fit mapped surface rail to a continuous formation above any covered road."""

from types import SimpleNamespace

import numpy as np
import shapely
from scipy.optimize import linprog
from scipy.sparse import coo_matrix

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
    RailFormation,
    rail_neighbors,
)
from outshine.transport.rail_ballast import (
    overpass_ballast_limits,
    tunnel_roof_contacts,
)
from outshine.transport.rail_hardware import (
    RailRecipe,
    bake_rail_sleepers,
    build_rail_hardware,
)
from outshine.transport.shared_rail import ground_diamond_rails, shared_tunnel_rails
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


def _fit_formation(layout, height, tunnels, platform, overpasses):
    station, sections, cells, footprint = layout
    centre = sections.mean(axis=1)
    floor = profile_floor(cells, tunnels)
    mesh = fit_ballast(
        station, sections, height(centre) + BALLAST_DEPTH, floor, overpasses
    )
    if mesh is None:
        return None
    hardware, _ = build_rail_hardware(centre, 0.0)
    if hardware is None:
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
):
    rejected, fitted = [], []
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
        if footprint.intersection(occupied).area > 1e-6:
            rejected.append(line)
            continue
        overhead = tuple(
            deck for deck in overpasses if deck.footprint.intersects(footprint)
        )
        product = _fit_formation(
            (*layout[:-1], footprint), height, tunnels, contact, overhead
        )
        if product is not None:
            fitted.append(product)
            occupied = occupied.union(footprint, grid_size=1e-6)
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
):
    lines = _surface_lines(features, extent, decks, routes)
    if not len(lines):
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
    if len(candidates) > 1 and courses and graph is not None:
        found.extend(
            ground_diamond_rails(
                courses,
                graph,
                centre_space,
                blocked.union(platforms),
                height,
                tunnels,
                overpasses,
                occupied,
            )
        )
        occupied = shapely.union_all([formation.footprint for formation, _ in found])
    fitted, rejected, occupied = _fit_independent_tracks(
        candidates, blocked, occupied, height, tunnels, platforms, overpasses
    )
    found.extend(fitted)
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
        found.extend(recovered)
    return found
