"""Fit dry rail approaches to the deck and surrounding terrain."""

from collections import defaultdict
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.bridge_passages import route_sections
from outshine.architecture.transport.elevated_rail import (
    deck_rail_mode,
    track_centreline,
)
from outshine.architecture.transport.endpoint_grades import plan_endpoint_transition
from outshine.architecture.transport.horizontal import plan_horizontal_axis
from outshine.architecture.transport.passage_pavement import profile_triangles
from outshine.architecture.transport.rail_deck_alignment import (
    align_deck_terminals,
)
from outshine.architecture.transport.rail_hardware import (
    RailRecipe,
    build_rail_hardware,
)
from outshine.architecture.transport.rail_itineraries import joint_paths, terminal_paths
from outshine.architecture.transport.rail_parameters import (
    BALLAST_WIDTH,
    MAXIMUM_GRADE_CHANGE,
    MAXIMUM_RAIL_GRADE,
    RAIL_CONTACT_TOLERANCE_M,
)
from outshine.architecture.transport.rail_turnouts import (
    MINIMUM_TURN_RADIUS_M,
    TrackLayout,
)
from outshine.architecture.transport.rail_vehicle import (
    CAR_LENGTH_M,
    CAR_MARGIN_M,
    ballast_clearance,
)
from outshine.architecture.transport.tram_routes import TRAM_GRADE_LIMIT
from outshine.contracts import Mesh
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.sampling import SURFACE_QUERY_LIMIT, SurfaceSampler
from outshine.terrain.ground_surface import (
    at_grade_routes,
    at_grade_width,
    terrain_triangles,
)
from outshine.terrain.lattice import context_terrain

MAXIMUM_BALLAST_CUT = 0.08


@dataclass(frozen=True)
class RailFormation:
    footprint: shapely.Polygon
    centreline: np.ndarray
    surface: SurfaceSampler
    running_axes: tuple[shapely.LineString, ...] = ()
    open_ends: tuple[shapely.LineString, ...] = ()
    layout: TrackLayout | None = None
    deck_hardware: tuple[tuple[int, shapely.LineString], ...] = ()
    gauge_m: float = RailRecipe().gauge_m
    replaced_road: shapely.Geometry | None = None

    @property
    def retaining_edge(self):
        boundary = self.footprint.boundary
        if not self.open_ends:
            return boundary
        openings = shapely.union_all(self.open_ends).buffer(
            RAIL_CONTACT_TOLERANCE_M, cap_style="square"
        )
        return boundary.difference(openings)

    @property
    def breaks(self):
        mesh = self.surface.mesh
        return shapely.get_parts(
            shapely.union_all(
                shapely.boundary(shapely.polygons(mesh.vertices[mesh.triangles, :2]))
            )
        )

    def heights(self, ground):
        z = np.empty(len(ground))
        for start in range(0, len(ground), SURFACE_QUERY_LIMIT):
            batch = slice(start, start + SURFACE_QUERY_LIMIT)
            z[batch] = self.surface.partition_heights(ground[batch, :2])
        if not np.isfinite(z).all():
            raise ValueError("Unresolved rail approach surface")
        return z


@dataclass(frozen=True)
class ShoulderSurface:
    bed: RailFormation

    def partition_heights(self, xy):
        points = np.array(xy, copy=True)
        outside = ~shapely.intersects_xy(self.bed.footprint, *points.T)
        if outside.any():
            projections = shapely.shortest_line(
                shapely.points(points[outside]), self.bed.footprint
            )
            points[outside] = shapely.get_coordinates(
                shapely.get_point(projections, -1)
            )
        return self.bed.heights(points)


@dataclass(frozen=True)
class BallastShoulder:
    footprint: shapely.Polygon
    surface: ShoulderSurface

    @property
    def deck_hardware(self):
        return self.surface.bed.deck_hardware

    @property
    def running_axes(self):
        return self.surface.bed.running_axes

    @property
    def breaks(self):
        return self.surface.bed.breaks

    @property
    def retaining_edge(self):
        return replace(self.surface.bed, footprint=self.footprint).retaining_edge

    def heights(self, ground):
        return self.surface.partition_heights(ground[:, :2])


def ballast_shoulders(formations, earthworks, extent):
    """Reserve car swing before placing embankments. Keep the rail contacts fixed."""
    areas = shapely.STRtree([item.footprint for item, _ in earthworks])
    axes_by_owner = {}
    short = set()
    for i, (bed, _) in enumerate(formations):
        if bed.deck_hardware:
            continue
        axes = bed.running_axes
        if bed.layout:
            axes = (*bed.layout.axes, *joint_paths(bed.layout, CAR_LENGTH_M))
        axes = axes or (shapely.LineString(bed.centreline),)
        if bed.open_ends and len(axes) == 1 and axes[0].length < CAR_LENGTH_M:
            short.add(i)
        else:
            axes_by_owner[i] = axes
    if short:
        axes_by_owner.update(
            terminal_paths(formations, short, CAR_LENGTH_M + CAR_MARGIN_M)
        )
    result = {}
    for i, axes in axes_by_owner.items():
        bed, _ = formations[i]
        extra = shapely.union_all(
            [
                ballast_clearance(axis, bed.footprint, BALLAST_WIDTH / 2, extent)
                for axis in axes
            ]
        )
        if extra.is_empty:
            continue
        if bed.open_ends:
            extra = extra.difference(
                shapely.union_all(bed.open_ends).buffer(BALLAST_WIDTH / 2)
            )
        other = shapely.union_all(
            [
                earthworks[i][0].footprint
                for i in areas.query(extra, "intersects")
                if earthworks[i][0] is not bed
            ]
        )
        expanded = polygonal_area(
            bed.footprint.union(extra.difference(other), grid_size=1e-6)
        )
        if (
            expanded.geom_type == "Polygon"
            and expanded.area > bed.footprint.area + 1e-6
        ):
            result[id(bed)] = BallastShoulder(expanded, ShoulderSurface(bed))
    return result


def rail_neighbors(features, *, mode=None):
    ports = defaultdict(list)
    seen = set()
    for name, geometry, tags in features:
        if (
            name != "transportation"
            or (
                tags.get("class") != "rail"
                if mode is None
                else deck_rail_mode(tags) != mode
            )
            or tags.get("brunnel")
            or tags.get("layer")
        ):
            continue
        for line in shapely.get_parts(geometry):
            if (
                line.geom_type != "LineString"
                or line.is_empty
                or not line.is_simple
                or line.is_ring
            ):
                continue
            key = shapely.normalize(line)
            if key not in seen:
                seen.add(key)
                ports[line.coords[0]].append(line)
                ports[line.coords[-1]].append(shapely.reverse(line))
    return ports, shapely.STRtree(sorted(seen, key=lambda line: line.wkb))


def maximum_cut(mesh, terrain, height):
    xyz = mesh.vertices[mesh.triangles]
    panels = shapely.polygons(xyz[:, :, :2])
    upper, lower = terrain.query(panels, "intersects")
    points, owner = shapely.get_coordinates(
        shapely.intersection(panels[upper], terrain.geometries[lower]),
        return_index=True,
    )
    a, b, c = xyz[upper[owner]].transpose(1, 0, 2)
    normal = np.cross(b - a, c - a)
    z = a[:, 2] - ((points - a[:, :2]) * normal[:, :2]).sum(axis=1) / normal[:, 2]
    return float(np.max(height(points) - z))


def _light_rail_curve(course, width):
    xy = np.asarray(course.coords)
    reach = width / 2
    recipe = {
        "model": "clothoid",
        "radius_m": 2 * MINIMUM_TURN_RADIUS_M,
        "error_m": 0.01,
        "end_guard_m": RailRecipe().sleeper_width_m,
        "maximum_shift_m": reach,
    }
    try:
        curve, _ = plan_horizontal_axis(xy, recipe)
    except ValueError:
        pass
    else:
        return shapely.LineString(curve)

    corridor = course.buffer(reach)
    candidates = [xy]
    if len(xy) > 4:
        interior = shapely.LineString(xy[1:-1])
        for tolerance in reach * np.array([0.25, 0.5, 0.75]):
            simplified = shapely.get_coordinates(interior.simplify(tolerance))
            if len(simplified) < len(candidates[-1]) - 2:
                candidates.append(np.vstack((xy[0], simplified, xy[-1])))
    for radius in MINIMUM_TURN_RADIUS_M * np.array([2, 5 / 3, 4 / 3, 7 / 6, 1]):
        recipe["radius_m"] = radius
        if radius == 2 * MINIMUM_TURN_RADIUS_M:
            knots = candidates[1:]
        else:
            knots = candidates
        for candidate in knots:
            try:
                curve, _ = plan_horizontal_axis(candidate, recipe)
            except ValueError:
                continue
            line = shapely.LineString(curve)
            if corridor.covers(line) and line.buffer(reach).covers(course):
                return line
    return None


def _grade_for_section(stations, sections, grade):
    faces = profile_triangles(len(stations), width=2)
    xy = sections.reshape(-1, 2)[faces]
    rise = np.diff(stations)[faces.min(axis=1) // 2]
    heights = (faces[:, 1:] // 2 - faces[:, :1] // 2) * rise[:, None]
    gradient = np.linalg.solve(xy[:, 1:] - xy[:, :1], heights[..., None])[..., 0]
    return grade / max(1.0, np.linalg.norm(gradient, axis=1).max())


def fit_rail_approach(
    line,
    elevation,
    width,
    extent,
    blocked,
    terrain,
    height,
    ballast_depth,
    *,
    grade=MAXIMUM_RAIL_GRADE,
    cut=MAXIMUM_BALLAST_CUT,
    smooth=False,
):
    local = next(
        (
            part
            for part in shapely.get_parts(line.intersection(extent))
            if part.geom_type == "LineString" and part.coords[0] == line.coords[0]
        ),
        None,
    )
    if local is None:
        return None
    # Leave room for the end-grade estimate on the mapped continuation.
    reach = local.length - 6
    for run in np.arange(20, reach + 1e-6, 5):
        anchors = shapely.get_coordinates(
            shapely.line_interpolate_point(line, [run - 6, run, run + 6])
        )
        target = height(anchors)
        if not np.isfinite(target).all():
            continue
        end_grade = float((target[2] - target[0]) / 12)
        if smooth and abs(end_grade) > grade:
            continue
        end_grade = float(np.clip(end_grade, -grade, grade))
        transition, _ = plan_endpoint_transition(
            elevation,
            target[1] + ballast_depth,
            run,
            0,
            end_grade,
            grade=grade,
            second_derivative=MAXIMUM_GRADE_CHANGE,
        )
        if transition is None:
            continue
        course = substring(line, 0, run)
        if smooth and (course := _light_rail_curve(course, width)) is None:
            continue
        profile = route_sections(course, width, keep_knots=not smooth)
        if profile is None:
            return None
        stations, sections, _, footprint = profile
        if not extent.covers(footprint) or footprint.intersection(blocked).area > 1e-6:
            return None
        if smooth:
            transition, _ = plan_endpoint_transition(
                elevation,
                target[1] + ballast_depth,
                course.length,
                0,
                end_grade,
                grade=_grade_for_section(stations, sections, grade),
                second_derivative=MAXIMUM_GRADE_CHANGE,
            )
            if transition is None:
                continue
        z = transition.evaluate(np.minimum(stations, transition.length_m))
        vertices = np.c_[sections.reshape(-1, 2), np.repeat(z, 2)]
        mesh = Mesh(vertices, profile_triangles(len(stations), width=2)[:, ::-1])
        if maximum_cut(mesh, terrain, height) <= cut:
            xy = shapely.get_coordinates(
                shapely.line_interpolate_point(course, stations)
            )
            return RailFormation(
                footprint,
                xy,
                SurfaceSampler(mesh, xy_tolerance_m=2e-6),
                open_ends=tuple(shapely.linestrings(sections[[0, -1]]))
                if smooth
                else (),
            )
    return None


def light_rail_road_rows(paved, line, corridor):
    trace = line.buffer(2e-6)
    roads, aliases = [], []
    for axis, tags in paved:
        if not corridor.intersects(axis) or at_grade_width(tags) is None:
            continue
        if (
            tags.get("class") == "service"
            and tags.get("motor_vehicle", tags.get("access")) == "no"
            and trace.covers(axis.intersection(corridor))
        ):
            aliases.append((axis, tags))
        else:
            roads.append((axis, tags))
    return roads, aliases


def _light_rail_roads(paved, line, corridor):
    roads, aliases = light_rail_road_rows(paved, line, corridor)
    return (
        shapely.union_all(tuple(at_grade_routes(roads, corridor).values())),
        shapely.union_all(tuple(at_grade_routes(aliases, corridor).values())),
    )


def _fit_light_rail_approach(
    line,
    elevation,
    width,
    extent,
    blocked,
    vertices,
    height,
    ballast_depth,
    features,
    paved,
    road_space,
):
    reach = min(
        line.length,
        max(extent.bounds[2] - extent.bounds[0], extent.bounds[3] - extent.bounds[1]),
    )
    lead = substring(line, 0, reach)
    corridor = lead.buffer(2 * width)
    if corridor.is_empty:
        return None
    roads, aliases = _light_rail_roads(paved, line, corridor)
    existing_roads = road_space.difference(aliases) if road_space is not None else None
    obstructions = shapely.union_all(
        [
            blocked,
            roads,
            existing_roads,
            *(
                shape
                for kind, shape, _ in features
                if kind in {"building", "water"} and shape.intersects(corridor)
            ),
        ]
    )
    xy, quads, ground = context_terrain(corridor, vertices, height, width / 2)
    if not np.isfinite(xy).all():
        return None
    terrain = shapely.STRtree(shapely.polygons(xy[terrain_triangles(quads), :2]))
    fit = fit_rail_approach(
        lead,
        elevation,
        width,
        corridor.envelope,
        obstructions,
        terrain,
        ground,
        ballast_depth,
        grade=TRAM_GRADE_LIMIT,
        cut=MAXIMUM_BALLAST_CUT + 3 * ballast_depth,
        smooth=True,
    )
    if fit is not None and not aliases.is_empty:
        fit = replace(fit, replaced_road=fit.footprint.intersection(aliases))
    return fit


def plan_rail_approaches(
    decks,
    features,
    extent,
    blocked,
    vertices,
    quads,
    height,
    width,
    ballast_depth,
    *,
    paved=(),
    road_space=None,
    outside_height=None,
):
    if not decks:
        return {}
    neighbors = {
        mode: rail_neighbors(features, mode=mode)
        for mode in {deck.mode for deck in decks}
    }
    terrain = shapely.STRtree(shapely.polygons(vertices[terrain_triangles(quads), :2]))
    result = {}
    for deck in decks:
        ports, rails = neighbors[deck.mode]
        other_decks = shapely.union_all(
            [other.footprint for other in decks if other is not deck]
        )
        for track in deck.tracks:
            for end, neighbor in ((0, 1), (-1, -2)):
                point = track.coords[end]
                lines = ports.get(point, ())
                if len(lines) != 1:
                    continue
                line = lines[0]
                tangent = np.subtract(point, track.coords[neighbor])
                following = np.subtract(line.coords[1], point)
                if tangent @ following < 0.97 * np.linalg.norm(
                    tangent
                ) * np.linalg.norm(following):
                    continue
                occupied = shapely.union_all(
                    [
                        blocked,
                        other_decks,
                        *(
                            other.buffer(width / 2, cap_style="flat")
                            for other in rails.geometries[
                                rails.query(line, "dwithin", width)
                            ]
                            if other != shapely.normalize(line)
                        ),
                    ]
                )
                elevation = float(deck.height(point)) + ballast_depth
                if deck.mode == "light_rail" and outside_height is not None:
                    approach = _fit_light_rail_approach(
                        line,
                        elevation,
                        width,
                        extent,
                        occupied,
                        vertices,
                        outside_height,
                        ballast_depth,
                        features,
                        paved,
                        road_space,
                    )
                else:
                    if road_space is not None:
                        occupied = occupied.union(road_space)
                        # Mixed precision overlays can leave nested shells.
                        # Each shell reserves space, including contained ones.
                        if not occupied.is_valid:
                            occupied = shapely.union_all(shapely.get_parts(occupied))
                    aligned, _ = align_deck_terminals(
                        TrackLayout((line,), ()),
                        (deck,),
                        {point: {deck.mode}},
                        width=width,
                    )
                    approach = fit_rail_approach(
                        aligned.ordinary[0],
                        elevation,
                        width,
                        extent,
                        occupied,
                        terrain,
                        height,
                        ballast_depth,
                    )
                if approach is None:
                    continue
                start = approach if end == 0 else result.get((track, 0))
                finish = approach if end == -1 else None
                hardware, _ = build_rail_hardware(
                    track_centreline(track, start, finish),
                    elevation,
                )
                if hardware is not None:
                    result[(track, end)] = approach
                    blocked = blocked.union(approach.footprint)
    return result
