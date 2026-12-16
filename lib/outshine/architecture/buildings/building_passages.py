"""Recover covered pedestrian connections from mapped tunnel and approach segments."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.architecture.transport.footway_joins import public_footway
from outshine.architecture.transport.route_class import NON_PUBLIC
from outshine.geometry.polygons import polygons
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import at_grade_width, route_area

from .building_footprints import building_footprint_omission
from .structures import suppressed

JOIN_TOLERANCE_M = 0.6
PORTAL_OVERLAP_M = 0.9
PORTAL_WIDTH_M = 2.4
GROUND_CEILING_M = 2.6
VAULT_RISE_M = 0.85
VAULT_HEIGHT_M = 3.0
VAULT_SLAB_M = 0.4
MIN_PASSAGE_BUILDING_M = VAULT_HEIGHT_M + VAULT_SLAB_M


def passage_axis(passage):
    xy = shapely.get_coordinates(passage.route)
    origin, end = xy[[0, -1]]
    baseline = end - origin
    length = np.linalg.norm(baseline)
    if length < PORTAL_WIDTH_M:
        return
    along = baseline / length
    normal = np.array([-along[1], along[0]])
    if np.max(np.abs((xy - origin) @ normal)) > 1e-6:
        return
    return origin, end, along, normal


def vault_profile(crown):
    radius = PORTAL_WIDTH_M / 2
    angle = np.linspace(-np.pi / 2, np.pi / 2, 25)
    radial = np.column_stack((np.sin(angle), np.cos(angle)))
    inner = radial * [radius, VAULT_RISE_M] + [0, crown - VAULT_RISE_M]
    return inner, radial


def vault_panels(passage, cut, crown):
    if not passage.vault:
        return
    frame = passage_axis(passage)
    if frame is None:
        return
    origin, end, along, normal = frame
    lateral, elevation = vault_profile(crown)[0].T
    start = origin - PORTAL_OVERLAP_M * along
    stop = end + PORTAL_OVERLAP_M * along
    for lo, hi, lo_z, hi_z in zip(
        lateral[:-1], lateral[1:], elevation[:-1], elevation[1:], strict=True
    ):
        panel = shapely.Polygon(
            [
                start + lo * normal,
                stop + lo * normal,
                stop + hi * normal,
                start + hi * normal,
            ]
        )
        slope = (hi_z - lo_z) / (hi - lo)
        yield cut.intersection(panel), normal, lo_z, (origin @ normal + lo), slope


@dataclass(frozen=True)
class WalkCover:
    footprint: shapely.Geometry
    floor: SurfaceSampler
    width_m: float


@dataclass(frozen=True)
class BuildingPassage:
    route: shapely.LineString
    corridor: shapely.Polygon
    properties: dict
    floor_m: float
    crown_m: float
    vault: bool = True
    cover: WalkCover | None = None
    ground_axis: shapely.LineString | None = None
    ground_branches: tuple[shapely.LineString, ...] = ()
    floor_lighting: bool = False

    @property
    def at_ground(self):
        return self.ground_axis is not None or bool(self.ground_branches)


def _passage_cuts(transport, footprints, extent):
    tunnels = [
        (g, t)
        for g, t in transport
        if t.get("class") == "path" and t.get("brunnel") == "tunnel"
    ]
    if not footprints or not tunnels:
        return
    buildings = shapely.STRtree(footprints)
    walks = shapely.STRtree(
        [
            line
            for geometry, tags in transport
            if tags.get("class") == "path" and at_grade_width(tags)
            for line in shapely.get_parts(geometry)
            if line.geom_type == "LineString"
        ]
    )
    for geometry, tags in tunnels:
        for line in shapely.get_parts(geometry.intersection(extent)):
            if line.geom_type != "LineString" or line.length < PORTAL_WIDTH_M:
                continue
            xy = shapely.get_coordinates(shapely.remove_repeated_points(line))
            ends = xy[[0, -1]]
            contacts, _ = walks.query(shapely.points(ends), "dwithin", JOIN_TOLERANCE_M)
            if len(np.unique(contacts)) != 2:
                continue
            directions = ends - xy[[1, -2]]
            exterior = ends + PORTAL_OVERLAP_M * (
                directions / np.linalg.norm(directions, axis=1)[:, None]
            )
            if buildings.query(shapely.points(exterior), "intersects").size:
                continue
            for footprint in buildings.geometries[buildings.query(line, "intersects")]:
                if not footprint.buffer(JOIN_TOLERANCE_M).covers(line):
                    continue
                corridor = route_area(
                    shapely.LineString(np.vstack([exterior[0], xy, exterior[1]])),
                    PORTAL_WIDTH_M,
                )
                yield footprint, line, corridor, tags


def passage_wings(footprints, transport, extent):
    """Infer missing parts only where a connected walk passes through a hidden outline."""
    parents = [
        shape
        for shape, tags in footprints
        if suppressed(tags)
        and not tags.get("render_min_height")
        and tags.get("render_height", 0) > MIN_PASSAGE_BUILDING_M
    ]
    if not parents:
        return
    parts = shapely.STRtree(
        [shape for shape, tags in footprints if not suppressed(tags)]
    )
    routes = {}
    for parent, line, corridor, _ in _passage_cuts(transport, parents, extent):
        # A clipped endpoint cannot establish a portal. Existing parts own their cuts.
        if extent.covers(corridor) and not len(parts.query(corridor, "intersects")):
            routes.setdefault(parent, []).append(line)
    if not routes:
        return
    ground = [(g, width) for g, tags in transport if (width := at_grade_width(tags))]
    axes = shapely.STRtree([g for g, _ in ground])
    claimed = []
    for parent, tags in footprints:
        if parent not in routes:
            continue
        occupied = list(parts.geometries[parts.query(parent, "intersects")])
        occupied.extend(wing for wing in claimed if parent.intersects(wing))
        for index in axes.query(parent, "intersects"):
            axis, width = ground[index]
            for part in shapely.get_parts(axis):
                if part.intersection(parent).length > JOIN_TOLERANCE_M:
                    occupied.append(route_area(part, width))
        remainder = parent.difference(shapely.union_all(occupied))
        for wing in polygons(remainder):
            tolerance = wing.buffer(JOIN_TOLERANCE_M)
            if not any(tolerance.covers(line) for line in routes[parent]):
                continue
            if building_footprint_omission(wing, tags) is not None:
                continue
            claimed.append(wing)
            yield wing, {key: value for key, value in tags.items() if key != "hide_3d"}


def ground_passages(transport, roofs, extent, height, occupied, water):
    """Follow public ground-floor through routes with two outdoor connections."""
    walks = [
        (part, tags, width)
        for geometry, tags in transport
        if tags.get("class") == "path"
        and tags.get("access") not in NON_PUBLIC
        and tags.get("foot") not in NON_PUBLIC
        and (width := at_grade_width(tags))
        for part in shapely.get_parts(geometry)
        if not part.is_empty
    ]
    axes = [
        (i, line, tags, width)
        for i, (line, tags, width) in enumerate(walks)
        if public_footway(tags)
        and tags.get("level") in (0, "0")
        and line.geom_type == "LineString"
        and len(line.coords) == 2
        and width <= PORTAL_WIDTH_M
    ]
    if not walks or not roofs:
        return
    buildings = shapely.STRtree(list(roofs))
    paths = shapely.STRtree([line for line, _, _ in walks])
    claimed = set(occupied)
    for i, line, tags, width in axes:
        if not extent.covers(line):
            continue
        ends = shapely.get_point(line, [0, -1])
        if any(not any(j != i for j in paths.query(pt, "intersects")) for pt in ends):
            continue
        hits = buildings.query(line, "intersects")
        if len(hits) != 1:
            continue
        footprint = buildings.geometries[hits[0]]
        if footprint in claimed:
            continue
        span = footprint.intersection(line)
        if span.geom_type != "LineString" or span.length < PORTAL_WIDTH_M:
            continue
        xy = np.asarray(span.coords)
        if len(xy) != 2 or np.min(shapely.distance(ends, span)) < 2 * width:
            continue
        along = (xy[1] - xy[0]) / span.length
        corridor = route_area(
            shapely.LineString(xy + np.array([[-1], [1]]) * PORTAL_OVERLAP_M * along),
            width,
        )
        if not extent.covers(corridor) or (
            water is not None and corridor.intersects(water)
        ):
            continue
        if len(buildings.query(corridor, "intersects")) != 1 or any(
            j != i for j in paths.query(corridor, "intersects")
        ):
            continue
        # Both sides must remain supported. Reject grazes and side openings.
        if len(list(polygons(footprint.difference(corridor)))) != 2:
            continue
        samples = shapely.get_coordinates(shapely.segmentize(corridor.boundary, 1))
        z = height(samples)
        if not np.isfinite(z).all():
            continue
        claimed.add(footprint)
        yield (
            footprint,
            BuildingPassage(
                span,
                corridor,
                tags,
                float(z.min()),
                float(z.max()) + GROUND_CEILING_M,
                vault=False,
                ground_axis=line,
            ),
        )

    yield from _stair_halls(walks, paths, buildings, extent, height, claimed, water)


def _hall_entry(walks, paths, buildings, arms):
    """Require a public approach to another walk outside all host buildings."""
    for i, part in arms:
        line, tags, width = walks[i]
        if not public_footway(tags) or part.length < PORTAL_WIDTH_M:
            continue
        for end in shapely.get_parts(line.boundary):
            if end.distance(part) < 2 * width or len(
                buildings.query(end, "intersects")
            ):
                continue
            if any(j != i for j in paths.query(end, "dwithin", JOIN_TOLERANCE_M)):
                return part, tags
    return None


def _connected_stairs(walks, arms, block):
    paths = [part for i, part in arms if public_footway(walks[i][1])]
    if not paths:
        return False
    # Interior crossings alone cannot join footways on different floors.
    reached = [paths.pop()]
    for path in reached:
        for other in paths.copy():
            if (
                path.boundary.dwithin(other, JOIN_TOLERANCE_M)
                or other.boundary.dwithin(path, JOIN_TOLERANCE_M)
                or set(path.coords).intersection(other.coords)
            ):
                reached.append(other)
                paths.remove(other)
    if paths:
        return False
    heads = []
    for i, _ in arms:
        line, tags, _ = walks[i]
        if tags.get("subclass") != "steps":
            continue
        # A stair must meet the walk at its endpoint, not in mid-flight.
        ends = [
            point
            for point in shapely.get_parts(line.boundary)
            if block.contains(point)
            and point.distance(block.boundary) > JOIN_TOLERANCE_M
            and any(point.dwithin(path, JOIN_TOLERANCE_M) for path in reached)
        ]
        if not ends:
            return False
        heads.extend(ends)
    return len(heads) >= 2 and any(
        not head.dwithin(heads[0], JOIN_TOLERANCE_M) for head in heads[1:]
    )


def _stair_halls(walks, paths, buildings, extent, height, claimed, water):
    """Keep connected public stair heads open inside a ground-floor walk network."""
    groups = {}
    for i, (line, tags, width) in enumerate(walks):
        if (
            tags.get("level") not in (0, "0")
            or line.geom_type != "LineString"
            or not (tags.get("subclass") == "steps" or public_footway(tags))
            or width > PORTAL_WIDTH_M
        ):
            continue
        for index in buildings.query(line, "intersects"):
            block = buildings.geometries[index]
            if block in claimed:
                continue
            part = line.intersection(block)
            if part.geom_type == "LineString" and part.length >= JOIN_TOLERANCE_M:
                groups.setdefault(block, []).append((i, part))

    for block, arms in groups.items():
        if sum(walks[i][1].get("subclass") == "steps" for i, _ in arms) < 2:
            continue
        entry = _hall_entry(walks, paths, buildings, arms)
        if entry is None or not _connected_stairs(walks, arms, block):
            continue
        main, tags = entry
        # Square pads need the outside corner. Limit acute mitres to
        # the radius of the circumscribed circle of a square landing.
        corridor = shapely.union_all(
            [
                part.buffer(
                    walks[i][2] / 2,
                    cap_style="square",
                    join_style="mitre",
                    mitre_limit=np.sqrt(2),
                )
                for i, part in arms
            ]
        )
        if (
            corridor.geom_type != "Polygon"
            or not extent.covers(corridor)
            or (water is not None and corridor.intersects(water))
        ):
            continue
        piers = list(polygons(block.difference(corridor)))
        if len(piers) < 2 or any(
            pier.buffer(-JOIN_TOLERANCE_M / 2).is_empty for pier in piers
        ):
            continue
        samples = shapely.get_coordinates(shapely.segmentize(corridor.boundary, 1))
        z = height(samples)
        if not np.isfinite(z).all():
            continue
        yield (
            block,
            BuildingPassage(
                main,
                corridor,
                tags,
                float(z.min()),
                float(z.max()) + GROUND_CEILING_M,
                vault=False,
                ground_branches=tuple(part for _, part in arms),
            ),
        )


def stair_continuations(passages, roofs, flights, extent, water):
    """Carry public stair halls through adjoining volumes along fitted flights."""
    halls = [
        (block, item)
        for block, group in passages.items()
        for item in group
        if item.ground_branches
    ]
    if not halls or not flights:
        return
    buildings = shapely.STRtree(list(roofs))
    tol = CONTACT_TOLERANCE_M
    groups = {}
    for flight in flights:
        axis, tags = flight.axis, flight.tags
        if (
            tags.get("level") not in (0, "0")
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or not (width := at_grade_width(tags))
            or width > PORTAL_WIDTH_M
        ):
            continue
        # Stair axes have already been snapped to the construction grid.
        # A passing flight must not claim an unrelated walk in the hall.
        if not any(
            block.contains(end)
            and any(
                part.dwithin(end, tol) and axis.buffer(tol).covers(part)
                for part in hall.ground_branches
            )
            for block, hall in halls
            for end in shapely.get_parts(axis.boundary)
        ):
            continue
        for i in buildings.query(axis, "intersects"):
            block = buildings.geometries[i]
            existing = passages.get(block, ())
            if any(item.ground_axis is None for item in existing):
                continue
            part = axis.intersection(block)
            if part.geom_type != "LineString" or part.length < JOIN_TOLERANCE_M:
                continue
            stair = flight.stair
            hit = shapely.intersects(stair.treads, block)
            if not hit.any():
                continue
            opening = part.buffer(
                width / 2, cap_style="square", join_style="mitre", mitre_limit=2
            )
            groups.setdefault(block, []).append(
                (part, opening, stair.heights[hit], tags)
            )

    for block, arms in groups.items():
        existing = shapely.union_all(
            [item.corridor for item in passages.get(block, ())]
        )
        openings = shapely.union_all([opening for _, opening, _, _ in arms])
        # Carry thin perimeter remnants above the opening. Check all
        # cuts together so at least one supporting wall remains.
        piers = list(polygons(block.difference(openings.union(existing))))
        weak = [pier for pier in piers if pier.buffer(-JOIN_TOLERANCE_M / 2).is_empty]
        if len(weak) == len(piers):
            continue
        if weak:
            openings = openings.union(
                shapely.union_all(weak).buffer(tol, join_style="mitre")
            )
        if (
            not extent.covers(openings)
            or openings.intersects(existing)
            or (water is not None and openings.intersects(water))
        ):
            continue
        for area in polygons(openings):
            members = [
                (line, z, tags) for line, _, z, tags in arms if area.covers(line)
            ]
            if not members:
                continue
            branches = tuple(line for line, _, _ in members)
            heights = np.concatenate([z for _, z, _ in members])
            yield (
                block,
                BuildingPassage(
                    max(branches, key=lambda line: line.length),
                    area,
                    members[0][2],
                    float(heights.min()),
                    float(heights.max()) + GROUND_CEILING_M,
                    vault=False,
                    ground_branches=branches,
                ),
            )


def building_passages(transport, footprints, extent, height):
    passages = {}
    for footprint, line, corridor, tags in _passage_cuts(transport, footprints, extent):
        floor_tags = tags | {"brunnel": None, "layer": 0}
        samples = shapely.get_coordinates(
            shapely.segmentize(shapely.GeometryCollection([line, corridor.boundary]), 1)
        )
        elevations = height(samples)
        passages.setdefault(footprint, []).append(
            BuildingPassage(
                line,
                corridor,
                floor_tags,
                float(elevations.min()),
                float(elevations.max()) + VAULT_HEIGHT_M,
            )
        )
    return passages
