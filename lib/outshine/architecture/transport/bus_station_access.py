from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.polygons import polygonal_area
from outshine.terrain.ground_surface import route_area

from .bridges import cap_mesh, edge_guards, slab
from .bus_access_routes import bus_access_routes
from .bus_platforms import PEDESTRIAN_HEADROOM_M
from .heights import _face_gradients
from .passage_pavement import MAXIMUM_GRADE
from .stair_guards import draw_stair_guards
from .stairs import Stairway, draw_suspended_stair, fit_stairway_with_rest
from .surface import close_surface
from .viaducts import viaduct_columns

WALK_WIDTH_M = 1.8
CONCOURSE_WIDTH_M = 2.8
SLAB_DEPTH_M = 0.30
LANDING_RUN_M = 1.30
CONCOURSE_DROP_M = PEDESTRIAN_HEADROOM_M + SLAB_DEPTH_M + 0.10
PIER_SPAN_M = 8.0


@dataclass(frozen=True)
class BusConcourse:
    footprint: shapely.Polygon
    elevation: float
    aisles: tuple[shapely.LineString, ...]
    stairs: tuple[Stairway, ...]
    landings: tuple[Mesh, ...]
    openings: shapely.Geometry
    mouths: tuple[shapely.LineString, ...]
    upper_walks: tuple[shapely.Geometry, ...]
    supports: tuple
    claims: tuple

    def height(self, xy):
        return np.full(len(xy), self.elevation)

    def clearances(self):
        xy, faces = cap_mesh(self.footprint, self.height)
        panels = [xy[faces], *(mesh.vertices[mesh.triangles] for mesh in self.landings)]
        for stair in self.stairs:
            corners = np.concatenate(
                (stair.sections[:-1], stair.sections[1:, ::-1]), axis=1
            )
            xyz = np.concatenate(
                (corners, np.repeat(stair.heights[:, None, None], 4, axis=1)), axis=2
            )
            panels.append(xyz[:, [[0, 1, 2], [0, 2, 3]]].reshape(-1, 3, 3))
        return ClearanceCut(np.concatenate(panels), PEDESTRIAN_HEADROOM_M)


def _platform_floor(platform, deck, xy):
    points = shapely.points(xy)
    return np.where(
        shapely.covers(platform.footprint.buffer(2e-6), points),
        platform.heights(xy),
        deck.height(xy),
    )


def stair_landing(flight, head, heights):
    port = flight.ports[-1]
    if (port.edge[1] - port.edge[0]) @ (head[1] - head[0]) < 0:
        head, heights = head[::-1], heights[::-1]
    xy = np.r_[port.edge, head[::-1]]
    area = shapely.Polygon(xy)
    if not area.is_valid or area.is_empty:
        return None
    faces = np.array([[0, 1, 2], [0, 2, 3]])
    if not shapely.is_ccw(area.exterior):
        faces = faces[:, ::-1]
    z = np.r_[[port.elevation, port.elevation], heights[::-1]]
    if np.max(np.linalg.norm(_face_gradients(xy, faces, z), axis=1)) > MAXIMUM_GRADE:
        return None
    return Mesh(np.c_[xy, z], faces), area


def _fit_upper_stair(axis, platform, deck, bottom):
    points = shapely.get_coordinates(axis)
    tip = points[-1]
    along = tip - points[-2]
    along /= np.linalg.norm(along)
    side = along[::-1] * [-1, 1]
    head = tip + np.outer([-0.5, 0.5], side) * WALK_WIDTH_M
    heights = _platform_floor(platform, deck, head)
    flight = fit_stairway_with_rest(
        substring(axis, 0, axis.length - LANDING_RUN_M),
        WALK_WIDTH_M,
        bottom,
        float(np.mean(heights)),
        "station terrazzo",
        rest_depth=1.6,
        max_risers=17,
    )
    if flight is None:
        return None
    landing = stair_landing(flight, head, heights)
    if landing is None:
        return None
    surface, area = landing
    stairwell = shapely.union_all(
        [
            area,
            *(
                tread
                for tread, rise in zip(flight.treads, flight.heights, strict=True)
                if (
                    deck.soffit(shapely.get_coordinates(tread))
                    < rise + PEDESTRIAN_HEADROOM_M
                ).any()
            ),
        ],
        grid_size=1e-6,
    )
    return flight, surface, stairwell, shapely.LineString(head)


def _aisle_supports(axis, footprint, ground, blocked, elevation):
    divisions = max(1, int(np.ceil(axis.length / PIER_SPAN_M)))
    centres = shapely.get_coordinates(
        shapely.line_interpolate_point(
            axis, (np.arange(divisions) + 0.5) * axis.length / divisions
        )
    )
    side = (
        centres[-1] - centres[0]
        if divisions > 1
        else np.subtract(axis.coords[-1], axis.coords[0])
    )
    side = side[::-1] * [-1, 1] / np.linalg.norm(side)
    supports = []
    for centre in centres:
        for sign in (-1, 1):
            point = shapely.Point(centre + sign * side * (CONCOURSE_WIDTH_M / 2 - 0.25))
            pier = point.buffer(0.20, quad_segs=1)
            base = float(ground(shapely.get_coordinates(pier)).min()) - 0.15
            if (
                footprint.covers(pier)
                and not blocked.intersects(pier)
                and base < elevation - SLAB_DEPTH_M
            ):
                supports.append((pier, base))
                break
        else:
            return ()
    return tuple(supports)


def _fit_concourse(
    route, area, area_claims, links, deck, platforms, ground, blocked, pavement
):
    floor = route.line.buffer(CONCOURSE_WIDTH_M / 2, cap_style="square").intersection(
        area
    )
    if floor.is_empty:
        return None
    tops = [float(deck.height(np.asarray(line.coords[-1]))) for _, line, _, _ in links]
    points = shapely.get_coordinates(shapely.segmentize(floor, 0.5))
    ceiling = np.min(deck.soffit(points)) - PEDESTRIAN_HEADROOM_M - 0.10
    level = min(min(tops) - CONCOURSE_DROP_M, ceiling)
    piers = shapely.union_all([pier for _, pier in viaduct_columns(deck)])
    keep = shapely.union_all(
        [
            pavement,
            *(platform.footprint for platform in platforms),
            piers,
        ]
    )
    ports = []
    for _, line, _, platform in links:
        for setback in (0, 0.12, 0.25, 0.50):
            port = _fit_upper_stair(
                substring(line, 0, line.length - setback), platform, deck, level
            )
            if (
                port is not None
                and deck.footprint.covers(port[2])
                and port[2].intersection(keep).area <= 1e-6
            ):
                ports.append(port)
                break
        else:
            return None
    stairs, landings, wells, mouths = zip(*ports, strict=True)
    cuts = shapely.union_all(wells, grid_size=1e-6)
    footprint = polygonal_area(
        floor.difference(
            shapely.union_all([flight.footprint for flight in stairs]), grid_size=1e-6
        )
    )
    if footprint.geom_type != "Polygon" or footprint.is_empty:
        return None
    samples = shapely.get_coordinates(shapely.segmentize(footprint, 0.5))
    if (
        np.min(deck.soffit(samples)) < level + PEDESTRIAN_HEADROOM_M
        or np.max(ground(samples)) > level - SLAB_DEPTH_M
        or any(
            not footprint.boundary.buffer(2e-6).covers(
                shapely.LineString(stair.ports[0].edge)
            )
            for stair in stairs
        )
    ):
        return None
    paths = []
    for (_, line, walk, _), mouth in zip(links, mouths, strict=True):
        through = shapely.LineString([mouth.centroid, shapely.Point(line.coords[-1])])
        paths.append(
            route_area(walk.line, WALK_WIDTH_M)
            .union(route_area(through, WALK_WIDTH_M))
            .intersection(deck.footprint)
        )
    if any(path.intersection(pavement).area > 1e-6 for path in paths):
        return None
    supports = _aisle_supports(
        route.line, footprint, ground, shapely.union_all([blocked, piers]), level
    )
    if not supports:
        return None
    claims = [(route.way, route.layer, footprint), *area_claims]
    for (mapped, _, walk, _), flight, landing, path in zip(
        links, stairs, landings, paths, strict=True
    ):
        panels = shapely.polygons(landing.vertices[landing.triangles, :2])
        built = shapely.union_all([flight.footprint, *panels])
        claims.extend(((mapped.way, mapped.layer, built), (walk.way, walk.layer, path)))
    return BusConcourse(
        footprint,
        level,
        (route.line,),
        stairs,
        landings,
        cuts,
        mouths,
        tuple(paths),
        supports,
        tuple(claims),
    )


def plan_bus_concourses(
    deck, platforms, features, ground, blocked, *, added_pavement=None
):
    pavement = shapely.union_all([deck.pavement, added_pavement])
    access = []
    used = shapely.Polygon()
    for route, area, area_claims, links in bus_access_routes(features, deck, platforms):
        item = _fit_concourse(
            route, area, area_claims, links, deck, platforms, ground, blocked, pavement
        )
        if item is None:
            continue
        footprint = item.footprint.union(item.openings)
        if not used.intersects(footprint):
            access.append(item)
            used = used.union(footprint)
    return tuple(access)


def draw_bus_concourse(meshes, concourse, *, connections=(), post_seats=None):
    slab(
        meshes,
        "bridge deck",
        concourse.footprint,
        concourse.height,
        SLAB_DEPTH_M,
        walk_surfaces=(("station terrazzo", concourse.footprint),),
    )
    for stair, landing in zip(concourse.stairs, concourse.landings, strict=True):
        draw_suspended_stair(meshes, stair, SLAB_DEPTH_M)
        solid = close_surface(landing, SLAB_DEPTH_M)
        meshes.add("station terrazzo", landing.vertices, landing.triangles)
        meshes.add(
            "bridge deck", solid.vertices, solid.triangles[len(landing.triangles) :]
        )
    contacts = [shapely.LineString(stair.ports[0].edge) for stair in concourse.stairs]
    edge_guards(
        meshes,
        concourse.footprint,
        concourse,
        (*contacts, *connections),
        all_edges=True,
    )
    draw_stair_guards(
        meshes,
        concourse.stairs,
        (),
        [*contacts, *concourse.mouths],
        compact=True,
        inset=0.12,
        post_seats=post_seats,
    )
    top = concourse.elevation - SLAB_DEPTH_M
    for pier, base in concourse.supports:
        slab(meshes, "bridge deck", pier, lambda xy: np.full(len(xy), top), top - base)
