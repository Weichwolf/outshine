"""Assemble closed slabs and edge guards for mapped bank-to-bank bridges."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely

from outshine.terrain.ground_surface import ROAD_WIDTH, path_material, route_area
from outshine.transport.bridge_junctions import bridge_routes
from outshine.transport.bridge_truss import draw_open_truss
from outshine.transport.passage_pavement import MAXIMUM_GRADE
from outshine.transport.road_grades import GRADE_LIMITS
from outshine.transport.water_span import (
    WaterSpan,
    crosses_water,
    fit_connected_span,
    solve_water_span,
)

STAIR_SOFFIT_THICKNESS = 0.40
SOFFIT_EDGE_MARGIN = 0.22
ROAD_GUARD_SHOULDER_M = 0.26


def cap_mesh(polygon, height):
    triangles = shapely.get_parts(shapely.constrained_delaunay_triangles(polygon))
    xy = np.array(
        [p.exterior.coords[:3] for p in shapely.orient_polygons(triangles)]
    ).reshape(-1, 2)
    return np.column_stack((xy, height(xy))), np.arange(len(xy)).reshape(-1, 3)


def slab_walls(meshes, material, polygon, height, thickness):
    for part in shapely.get_parts(shapely.orient_polygons(polygon)):
        for ring in (part.exterior, *part.interiors):
            xy = np.asarray(ring.coords)
            top = np.column_stack((xy, height(xy)))
            count = len(xy)
            a = np.arange(count - 1)
            sides = np.column_stack(
                (a, a + count, a + 1, a + 1, a + count, a + count + 1)
            )
            meshes.add(
                material,
                np.vstack((top, top - [0, 0, thickness])),
                sides.reshape(-1, 3),
            )


def slab(
    meshes,
    material,
    polygon,
    height,
    thickness,
    *,
    paved=None,
    pedestrian=None,
    recess=None,
):
    polygon = shapely.orient_polygons(polygon)
    top, faces = cap_mesh(polygon, height)
    surfaces = []
    remaining = polygon
    for surface, area in (("road", paved), ("paving", pedestrian)):
        if area is not None and not area.is_empty:
            assigned = remaining.intersection(area)
            remaining = remaining.difference(assigned)
            if assigned.area > 0:
                surfaces.append((surface, assigned))
    if not surfaces:
        meshes.add(material, top, faces)
    else:
        meshes.add(material, *cap_mesh(remaining, height))
        for surface, area in surfaces:
            meshes.add(surface, *cap_mesh(area, height))
    if recess is None or thickness <= STAIR_SOFFIT_THICKNESS:
        meshes.add(material, top - [0, 0, thickness], faces[:, ::-1])
        slab_walls(meshes, material, polygon, height, thickness)
        return
    shoulder = polygon.difference(recess)
    shallow = polygon.intersection(recess)
    slab_walls(meshes, material, polygon, height, STAIR_SOFFIT_THICKNESS)
    slab_walls(
        meshes,
        material,
        shoulder,
        lambda xy: height(xy) - STAIR_SOFFIT_THICKNESS,
        thickness - STAIR_SOFFIT_THICKNESS,
    )
    for area, depth in [(shoulder, thickness), (shallow, STAIR_SOFFIT_THICKNESS)]:
        vertices, triangles = cap_mesh(area, height)
        meshes.add(material, vertices - [0, 0, depth], triangles[:, ::-1])


def guard_segments(polygon, direction, access, water, *, carriageway=None):
    openings = shapely.union_all(access).buffer(2e-6)
    wet = water.difference(polygon).buffer(2e-6) if water is not None else None
    if wet is not None and carriageway is not None:
        wet = wet.difference(carriageway.buffer(2e-6))
    for ring in [polygon.exterior, *polygon.interiors]:
        rails = shapely.linestrings(list(pairwise(ring.coords)))
        if not openings.is_empty:
            rails = shapely.get_parts(shapely.difference(rails, openings))
        for rail in rails:
            if rail.geom_type != "LineString" or rail.is_empty:
                continue
            a, b = np.asarray(rail.coords)[[0, -1]]
            delta = b - a
            length = np.linalg.norm(delta)
            if abs(delta @ direction) >= 0.72 * length:
                yield rail
            elif wet is not None:
                for part in shapely.get_parts(rail.intersection(wet)):
                    if part.geom_type == "LineString" and not part.is_empty:
                        start, end = np.asarray(part.coords)[[0, -1]]
                        yield (
                            part if (end - start) @ delta > 0 else shapely.reverse(part)
                        )


def edge_guards(meshes, polygon, span, access=(), *, water=None, carriageway=None):
    for rail in guard_segments(
        polygon, span.direction, access, water, carriageway=carriageway
    ):
        length = rail.length
        if length < 0.16:
            continue
        a, b = np.asarray(rail.coords)[[0, -1]]
        delta = b - a
        # Move the rail just inside the walking edge.
        inset = np.array([-delta[1], delta[0]]) * (0.08 / length)
        start, end = a + inset, b + inset
        for rise in (0.55, 1.05):
            bar = shapely.LineString([start, end]).buffer(0.032, cap_style="flat")
            slab(
                meshes,
                "bridge metal",
                bar,
                lambda xy, h=rise: span.height(xy) + h,
                0.065,
            )
        divisions = max(1, int(np.ceil(length / 1.8)))
        for x, y in np.linspace(start, end, divisions + 1):
            post = shapely.box(x - 0.036, y - 0.036, x + 0.036, y + 0.036)
            slab(meshes, "bridge metal", post, lambda xy: span.height(xy) + 1.05, 1.05)


def opens_deck_side(edges, span):
    for edge in edges:
        for line in shapely.get_parts(edge):
            if line.geom_type != "LineString":
                continue
            sides = np.diff(np.asarray(line.coords), axis=0)
            length = np.linalg.norm(sides, axis=1)
            if np.any((length > 1e-6) & (abs(sides @ span.direction) >= 0.72 * length)):
                return True
    return False


@dataclass(frozen=True)
class WaterCrossing:
    footprint: shapely.Geometry
    span: WaterSpan
    pavement: shapely.Geometry
    layer: int
    bank_contact: shapely.Geometry | None = None
    pedestrian_paving: shapely.Geometry | None = None
    follows_path: bool = False
    outline_id: int | None = None
    stair_recess: shapely.Geometry | None = None
    inferred_carriageway: bool = False
    axis: shapely.LineString | None = None

    @property
    def requires_bank_fit(self):
        return self.follows_path or self.inferred_carriageway

    @property
    def thickness(self):
        if self.axis is not None:
            return float(np.clip(self.footprint.area / self.axis.length / 10, 0.4, 1.2))
        return min(3.2, self.span.length / 40)


def _mapped_walk_span(footprint, routes, other_modes, landings, water, height):
    if not footprint.intersects(water):
        return None
    if any(
        line.intersection(footprint).length > ROAD_WIDTH["path"] for line in other_modes
    ):
        return None
    matching = footprint.buffer(2e-6)
    candidates = {
        shapely.normalize(line): width
        for line, mode, width, _ in routes
        if mode == "pedestrian" and matching.covers(line) and crosses_water(line, water)
    }
    if len(candidates) != 1:
        return None
    ((line, width),) = candidates.items()
    ends = (line.coords[0], line.coords[-1])
    if not all(
        end in landings
        and shapely.dwithin(shapely.Point(end), footprint.boundary, width)
        for end in ends
    ):
        return None
    fitted = fit_connected_span(line, landings, width, water, height)
    if fitted is None or abs(fitted[1].grade) > MAXIMUM_GRADE:
        return None
    return line, fitted[1]


def _axis_spans(features, outlines, extent, water, height, exclude, owned, topology):
    endpoints, routes = topology
    ferry_routes = shapely.STRtree(
        [
            geometry
            for name, geometry, tags in features
            if name == "transportation" and tags.get("class") == "ferry"
        ]
    )
    for level, parts in sorted(routes.items()):
        occupied = shapely.union_all(
            [
                *(part for group in outlines.get(level, {}).values() for part in group),
                *(crossing.footprint for crossing in owned if crossing.layer == level),
            ]
        )
        candidates = (
            (line, mode, width, kind)
            for line, mode, width, kind in parts
            if mode in endpoints
            and line.coords[0] in endpoints[mode]
            and line.coords[-1] in endpoints[mode]
            and extent.covers(line)
            and water.intersects(line)
        )
        for line, mode, width, kind in sorted(
            candidates,
            key=lambda item: (item[1] == "pedestrian", shapely.normalize(item[0]).wkb),
        ):
            road = mode == "road"
            if road and not crosses_water(line, water):
                continue
            footprint = route_area(line, width)
            span = None if road else solve_water_span(footprint, (line,), water, height)
            follows_path = not road and span is None
            pavement = shapely.Polygon()
            if road or follows_path:
                fitted = fit_connected_span(line, endpoints[mode], width, water, height)
                if fitted is None:
                    continue
                axis, span = fitted
                footing = width + 2 * ROAD_GUARD_SHOULDER_M if road else width
                footprint = route_area(axis, footing)
                if road:
                    pavement = route_area(axis, width)
            if road and span.length < 0.95 * line.length:
                continue
            grade_limit = GRADE_LIMITS[kind] if road else MAXIMUM_GRADE
            if (
                footprint.geom_type != "Polygon"
                or not extent.covers(footprint)
                or (exclude is not None and exclude.covers(footprint))
                or occupied.intersection(footprint).area > 1e-6
                or (road and len(ferry_routes.query(footprint, "intersects")) > 0)
                or abs(span.grade) > grade_limit
            ):
                continue
            occupied = occupied.union(footprint)
            yield WaterCrossing(
                shapely.orient_polygons(footprint),
                span,
                pavement,
                level,
                follows_path=follows_path,
                inferred_carriageway=road,
            )


def owns_crossing_outline(footprint, layer, crossings, *, outline_id=None):
    area = footprint.area
    return area > 0 and any(
        crossing.layer == layer
        and (outline_id is None or crossing.outline_id in (None, outline_id))
        and crossing.footprint.intersection(footprint).area >= 0.8 * area
        for crossing in crossings
    )


def plan_water_crossings(features, extent, water, height, *, exclude=None, owned=()):
    if water.is_empty:
        return
    outlines = defaultdict(lambda: defaultdict(list))
    routes, lanes = defaultdict(list), defaultdict(list)
    pedestrian, cycleways = defaultdict(list), defaultdict(list)
    other_modes = defaultdict(list)
    for name, geom, prop in features:
        if name != "transportation":
            continue
        if (
            geom.geom_type.endswith("Polygon")
            and prop.get("class") == "path"
            and path_material(prop) == "paving"
        ):
            pedestrian[
                prop.get("layer", 1 if prop.get("brunnel") == "bridge" else None)
            ].append(shapely.make_valid(geom))
        if prop.get("brunnel") != "bridge":
            continue
        level = prop.get("layer", 1)
        if prop["class"] == "bridge" and geom.geom_type.endswith("Polygon"):
            outline = shapely.make_valid(geom)
            outline_id = prop.get("id")
            geometry_key = shapely.normalize(outline) if outline_id is None else None
            outlines[level][outline_id, geometry_key].append(outline)
        elif geom.geom_type.endswith("LineString"):
            kind = prop.get("class")
            if kind != "path":
                other_modes[level].append(geom)
            if kind in {"rail", "transit"} and prop.get("subclass") != "tram":
                continue
            routes[level].append(geom)
            if kind in ROAD_WIDTH and kind != "path":
                lanes[level].append((geom, ROAD_WIDTH[kind]))
            elif kind == "path" and prop.get("subclass") == "cycleway":
                cycleways[level].append(geom)
    spans = (
        (level, outline_id, pieces)
        for level, groups in outlines.items()
        for (outline_id, _), pieces in groups.items()
    )
    topology = bridge_routes(features)
    endpoints, bridge_axes = topology
    for level, outline_id, pieces in spans:
        for footprint in shapely.get_parts(shapely.union_all(pieces)):
            if footprint.geom_type != "Polygon" or not footprint.intersects(extent):
                continue
            if exclude is not None and exclude.covers(footprint):
                continue
            if owns_crossing_outline(footprint, level, owned, outline_id=outline_id):
                continue
            span = solve_water_span(footprint, routes[level], water, height)
            if span is None:
                fitted = _mapped_walk_span(
                    footprint,
                    bridge_axes.get(level, ()),
                    other_modes[level],
                    endpoints["pedestrian"],
                    water,
                    height,
                )
                if fitted is not None:
                    axis, profile = fitted
                    yield WaterCrossing(
                        shapely.orient_polygons(footprint),
                        profile,
                        shapely.Polygon(),
                        level,
                        pedestrian_paving=footprint,
                        follows_path=True,
                        outline_id=outline_id,
                        axis=axis,
                    )
                continue
            footprint = shapely.orient_polygons(footprint)
            paved = shapely.union_all(
                [
                    g.intersection(footprint).buffer(width / 2, cap_style="flat")
                    for g, width in lanes[level]
                    if g.intersects(footprint)
                ]
            ).intersection(footprint)
            matching = footprint.buffer(2e-6)
            walks = shapely.union_all(
                [
                    *pedestrian[level],
                    *(area for area in pedestrian[None] if matching.covers(area)),
                    *(
                        route_area(line, ROAD_WIDTH["path"])
                        for line in cycleways[level]
                        if line.intersects(footprint)
                    ),
                ]
            ).intersection(footprint)
            yield WaterCrossing(
                footprint,
                span,
                paved,
                level,
                pedestrian_paving=walks,
                outline_id=outline_id,
            )
    yield from _axis_spans(
        features,
        outlines,
        extent,
        water,
        height,
        exclude,
        owned,
        topology,
    )


def pier_positions(crossing):
    span = crossing.span
    axis = crossing.axis
    length = span.length if axis is None else axis.length
    width = crossing.footprint.area / length
    intervals = int(np.ceil(length / max(35.0, 3 * width)))
    for distance in np.linspace(0, length, intervals + 1)[1:-1]:
        if axis is None:
            xy = span.origin + distance * span.direction
            direction = span.direction
        else:
            xy = shapely.get_coordinates(axis.interpolate(distance))[0]
            before, after = shapely.get_coordinates(
                shapely.line_interpolate_point(axis, [distance - 0.1, distance + 0.1])
            )
            direction = (after - before) / np.linalg.norm(after - before)
        lateral = np.array([-direction[1], direction[0]])
        yield xy, width, lateral


def draw_water_crossings(
    meshes, crossings, water, height, approaches=(), *, walk_edges=None
):
    covered = defaultdict(list)
    for crossing in crossings:
        footprint, span = crossing.footprint, crossing.span
        pavement = shapely.union_all(
            [crossing.pavement, *(a.deck_contact for a in approaches if a.span is span)]
        )
        thickness = crossing.thickness
        slab(
            meshes,
            "bridge deck",
            footprint,
            span.height,
            thickness,
            paved=pavement,
            pedestrian=crossing.pedestrian_paving,
            recess=crossing.stair_recess,
        )
        access = () if walk_edges is None else walk_edges.get(id(span), ())
        if crossing.bank_contact is not None:
            access = (*access, crossing.bank_contact)
        if (
            crossing.axis is not None
            or opens_deck_side(access, span)
            or not draw_open_truss(meshes, footprint, span)
        ):
            edge_guards(
                meshes, footprint, span, access, water=water, carriageway=pavement
            )
        for xy, width, lateral in pier_positions(crossing):
            if not footprint.contains(shapely.Point(xy)) or not water.contains(
                shapely.Point(xy)
            ):
                continue
            pier = shapely.LineString(
                [xy - 0.22 * width * lateral, xy + 0.22 * width * lateral]
            ).buffer(min(2.0, 0.065 * width))
            if crossing.axis is not None and not footprint.covers(pier):
                continue
            top = lambda points, deck=span, offset=thickness - 0.03: (
                deck.height(points) - offset
            )
            bed = height(xy[None])[0]
            if not np.isfinite(bed):
                continue
            depth = max(1.0, float(top(xy) - bed) + 3.0)
            slab(meshes, "bridge deck", pier, top, depth)
        covered[crossing.layer].append(footprint)
    return {layer: shapely.union_all(parts) for layer, parts in covered.items()}
