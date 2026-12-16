"""Identify platform roof observations and retain their boarding geometry."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.architecture.transport.bridges import slab
from outshine.architecture.transport.elevated_rail import deck_rail_mode
from outshine.architecture.transport.platform_sources import platform_outlines
from outshine.architecture.transport.rail_approaches import rail_neighbors
from outshine.architecture.transport.rail_parameters import TRACK_HALF_WIDTH
from outshine.architecture.transport.route_class import NON_PUBLIC
from outshine.geometry.polygons import polygonal_area, polygons
from outshine.terrain.ground_surface import at_grade_width, path_width, route_area

MINIMUM_PLATFORM_OVERLAP = 0.6
MINIMUM_ROOF_ASPECT = 3.0
CLIPPED_EDGE_TOLERANCE_M = 0.20
SUPPORT_RADIUS = 0.16


@dataclass(frozen=True)
class PlatformCanopy:
    footprint: shapely.Polygon
    platform: shapely.Geometry
    roof_height: float
    rail_space: shapely.Geometry
    platform_layer: int
    side_walks: shapely.Geometry | None = None
    stair_bays: shapely.Geometry | None = None


def _alias(footprint, roof):
    if footprint.area <= 0 or not roof.footprint.intersects(footprint):
        return False
    shared = footprint.intersection(roof.footprint)
    if shared.area < 0.97 * footprint.area:
        return False
    edges = footprint.boundary.intersection(
        roof.footprint.boundary.buffer(CLIPPED_EDGE_TOLERANCE_M)
    )
    return edges.length >= 0.5 * footprint.length


def _parallel_offsets(tracks, footprint, width, span, centre, axis):
    vicinity = footprint.buffer(width)
    across = axis[::-1] * [-1, 1]
    for rail in tracks.geometries[tracks.query(footprint, "dwithin", width)]:
        for part in shapely.get_parts(rail.intersection(vicinity)):
            if part.geom_type != "LineString" or part.length < span / 2:
                continue
            points = shapely.get_coordinates(part)
            if abs((points[-1] - points[0]) @ axis) >= 0.75 * part.length:
                yield float(np.median((points - centre) @ across))


def _covered_platform(footprint, boarding, candidates):
    areas, layers = zip(*(boarding[index] for index in candidates), strict=True)
    covered = shapely.intersection(footprint, areas)
    sizes = shapely.area(covered)
    minimum = MINIMUM_PLATFORM_OVERLAP * footprint.area
    best = sizes.argmax()
    if sizes[best] >= minimum:
        return areas[best], layers[best]
    used = {layer for layer, size in zip(layers, sizes, strict=True) if size > 1e-6}
    if sizes.sum() < minimum or (len(used) > 1 and used != {0, 1}):
        return None
    combined = shapely.union_all(covered[sizes > 1e-6], grid_size=1e-6)
    if combined.geom_type == "Polygon" and combined.area >= minimum:
        return combined, max(used)
    return None


def _side_platform_access(features, footprint, platform, span, width):
    """Identify a public walk and any stair openings beneath its shelter."""
    walks, stairs = [], []
    longest = through = 0.0
    for name, geometry, tags in features:
        kind = tags.get("subclass")
        if (
            name != "transportation"
            or kind not in ("footway", "pedestrian", "steps")
            or not geometry.geom_type.endswith("LineString")
            or not geometry.intersects(footprint)
        ):
            continue
        if kind == "steps" and tags.get("level", 0) in (0, -1):
            stairs.append((geometry, path_width(tags)))
        walk_width = at_grade_width(tags)
        if not walk_width:
            continue
        walks.append(route_area(geometry, walk_width))
        if (
            kind == "steps"
            or tags.get("indoor")
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
        ):
            continue
        # Intersect each source line separately. Noding the entire collection
        # splits the through route at every stair landing.
        for line in shapely.get_parts(geometry):
            for part in shapely.get_parts(line.intersection(footprint)):
                longest = max(longest, part.length)
                if part.length >= 0.9 * span:
                    through = max(through, part.intersection(platform).length)
    if longest < span / 2:
        return None
    missing = footprint.difference(platform)
    bays = shapely.Polygon()
    if missing.area > 0.1 * footprint.area:
        if through < 0.9 * span or not stairs:
            return None
        flights = shapely.union_all([line for line, _ in stairs])
        reach = platform.buffer(width / 2)
        bays = shapely.union_all(
            [
                gap
                for gap in polygons(missing)
                if gap.intersection(flights).length >= width / 2
                and gap.intersection(reach).area >= 0.9 * gap.area
            ]
        )
        if missing.area - bays.area > 0.1 * footprint.area:
            return None
        # Ground fitting also cuts the landing out of the deck. Span its
        # entire width with the roof and keep the column seats outside.
        landings = shapely.union_all(
            [
                line.buffer(size / 2, cap_style="square").intersection(footprint)
                for line, size in stairs
                if line.intersects(bays)
            ]
        )
        walks.append(landings)
        bays = polygonal_area(
            bays.union(
                landings.buffer(CLIPPED_EDGE_TOLERANCE_M).intersection(footprint),
                grid_size=1e-6,
            )
        )
    return shapely.union_all(walks).intersection(footprint), bays


def platform_canopies(features, footprints, routes=None):
    boarding = [
        (p, tags.get("layer", 0))
        for name, geom, tags in features
        if name == "transportation"
        and tags.get("subclass") == "platform"
        and tags.get("layer", 0) >= 0
        and not tags.get("brunnel")
        and not tags.get("level")
        for p in platform_outlines(geom)
    ]
    platforms = shapely.STRtree([p for p, _ in boarding])
    if not len(platforms.geometries):
        return {}
    tracks = rail_neighbors(features)[1] if routes is None else shapely.STRtree(routes)
    elevated = shapely.STRtree(
        [
            part
            for name, geom, tags in features
            if name == "transportation"
            and deck_rail_mode(tags)
            and (tags.get("layer", 0) > 0 or tags.get("brunnel") == "bridge")
            for part in shapely.get_parts(geom)
            if part.geom_type == "LineString"
        ]
    )
    canopies = {}
    full_roofs = []
    for footprint, tags in sorted(footprints, key=lambda pair: -pair[0].area):
        roof_height = tags.get("render_height", 0)
        if tags.get("render_min_height", 0) != 0 or not 3.5 <= roof_height <= 7.0:
            continue
        candidates = platforms.query(footprint, "intersects")
        if not len(candidates):
            continue
        existing = next(
            (
                plan
                for plan in full_roofs
                if plan.roof_height == roof_height and _alias(footprint, plan)
            ),
            None,
        )
        if existing is not None:
            canopies[footprint] = existing
            continue
        covered = _covered_platform(footprint, boarding, candidates)
        if covered is None:
            continue
        match, layer = covered
        if layer and tags.get("building") not in (None, "yes", "roof", "train_station"):
            continue
        box = np.asarray(footprint.minimum_rotated_rectangle.exterior.coords)[:4]
        edges = np.diff(box[:3], axis=0)
        lengths = np.linalg.norm(edges, axis=1)
        span, width = max(lengths), min(lengths)
        if span < MINIMUM_ROOF_ASPECT * width:
            continue
        axis = edges[lengths.argmax()] / span
        centre = box.mean(axis=0)
        if (
            layer
            and next(
                _parallel_offsets(elevated, footprint, width, span, centre, axis), None
            )
            is not None
        ):
            continue
        parallel = tuple(
            _parallel_offsets(tracks, footprint, width, span, centre, axis)
        )
        edge = max(width / 2 - TRACK_HALF_WIDTH, width / 4)
        if not parallel:
            continue
        side_walks = bays = None
        if min(parallel) >= -edge or max(parallel) <= edge:
            if (
                layer
                or span < 8
                or width < 4
                or tags.get("building") not in (None, "yes", "roof", "train_station")
                or min(map(abs, parallel)) < edge
                or min(map(abs, parallel)) > width / 2 + TRACK_HALF_WIDTH
            ):
                continue
            access = _side_platform_access(features, footprint, match, span, width)
            if access is None:
                continue
            side_walks, bays = access
        nearby = tracks.geometries[tracks.query(footprint, "dwithin", TRACK_HALF_WIDTH)]
        # Reserve the end clearance too, or a walkway corner clips the terminal.
        rail_space = shapely.union_all(
            shapely.buffer(nearby, TRACK_HALF_WIDTH, join_style="mitre")
        ).intersection(footprint.buffer(TRACK_HALF_WIDTH))
        support_zone = footprint.intersection(match).difference(rail_space)
        if support_zone.buffer(-SUPPORT_RADIUS).is_empty:
            continue
        plan = PlatformCanopy(
            footprint, match, float(roof_height), rail_space, layer, side_walks, bays
        )
        full_roofs.append(plan)
        canopies[footprint] = plan
    return canopies


def _annex_outline(footprint, edges, tracks):
    contacts = edges.geometries[edges.query(footprint, "intersects")]
    shared = shapely.length(shapely.intersection(contacts, footprint.boundary))
    if not np.any(shared >= footprint.boundary.length / 4):
        return footprint
    near = tracks.geometries[tracks.query(footprint, "dwithin", TRACK_HALF_WIDTH)]
    if not len(near) or shapely.intersects(near, footprint).any():
        return footprint
    clear = shapely.union_all(
        shapely.buffer(near, TRACK_HALF_WIDTH, cap_style="flat", join_style="mitre"),
        grid_size=1e-6,
    )
    fitted = footprint.difference(clear, grid_size=1e-6)
    if fitted.geom_type == "Polygon" and fitted.area >= footprint.area / 2:
        return fitted
    return footprint


def fit_platform_annexes(features, footprints, canopies, routes):
    edges = shapely.STRtree(
        [
            plan.footprint.buffer(CLIPPED_EDGE_TOLERANCE_M)
            for plan in canopies
            if plan.platform_layer > 0
        ]
    )
    if not len(edges.geometries):
        return footprints
    tracks = rail_neighbors(features)[1] if routes is None else shapely.STRtree(routes)
    return tuple(
        (
            _annex_outline(footprint, edges, tracks)
            if footprint.area <= (2 * TRACK_HALF_WIDTH) ** 2
            and tags.keys() <= {"id", "render_height", "render_min_height"}
            and not tags.get("render_min_height")
            else footprint,
            tags,
        )
        for footprint, tags in footprints
    )


def _shelter_frames(outline, roof, walks, centre, along, across, span, width):
    """Keep the central supports clear of paths and boarding edges."""
    seats = outline.buffer(-1.2).difference(walks.buffer(SUPPORT_RADIUS + 0.25))
    deck = roof.buffer(-SUPPORT_RADIUS)
    count = max(2, int(np.ceil(span / 8)))
    frames = []
    for station in ((np.arange(count) + 0.5) / count - 0.5) * span:
        axis = centre + station * along
        if not deck.covers(shapely.Point(axis)):
            continue
        for offset in (0, -0.1, 0.1, -0.2, 0.2):
            point = shapely.Point(axis + offset * width * across)
            if seats.covers(point) and deck.covers(point):
                break
        else:
            return ()
        beam = shapely.LineString(axis + np.outer([-0.4, 0.4], width * across)).buffer(
            0.14, cap_style="flat"
        )
        beam = beam.intersection(roof)
        if beam.geom_type != "Polygon" or not beam.covers(point):
            return ()
        frames.append((point.buffer(SUPPORT_RADIUS, quad_segs=4), beam))
    return frames if len(frames) >= 2 else ()


def _stair_frames(roof, deck, walks, centre, along, across, span, width):
    """Shift supports along the roof to bridge stair openings."""
    seats = deck.buffer(-SUPPORT_RADIUS - 0.04).intersection(roof.buffer(-1.2))
    seats = seats.difference(walks.buffer(SUPPORT_RADIUS + 0.1))
    if seats.is_empty:
        return ()
    count = max(2, int(np.ceil(span / 8)))
    frames = []
    stations = []
    for station in ((np.arange(count) + 0.5) / count - 0.5) * span:
        axis = centre + station * along
        point = shapely.get_point(shapely.shortest_line(shapely.Point(axis), seats), -1)
        xy = np.array(point.coords[0])
        fitted = (xy - centre) @ along
        if stations and fitted - stations[-1] < 2:
            continue
        axis = centre + fitted * along
        beam = shapely.LineString(axis + np.outer([-0.4, 0.4], width * across)).buffer(
            0.14, cap_style="flat"
        )
        member = next(
            (p for p in polygons(beam.intersection(roof)) if p.covers(point)), None
        )
        if member is not None:
            stations.append(fitted)
            frames.append((point.buffer(SUPPORT_RADIUS, quad_segs=4), member))
    limits = (shapely.get_coordinates(roof) - centre) @ along
    if (
        len(frames) < 2
        or np.max(np.diff(stations)) > 16
        or stations[0] - limits.min() > 8
        or limits.max() - stations[-1] > 8
    ):
        return ()
    return frames


def _draw_shelter(meshes, outline, roof, platform, walks, height, over_stairs):
    # Anchor the frame spacing to the complete survey before the view clips it.
    box = shapely.get_coordinates(outline.minimum_rotated_rectangle)[:4]
    edges = np.diff(box[:3], axis=0)
    lengths = np.linalg.norm(edges, axis=1)
    span, width = max(lengths), min(lengths)
    if span < 8 or width < 4:
        return
    along = edges[lengths.argmax()] / span
    if along[np.argmax(abs(along))] < 0:
        along = -along
    across = along[::-1] * [-1, 1]
    centre = box.mean(axis=0)
    if over_stairs:
        frames = _stair_frames(
            roof, platform.footprint, walks, centre, along, across, span, width
        )
    else:
        frames = _shelter_frames(
            outline, roof, walks, centre, along, across, span, width
        )
    if not frames:
        return
    stations = (shapely.get_coordinates(roof) - centre) @ along
    ends = centre + np.outer([stations.min(), stations.max()], along)
    grade = np.diff(platform.heights(ends))[0] / np.ptp(stations)
    slope = grade * along + 0.02 * across
    samples = np.vstack(
        (
            shapely.get_coordinates(roof),
            shapely.get_coordinates(shapely.intersection(platform.breaks, roof)),
        )
    )
    datum = np.max(platform.heights(samples) - (samples - centre) @ slope)

    def top(xy):
        return datum + height + (xy - centre) @ slope

    depth = 0.40 if over_stairs else 0.24
    slab(meshes, "roof", roof, top, depth)

    def soffit(xy):
        return top(xy) - depth + 0.02

    for post, beam in frames:
        slab(meshes, "painted iron", beam, soffit, 0.34)
        xy = shapely.get_coordinates(post)
        length = np.max(top(xy) - platform.heights(xy)) - depth + 0.04
        slab(meshes, "painted iron", post, soffit, length)


def draw_side_platform_shelters(meshes, canopies, platforms):
    """Merge overlapping surveys before seating a roof on the fitted surface."""
    sides = [plan for plan in canopies if plan.side_walks is not None]
    if not sides:
        return
    walks = shapely.union_all([plan.side_walks for plan in sides])
    rails = shapely.union_all([plan.rail_space for plan in canopies])
    roofs = shapely.union_all(
        [plan.footprint for plan in sides], grid_size=1e-6
    ).difference(rails, grid_size=1e-6)
    bays = polygonal_area(shapely.union_all([plan.stair_bays for plan in sides]))
    for outline in polygons(roofs):
        height = min(
            plan.roof_height for plan in sides if plan.footprint.intersects(outline)
        )
        for platform in platforms:
            if not outline.intersects(platform.footprint):
                continue
            covered = platform.footprint
            if bays.intersects(outline):
                covered = polygonal_area(covered.union(bays, grid_size=1e-6))
            for roof in polygons(outline.intersection(covered, grid_size=1e-6)):
                if roof.intersects(walks):
                    _draw_shelter(
                        meshes,
                        outline,
                        roof,
                        platform,
                        walks,
                        height,
                        roof.intersection(bays).area > 0,
                    )
