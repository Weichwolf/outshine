"""Fit an evidenced masonry bridge to its upper and lower mapped paths."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler

from .bridge_passages import Passage, PassageRoute, route_sections
from .heights import HeightBudget, fit_surface_heights
from .passage_pavement import MAXIMUM_GRADE, profile_triangles, profile_vertices

STONE = "arch sandstone"
BRICK = "vault brick"
THICKNESS_M = 0.40
WALK_HEADROOM_M = 2.40


@dataclass(frozen=True, slots=True)
class VaultProfile:
    span_m: float
    length_m: float
    crown_m: float

    def __post_init__(self):
        measures = (self.span_m, self.length_m, self.crown_m)
        if not np.isfinite(measures).all() or min(measures) <= 0:
            raise ValueError("A masonry vault requires positive finite dimensions")


def masonry_vaults_by_way(records):
    profiles = {int(key): VaultProfile(**value) for key, value in dict(records).items()}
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

    @property
    def abutments(self):
        rows = self.roof.vertices.reshape(2, -1, 3)
        return shapely.linestrings(rows[:, [0, -1], :2])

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


def _parapet(row, xs, cap, portal, outward):
    reverse = outward > 0
    for base, top, depth in ((0.0, 0.17, 0.28), (0.74, 0.87, 0.28)):
        lower = row(xs, portal, cap + base)
        upper = row(xs, portal, cap + top)
        inset = portal - outward * depth
        inside = row(xs, inset, cap + top)
        yield _panels(lower, upper, reverse=reverse)
        yield _panels(upper, inside, reverse=reverse)
        yield _panels(inside, row(xs, inset, cap + base), reverse=reverse)
    count = max(1, int(np.ceil(np.ptp(xs) / 0.20)))
    centres = xs[0] + (np.arange(count) + 0.5) * np.ptp(xs) / count
    facade = np.interp(centres, xs, cap)
    square = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]])
    rows = []
    for height, width in ((0.17, 0.13), (0.31, 0.10), (0.53, 0.08), (0.74, 0.13)):
        x = centres[:, None] + square[:, 0] * width / 2
        y = portal - outward * 0.14 + square[:, 1] * width / 2
        z = np.broadcast_to(facade[:, None] + height, x.shape)
        rows.append(row(x.ravel(), np.broadcast_to(y, x.shape).ravel(), z.ravel()))
    columns = np.stack(rows, axis=1).reshape(count, 16, 3)
    ring = np.arange(12).reshape(-1, 4)
    next_corner = np.roll(ring, -1, axis=1)
    faces = np.stack(
        (ring, next_corner, next_corner + 4, ring, next_corner + 4, ring + 4), axis=-1
    )
    yield Mesh(
        columns.reshape(-1, 3),
        (faces.ravel()[None] + 16 * np.arange(count)[:, None]).reshape(-1, 3),
    )


def _shell(position, frame, xs, longitudinal, floor_z, cap, profile):
    def row(x, y, z):
        xy = position + np.c_[x, np.broadcast_to(y, len(x))] @ frame
        return np.c_[xy, np.broadcast_to(z, len(x))]

    span = profile.span_m / 2
    intrados = floor_z + profile.crown_m * np.sqrt(np.maximum(1 - (xs / span) ** 2, 0))
    vault = np.abs(xs) <= span
    a, b = longitudinal
    near, far = row(xs[vault], a, intrados[vault]), row(xs[vault], b, intrados[vault])
    yield BRICK, _panels(near, far, reverse=True)
    for y, reverse in ((a, False), (b, True)):
        yield STONE, _panels(row(xs, y, intrados), row(xs, y, cap), reverse=reverse)
        yield STONE, _arch_ring(row, profile, floor_z, y, np.sign(y))
        yield from (
            (STONE, barrier) for barrier in _parapet(row, xs, cap, y, np.sign(y))
        )
    for x, z, reverse in ((xs[0], cap[0], True), (xs[-1], cap[-1], False)):
        yield (
            STONE,
            _panels(
                row([x, x], longitudinal, floor_z),
                row([x, x], longitudinal, z),
                reverse=reverse,
            ),
        )


def fit_masonry_vault(bridge, approaches, profile, width, height, extent, blocked):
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
    cap = height(route_xy)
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
            height,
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
    floor_ends = tuple(
        np.c_[mouth + np.outer([-span, span], across), [floor_z, floor_z]]
        for mouth in mouths
    )
    cap_ends = tuple(np.c_[mouth + np.outer(xs, across), cap] for mouth in mouths)
    return MasonryVault(
        footprint,
        ties,
        _panels(*floor_ends),
        _panels(*cap_ends),
        tuple(_shell(position, frame, xs, longitudinal, floor_z, cap, profile)),
    )
