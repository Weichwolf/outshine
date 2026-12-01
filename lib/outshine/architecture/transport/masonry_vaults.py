"""Fit an evidenced masonry bridge to its upper and lower mapped paths."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.construction import element_recipe
from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler

from .bridge_junctions import BridgeJunction
from .bridge_passages import Passage, PassageRoute, route_sections
from .heights import (
    HeightBudget,
    _face_gradients,
    _gradient_matrix,
    _gradient_weights,
    fit_height_adjustment,
    fit_surface_heights,
    surface_bends,
)
from .masonry_balustrade import (
    PLINTH_TOP_M,
    RAIL_BOTTOM_M,
    RAIL_DEPTH_M,
    RAIL_TOP_M,
    MasonryBalustrade,
    masonry_balustrade,
)
from .passage_pavement import MAXIMUM_GRADE, profile_triangles, profile_vertices
from .walk_landings import LANDING_CROSSFALL

CONSTRUCTION_TYPE = "bridge.masonry_arch"
THICKNESS_M = 0.40
WALK_HEADROOM_M = 2.40


@dataclass(frozen=True, slots=True)
class VaultProfile:
    span_m: float
    length_m: float
    crown_m: float
    region: str | None = None
    year: int | None = None
    finishes: tuple[tuple[str, str], ...] = ()
    balustrade: MasonryBalustrade | None = None

    def __post_init__(self):
        measures = (self.span_m, self.length_m, self.crown_m)
        if not np.isfinite(measures).all() or min(measures) <= 0:
            raise ValueError("A masonry vault requires positive finite dimensions")
        for element, finish in self.finishes:
            element_recipe(CONSTRUCTION_TYPE, element, observed=finish)

    def surface(self, element):
        return element_recipe(
            CONSTRUCTION_TYPE,
            element,
            region=self.region,
            year=self.year,
            observed=dict(self.finishes).get(element),
        ).surface


def masonry_vaults_by_way(records):
    profiles = {}
    for key, record in dict(records).items():
        fields = dict(record)
        fields["finishes"] = tuple(fields.get("finishes", {}).items())
        if "balustrade" in fields:
            fields["balustrade"] = MasonryBalustrade(**fields["balustrade"])
        profiles[int(key)] = VaultProfile(**fields)
    if any(key <= 0 for key in profiles):
        raise ValueError("A masonry vault must identify its upper mapped way")
    return profiles


@dataclass(frozen=True, slots=True)
class MasonryVault:
    footprint: shapely.Polygon
    approaches: tuple[Passage, Passage]
    floor: Mesh
    roof: Mesh
    shell: tuple[tuple[str, Mesh], ...]
    landings: tuple[BridgeJunction, ...] = ()

    @property
    def abutments(self):
        corners = np.asarray(self.footprint.exterior.coords)
        return shapely.linestrings(corners[[[0, 1], [3, 2]]])

    @property
    def openings(self):
        return shapely.union_all(
            [self.footprint, *(a.footprint for a in self.approaches)]
        )


def _panels(first, second, *, reverse=False):
    vertices = np.stack((first, second)).reshape(-1, 3)
    n = len(first)
    edges = np.arange(n - 1)[:, None] + [0, 1]
    faces = np.c_[edges, edges + n][:, [0, 1, 3, 0, 3, 2]].reshape(-1, 3)
    return Mesh(vertices, faces[:, ::-1] if reverse else faces)


def _approach_layout(path, mouth, outward, width, span, length):
    cross = outward[::-1] * [1, -1] * span
    continued = path.intersection(shapely.LineString([mouth - cross, mouth + cross]))
    if continued.geom_type != "Point":
        return None
    start = path.project(continued)
    lead = max(4.0, span * 0.6)
    part = substring(path, start + lead, start + length)
    if part.geom_type != "LineString":
        return None
    line = shapely.LineString([mouth, mouth + 0.5 * lead * outward, *part.coords])
    if not line.is_simple:
        return None
    return route_sections(
        line,
        width,
        spread_miters=True,
        width_profile=([0.0, min(12.0, line.length / 2)], [span, width]),
    )


def _fit_approach(
    path, mouth, outward, width, span, floor, height, extent, blocked, material
):
    for length in np.arange(16.0, min(path.length, 128.0), 4.0):
        layout = _approach_layout(path, mouth, outward, width, span, length)
        if layout is None:
            continue
        station, sections, _, footprint = layout
        if not extent.covers(footprint) or footprint.intersection(blocked).area > 1e-6:
            continue
        xy = profile_vertices(sections)
        terminal = height(xy[-1])
        offsets = np.linalg.norm(xy[-1, :, None] - xy[0, None, :], axis=-1)
        if not np.isfinite(terminal).all() or np.any(
            abs(terminal - floor)[:, None] > MAXIMUM_GRADE * offsets
        ):
            continue
        fraction = (station / station[-1])[:, None]
        z = floor + fraction * (terminal - floor)
        points = np.concatenate((xy, z[..., None]), axis=2)
        faces = profile_triangles(len(xy))[:, ::-1]
        vertices = points.reshape(-1, 3)
        fixed = dict(
            zip(
                [0, 1, 2, len(vertices) - 3, len(vertices) - 2, len(vertices) - 1],
                [floor, floor, floor, *terminal],
                strict=True,
            )
        )
        fit = fit_surface_heights(
            Mesh(vertices, faces),
            np.broadcast_to(np.eye(2) / MAXIMUM_GRADE, (len(faces), 2, 2)),
            fixed=fixed,
            budget=HeightBudget(time_limit_s=0.15),
        )
        if fit.mesh is not None:
            route = PassageRoute(
                shapely.LineString(sections.mean(axis=1)),
                station,
                sections,
                footprint,
                (),
                np.full(len(station), -np.inf),
                material,
                (),
            )
            return Passage(
                route,
                SurfaceSampler(fit.mesh, xy_tolerance_m=2e-6),
                shapely.boundary(shapely.polygons(vertices[faces, :2])),
                side_openings=(
                    shapely.LineString(sections[0]),
                    shapely.LineString(sections[-1]),
                ),
            )
    return None


def _arch_ring(row, profile, floor, portal, outward):
    ends = np.linspace(-np.pi / 2, np.pi / 2, 27)
    angle = np.c_[ends[:-1] + 0.003, ends[1:] - 0.003].ravel()
    x, z = np.sin(angle), np.cos(angle)
    a, h = profile.span_m / 2, profile.crown_m
    inner = row(a * x, portal + 0.045 * outward, floor + h * z)
    outer = row((a + 0.32) * x, portal + 0.045 * outward, floor + (h + 0.32) * z)
    inner_back = row(a * x, portal, floor + h * z)
    start = np.arange(0, len(x), 2)[:, None]
    n = len(x)
    faces = start + [0, 1, n + 1, 0, n + 1, n, 0, 2 * n + 1, 1, 0, 2 * n, 2 * n + 1]
    faces = faces.reshape(-1, 3)
    return Mesh(
        np.vstack((inner, outer, inner_back)), faces if outward < 0 else faces[:, ::-1]
    )


def _parapet(row, xs, cap, portal, outward, profile):
    reverse = outward > 0
    material = profile.surface("parapet")
    for base, top in ((0.0, PLINTH_TOP_M), (RAIL_BOTTOM_M, RAIL_TOP_M)):
        lower = row(xs, portal, cap + base)
        upper = row(xs, portal, cap + top)
        inset = portal - outward * RAIL_DEPTH_M
        inside = row(xs, inset, cap + top)
        yield material, _panels(lower, upper, reverse=reverse)
        yield material, _panels(upper, inside, reverse=reverse)
        yield material, _panels(inside, row(xs, inset, cap + base), reverse=reverse)
    if profile.balustrade is not None:
        for element, mesh in masonry_balustrade(
            profile.balustrade, xs, cap, portal, outward
        ):
            yield profile.surface(element), Mesh(row(*mesh.vertices.T), mesh.triangles)
        return
    count = max(1, int(np.ceil(np.ptp(xs) / 0.20)))
    centres = xs[0] + (np.arange(count) + 0.5) * np.ptp(xs) / count
    facade = np.interp(centres, xs, cap)
    square = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]])
    rows = []
    for height, width in (
        (PLINTH_TOP_M, 0.13),
        (0.31, 0.10),
        (0.53, 0.08),
        (RAIL_BOTTOM_M, 0.13),
    ):
        x = centres[:, None] + square[:, 0] * width / 2
        y = portal - outward * RAIL_DEPTH_M / 2 + square[:, 1] * width / 2
        z = np.broadcast_to(facade[:, None] + height, x.shape)
        rows.append(row(x.ravel(), np.broadcast_to(y, x.shape).ravel(), z.ravel()))
    columns = np.stack(rows, axis=1).reshape(count, 16, 3)
    ring = np.arange(12).reshape(-1, 4)
    next_corner = np.roll(ring, -1, axis=1)
    faces = np.stack(
        (ring, next_corner, next_corner + 4, ring, next_corner + 4, ring + 4), axis=-1
    )
    yield (
        profile.surface("baluster"),
        Mesh(
            columns.reshape(-1, 3),
            (faces.ravel()[None] + 16 * np.arange(count)[:, None]).reshape(-1, 3),
        ),
    )


def _shell(position, frame, xs, longitudinal, floor_z, plaza, profile):
    def row(x, y, z):
        xy = position + np.c_[x, np.broadcast_to(y, len(x))] @ frame
        return np.c_[xy, np.broadcast_to(z, len(x))]

    span = profile.span_m / 2
    intrados = floor_z + profile.crown_m * np.sqrt(np.maximum(1 - (xs / span) ** 2, 0))
    vault = np.abs(xs) <= span
    a, b = longitudinal
    near, far = row(xs[vault], a, intrados[vault]), row(xs[vault], b, intrados[vault])
    yield profile.surface("intrados"), _panels(near, far, reverse=True)
    stone = profile.surface("spandrel")
    ring = profile.surface("arch_ring")
    for y, top, reverse in ((a, plaza[0], False), (b, plaza[-1], True)):
        yield stone, _panels(row(xs, y, intrados), top, reverse=reverse)
        yield ring, _arch_ring(row, profile, floor_z, y, np.sign(y))
        yield from _parapet(row, xs, top[:, 2], y, np.sign(y), profile)
    for top, reverse in ((plaza[:, 0], True), (plaza[:, -1], False)):
        yield (
            stone,
            _panels(
                np.c_[top[:, :2], np.full(len(top), floor_z)], top, reverse=reverse
            ),
        )


def _plaza_sections(position, frame, xs, longitudinal, cap, span, ground, reach=0):
    outer = [
        np.linspace(a, b, 1 + int(np.ceil(abs(a - b))))
        for a, b in ((xs[0], -span), (span, xs[-1]))
    ]
    ends = xs[[0, -1]]
    outside = ends + np.array([-reach, reach])
    if reach:
        for start, stop in zip(ends, outside, strict=True):
            outer.append(np.linspace(start, stop, 1 + int(np.ceil(reach))))
            for side in longitudinal:
                edge = position + np.array([[start, side], [stop, side]]) @ frame
                outer.append(start + (stop - start) * ground.end_breaks(*edge))
    stations = np.sort(np.r_[xs, *outer])
    stations = stations[np.diff(stations, prepend=-np.inf) > 1e-8]
    borders = (
        position
        + np.stack(
            np.meshgrid(np.unique(np.r_[ends, outside]), longitudinal, indexing="ij"),
            axis=-1,
        )
        @ frame
    )
    uniform = np.linspace(0, 1, 1 + int(np.ceil(np.ptp(longitudinal))))
    fractions = np.sort(np.r_[uniform, *(ground.end_breaks(a, b) for a, b in borders)])
    fractions = fractions[np.diff(fractions, prepend=-np.inf) > 1e-7]
    ys = longitudinal[0] + fractions * np.ptp(longitudinal)
    points = position + np.stack(np.meshgrid(stations, ys), axis=-1) @ frame
    deck = (stations >= xs[0]) & (stations <= xs[-1])
    height = np.empty(points.shape[:2])
    if reach:
        height[:, ~deck] = ground.heights(points[:, ~deck].reshape(-1, 2)).reshape(
            len(ys), -1
        )
    top = np.broadcast_to(
        np.interp(stations[deck], xs, cap), (len(ys), deck.sum())
    ).copy()
    deck_indices = np.flatnonzero(deck)
    for index, edge, inside in ((0, xs[0], -span), (-1, xs[-1], span)):
        native = ground.heights(points[:, deck_indices[index]])
        blend = np.clip(1 - abs(stations[deck] - edge) / abs(inside - edge), 0, 1)
        top += (native - cap[index])[:, None] * (blend**2 * (3 - 2 * blend))
    height[:, deck] = top
    return stations, np.dstack((points, height))


def _walking_facets(xy, faces, upper, width):
    route = np.asarray(upper.coords)
    directions = np.diff(route, axis=0)
    lengths = np.linalg.norm(directions, axis=1)
    samples = np.stack((route[:-1], route[1:]), axis=1)[lengths > 1e-6]
    strips = shapely.buffer(shapely.linestrings(samples), width / 2, cap_style="square")
    area = shapely.polygons(xy[faces])
    segment, panel = shapely.STRtree(area).query(strips, "intersects")
    direction = directions[lengths > 1e-6] / lengths[lengths > 1e-6, None]
    overlap = shapely.area(shapely.intersection(strips[segment], area[panel])) > 1e-8
    return panel[overlap], direction[segment[overlap]]


def _fit_plaza_walk(plaza, faces, stations, upper, width, crown, *, joined=False):
    if not np.isfinite(plaza).all():
        return None
    xyz = plaza.reshape(-1, 3)
    xy, z = xyz[:, :2], xyz[:, 2]
    panel, direction = _walking_facets(xy, faces, upper, width)
    if not len(panel):
        return None
    frame = np.stack((direction, direction[:, ::-1] * [-1, 1]), axis=1)
    gradient = _face_gradients(xy, faces, z)
    travel = abs(np.einsum("fij,fj->fi", frame, gradient[panel]))
    if not joined and travel[:, 0].max() > MAXIMUM_GRADE + 1e-7:
        return None

    ends = np.minimum(stations - stations[0], stations[-1] - stations)
    distance = np.tile(ends, plaza.shape[0])
    reach = np.clip(1 - distance[faces[panel]].min(axis=1) / (2 * width), 0, 1)
    blend = reach**2 * (3 - 2 * reach)
    target = np.array([MAXIMUM_GRADE, LANDING_CROSSFALL])
    transition = blend[:, None] * np.maximum(travel - target, 0)
    if not joined:
        transition[:, 0] = 0
    travel_limits = target + transition
    if np.all(travel <= travel_limits + 1e-7):
        return plaza
    movable = (distance > 1e-7) & (
        shapely.distance(shapely.points(xy), upper) < 2 * width
    )
    if joined:
        movable.reshape(plaza.shape[:2])[[0, -1]] = False
    free = np.flatnonzero(movable)
    if not len(free):
        return None if joined else plaza

    from scipy.sparse import diags, vstack

    count = len(xy)
    gradient_weights = _gradient_weights(xy, faces)
    projected = np.einsum("fij,fjk->fik", frame, gradient_weights[panel])
    walking = _gradient_matrix(faces[panel], projected, count)[:, :count]
    surface = _gradient_matrix(faces, gradient_weights, count)[:, :count]
    cover, minimum = crown
    crown_rows = diags(np.ones(count), format="csc")[np.tile(cover, plaza.shape[0])]
    constraints = vstack((walking, -walking, surface, -surface, -crown_rows))
    verge_limit = (2 if joined else 1.5) * MAXIMUM_GRADE
    outside_limits = np.maximum(abs(gradient), verge_limit).ravel()
    limits = np.r_[
        np.tile(travel_limits.ravel(), 2),
        np.tile(outside_limits, 2),
        np.full(crown_rows.shape[0], -minimum),
    ]
    corners = xy[faces]
    mass = abs(np.linalg.det(corners[:, 1:] - corners[:, :1])) / 6
    mass = np.bincount(faces.ravel(), np.repeat(mass, 3), minlength=count)
    bend = surface_bends(
        xy,
        faces,
        corners.mean(axis=1),
        gradient_weights,
        weight=(width / 3) ** 4,
    )
    fitted = fit_height_adjustment(
        z,
        constraints,
        limits,
        diags(mass / mass.mean()) + bend.T @ bend,
        free,
        np.zeros(len(free)),
        HeightBudget(time_limit_s=2),
    )
    if fitted is None:
        return None if joined else plaza
    return np.dstack((plaza[:, :, :2], fitted.reshape(plaza.shape[:2])))


def _grid_footprint(grid):
    return shapely.Polygon(grid[[0, 0, -1, -1], [0, -1, -1, 0], :2])


def _landing_course(bridge, grid):
    across = grid[0, -1, :2] - grid[0, 0, :2]
    leads = sorted(
        bridge.land_paths, key=lambda path: np.asarray(path.coords[0]) @ across
    )
    tails = []
    for lead, edge in zip(leads, (grid[:, 0], grid[:, -1]), strict=True):
        join = lead.intersection(shapely.LineString(edge[:, :2]))
        if join.geom_type != "Point" or join.is_empty:
            return None
        tail = substring(lead, 0, lead.project(join))
        if tail.geom_type != "LineString":
            return None
        tails.append(tail)
    course = shapely.line_merge(shapely.MultiLineString([*tails, bridge.upper]))
    return course if course.geom_type == "LineString" else None


def _grade_plaza(bridge, width, sections, ends, span, minimum, extent, blocked):
    if len(bridge.land_paths) == 2:
        # Keep two widths for the transition back to native ground.
        for reach in (4 * width, 3 * width):
            stations, grid = sections(reach)
            footprint = _grid_footprint(grid)
            first, last = np.searchsorted(stations, ends)
            sections_to_land = (slice(None, first + 1), slice(last, None))
            areas = tuple(_grid_footprint(grid[:, part]) for part in sections_to_land)
            if not extent.covers(footprint) or any(
                area.intersection(blocked).area > 1e-6 for area in areas
            ):
                continue
            course = _landing_course(bridge, grid)
            if course is None or not footprint.buffer(1e-6).covers(course):
                continue
            roof_faces = profile_triangles(*grid.shape[:2])
            top = _fit_plaza_walk(
                grid,
                roof_faces,
                stations,
                course,
                width,
                (abs(stations) <= span, minimum),
                joined=True,
            )
            if top is None:
                continue
            landings = tuple(
                BridgeJunction(
                    area,
                    Mesh(part.reshape(-1, 3), profile_triangles(*part.shape[:2])),
                )
                for area, part in zip(
                    areas, (top[:, s] for s in sections_to_land), strict=True
                )
            )
            return stations[first : last + 1], top[:, first : last + 1], landings

    stations, grid = sections(0)
    top = _fit_plaza_walk(
        grid,
        profile_triangles(*grid.shape[:2]),
        stations,
        bridge.upper,
        width,
        (abs(stations) <= span, minimum),
    )
    return stations, top, ()


def fit_masonry_vault(bridge, approaches, profile, width, ground, extent, blocked):
    crossing = bridge.upper.intersection(bridge.lower)
    if crossing.geom_type != "Point" or crossing.is_empty:
        return None
    position = shapely.get_coordinates(crossing)[0]
    lower = shapely.get_coordinates(bridge.lower)
    along = lower[-1] - lower[0]
    along /= np.linalg.norm(along)
    across = along[::-1] * [1, -1]
    frame = np.stack((across, along))
    upper = shapely.get_coordinates(bridge.upper)[[0, -1]]
    upper = upper[np.argsort((upper - position) @ across)]
    x_end = (upper - position) @ across
    span, half_length = profile.span_m / 2, profile.length_m / 2
    if x_end[0] >= -span or x_end[1] <= span or profile.crown_m < WALK_HEADROOM_M:
        return None
    longitudinal = np.array([-half_length, half_length])
    xs = np.r_[
        x_end[0], span * np.sin(np.linspace(-np.pi / 2, np.pi / 2, 49)), x_end[1]
    ]
    corner_xy = (
        position
        + np.array(
            [
                [x_end[0], -half_length],
                [x_end[1], -half_length],
                [x_end[1], half_length],
                [x_end[0], half_length],
            ]
        )
        @ frame
    )
    footprint = shapely.Polygon(corner_xy)
    if not extent.covers(footprint) or footprint.intersection(blocked).area > 1e-6:
        return None
    if not footprint.buffer(1e-6).covers(bridge.upper):
        return None
    walk = shapely.union_all([bridge.lower, *approaches]).intersection(footprint)
    offset = (
        np.max(abs((shapely.get_coordinates(walk) - position) @ across)) + width / 2
    )
    if offset >= span:
        return None
    arc = xs[1:-1]
    crown = profile.crown_m * np.sqrt(np.maximum(0, 1 - (arc / span) ** 2))
    if np.interp(offset, arc, crown) < WALK_HEADROOM_M:
        return None
    route_xy = upper[0] + ((xs - x_end[0]) / np.ptp(x_end))[:, None] * (
        upper[1] - upper[0]
    )
    cap = ground.heights(route_xy)
    if (
        not np.isfinite(cap).all()
        or np.max(abs(np.diff(cap) / np.diff(xs))) > MAXIMUM_GRADE
    ):
        return None
    aperture = np.abs(xs) <= span
    floor_z = float(cap[aperture].min() - THICKNESS_M - profile.crown_m)
    mouths = position + longitudinal[:, None] * along
    ties = tuple(
        _fit_approach(
            path,
            mouth,
            side * along,
            width,
            profile.span_m,
            floor_z,
            ground.heights,
            extent,
            blocked,
            bridge.material,
        )
        for path, mouth, side in zip(approaches, mouths, (-1, 1), strict=True)
    )
    if any(tie is None for tie in ties):
        return None
    if any(tie.footprint.intersection(footprint).area > 1e-5 for tie in ties):
        return None
    stations, plaza, landings = _grade_plaza(
        bridge,
        width,
        lambda reach: _plaza_sections(
            position, frame, xs, longitudinal, cap, span, ground, reach
        ),
        x_end,
        span,
        floor_z + profile.crown_m + THICKNESS_M,
        extent,
        shapely.union_all([blocked, *(tie.footprint for tie in ties)]),
    )
    if plaza is None:
        return None
    floor_ends = tuple(
        np.c_[mouth + np.outer([-span, span], across), [floor_z, floor_z]]
        for mouth in mouths
    )
    return MasonryVault(
        footprint,
        ties,
        _panels(*floor_ends),
        Mesh(plaza.reshape(-1, 3), profile_triangles(*plaza.shape[:2])),
        tuple(_shell(position, frame, stations, longitudinal, floor_z, plaza, profile)),
        landings,
    )
