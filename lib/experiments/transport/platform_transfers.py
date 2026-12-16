"""Probe shared lower passages and stair fits at mapped platform openings."""

import argparse
import json
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import shapely
from outshine.architecture.buildings.platform_underpass import (
    BYPASS_WIDTH_M,
    COVER_M,
    FLIGHT_LENGTH_M,
    HEADROOM_M,
    MARGIN_M,
    WALK_WIDTH_M,
)
from outshine.architecture.buildings.station_flights import station_flight
from outshine.architecture.buildings.surface_platforms import PlatformLanding
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.platform_surfaces import (
    PLATFORM_NOSING_WIDTH_M,
    PLATFORM_WARNING_WIDTH_M,
)
from outshine.architecture.transport.road_grade_contacts import (
    pavement_edge_profile,
    surface_index,
)
from outshine.architecture.transport.route_class import NON_PUBLIC, route_storey
from outshine.architecture.transport.stairs import (
    GROUND_LANDING_M,
)
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.wall_ground import WallGround
from outshine.world.scene import prepare_view
from PIL import Image


def _public_paths(features):
    for layer, shape, tags in features:
        if layer != "transportation" or tags.get("class") != "path":
            continue
        if any(tags.get(key) in NON_PUBLIC for key in ("access", "foot")):
            continue
        for part in shapely.get_parts(shape):
            if (
                part.geom_type == "LineString"
                and part.is_simple
                and not part.is_ring
                and part.length > 0
            ):
                yield part.normalize(), tags


def passage_level(tags):
    storey, indoor = route_storey(tags)
    if not (indoor or tags.get("brunnel") == "tunnel") or tags.get("subclass") not in {
        "corridor",
        "footway",
        "path",
        "pedestrian",
    }:
        return
    try:
        floor = float(storey or str(tags.get("layer", 0)))
    except ValueError:
        return
    if np.isfinite(floor) and floor < 0:
        return floor


def corridors(features):
    stairs, lower = set(), defaultdict(set)
    for part, tags in _public_paths(features):
        kind = tags.get("subclass")
        storey, _ = route_storey(tags)
        if (
            kind == "steps"
            and not storey
            and not tags.get("brunnel")
            and tags.get("layer") in (None, "", 0, "0", "0.0")
        ):
            target = stairs
        elif (floor := passage_level(tags)) is not None:
            target = lower[floor]
        else:
            continue
        target.add(part)
    flights = shapely.STRtree(sorted(stairs, key=lambda g: g.wkb))
    for level, lines in sorted(lower.items()):
        # Keep the polygon chords outside the swept disc at rounded turns.
        quadrants = 8
        radius = WALK_WIDTH_M / (2 * np.cos(np.pi / (4 * quadrants)))
        area = shapely.union_all(
            shapely.buffer(
                sorted(lines, key=lambda g: g.wkb), radius, quad_segs=quadrants
            )
        )
        for passage in shapely.get_parts(area):
            nearby = flights.query(passage, "intersects")
            if len(nearby) >= 2:
                yield level, passage, flights.geometries[np.sort(nearby)]


def _openings(platforms):
    slots = [
        (i, shapely.Polygon(ring))
        for i, platform in enumerate(platforms)
        for ring in platform.footprint.interiors
    ]
    return slots, shapely.STRtree([hole for _, hole in slots])


def candidates(features, platforms):
    slots, index = _openings(platforms)
    if len(slots) < 2:
        return
    for level, passage, stairs in corridors(features):
        entries = {}
        for line in stairs:
            ends = shapely.points([line.coords[0], line.coords[-1]])
            inside = shapely.covers(passage, ends)
            if inside.sum() != 1:
                continue
            flight = line if inside[0] else line.reverse()
            for k in index.query(flight, "intersects"):
                i, slot = slots[k]
                overlap = slot.intersection(flight).length
                if overlap > line.length / 2 and (
                    k not in entries or overlap > entries[k][0]
                ):
                    entries[k] = overlap, i, slot, flight
        if len({i for _, i, _, _ in entries.values()}) >= 2:
            yield (
                level,
                passage,
                [(i, slot, flight) for _, i, slot, flight in entries.values()],
            )


def _paired_islands(features, platforms, slots, index):
    matches = defaultdict(dict)
    for line, tags in _public_paths(features):
        level, indoor = route_storey(tags)
        if tags.get("subclass") != "steps" or not indoor or level not in {"-1", "-1.0"}:
            continue
        for k in index.query(line, "intersects"):
            i, hole = slots[k]
            if line.intersection(hole).length > line.length / 2:
                matches[i].setdefault(k, set()).add(line)
    pairs = []
    for i, holes in sorted(matches.items()):
        if len(holes) != 2:
            continue
        a, b = sorted((slots[k][1] for k in holes), key=lambda g: g.wkb)
        axis = shapely.LineString([a.centroid, b.centroid])
        if axis.length < 2 * (FLIGHT_LENGTH_M + GROUND_LANDING_M):
            continue
        longitudinal = np.diff(axis.coords, axis=0)[0] / axis.length
        if not all(
            any(
                abs(np.subtract(line.coords[-1], line.coords[0]) @ longitudinal)
                > line.length / 2
                for line in lines
            )
            for lines in holes.values()
        ):
            continue
        island = shapely.Polygon(platforms[i].footprint.exterior)
        if island.covers(axis.buffer(WALK_WIDTH_M / 2)):
            pairs.append((i, axis, (a, b)))
    return pairs


def paired_plan(features, platforms):
    """Infer transverse passages between matching first-basement landings."""
    slots, index = _openings(platforms)
    pairs = _paired_islands(features, platforms, slots, index)
    if len(pairs) < 2:
        return
    first = pairs[0][1]
    direction = np.diff(first.coords, axis=0)[0] / first.length
    transverse = direction[::-1] * [-1, 1]
    pairs.sort(key=lambda pair: np.asarray(pair[1].centroid.coords[0]) @ transverse)
    centres = np.array([axis.centroid.coords[0] for _, axis, _ in pairs])
    for n, delta in enumerate(np.diff(centres, axis=0)):
        # Avoid joining separate stations or staggered groups end to end.
        if (
            np.linalg.norm(delta) > min(pairs[n][1].length, pairs[n + 1][1].length)
            or abs(delta @ direction) > delta @ transverse
        ):
            return
    rows = defaultdict(list)
    for i, axis, holes in pairs:
        for hole, other in (holes, holes[::-1]):
            along = (
                np.subtract(hole.centroid.coords[0], other.centroid.coords[0])
                / axis.length
            )
            if abs(along @ transverse) >= abs(along @ direction):
                return
            flight = shapely.LineString(
                [
                    axis.centroid,
                    np.asarray(hole.centroid.coords[0]) + along * FLIGHT_LENGTH_M,
                ]
            )
            run = next(_runs(hole, flight), None)
            if run is None:
                return
            start, end, _ = run
            length = max(np.linalg.norm(end - start), FLIGHT_LENGTH_M)
            centre = end - along * (length + GROUND_LANDING_M)
            rows[along @ direction > 0].append((centre, (i, hole, flight)))
    for side in sorted(rows):
        points, entries = zip(*rows[side], strict=True)
        spine = shapely.LineString(points)
        passage = spine.buffer(WALK_WIDTH_M / 2 + MARGIN_M)
        if spine.is_simple and not index.query(passage, "intersects").size:
            yield -1, passage, entries


def plans(features, platforms):
    mapped = list(candidates(features, platforms))
    if mapped:
        for plan in mapped:
            yield "mapped", plan
    else:
        for plan in paired_plan(features, platforms):
            yield "paired", plan


def _runs(slot, flight):
    low, high = np.array([flight.coords[0], flight.coords[-1]])
    along = high - low
    along /= np.linalg.norm(along)
    across = along[::-1] * [-1, 1]
    for shift in (0, (np.asarray(slot.centroid.coords[0]) - low) @ across):
        start = low + shift * across
        end = high + shift * across
        for side in (-1, 1):
            offset = side * WALK_WIDTH_M / 2 * across
            edge = shapely.LineString([start + offset, end + offset])
            segment = edge.intersection(slot)
            if segment.geom_type != "LineString" or segment.is_empty:
                break
            xy = np.array(segment.coords) - offset
            start, end = xy[0], xy[-1]
        else:
            yield start, end, along


def _shaft_runs(slot, flight, extend):
    for start, end, along in _runs(slot, flight):
        yield start, end, along
        if extend and np.linalg.norm(end - start) < FLIGHT_LENGTH_M:
            yield end - FLIGHT_LENGTH_M * along, end, along


def trial(slot, flight, platform, floor, passage, *, bed=None, extend=False):
    """Size a replacement shaft and two flat landings before any terrain cuts."""
    edge = shapely.union_all(platform.boarding_edges)
    warning = edge.buffer(PLATFORM_NOSING_WIDTH_M + PLATFORM_WARNING_WIDTH_M)
    usable = platform.footprint.union(slot).difference(warning)
    for start, end, along in _shaft_runs(slot, flight, extend):
        landing = GROUND_LANDING_M * along
        upper = shapely.LineString([end, end + landing]).buffer(
            WALK_WIDTH_M / 2, cap_style="flat"
        )
        if not usable.covers(upper):
            continue
        half = along[::-1] * [-1, 1] * WALK_WIDTH_M / 2
        exit_edge = shapely.LineString([end + landing - half, end + landing + half])
        if not platform.footprint.covers(exit_edge):
            continue
        if not passage.covers(shapely.Point(start - landing)):
            continue
        # Reserve room to turn from the flat landing into the lower passage.
        radius = WALK_WIDTH_M / 2 + MARGIN_M
        lower = (
            shapely.LineString([start, start - landing])
            .buffer(radius, cap_style="flat")
            .union(shapely.Point(start - landing).buffer(radius))
        )
        if (
            bed is not None
            and bed.minimum(lower) < floor + HEADROOM_M + COVER_M - CONTACT_TOLERANCE_M
        ):
            continue
        top = platform.heights(end[None])[0]
        if top <= floor:
            continue
        stair = station_flight(shapely.LineString([start, end]), floor, top)
        if stair is None:
            continue
        if extend:
            axis = shapely.LineString([start, end])
            if not usable.covers(axis.buffer(radius, cap_style="flat")):
                continue
            if not any(
                usable.covers(
                    axis.offset_curve(side * (radius + BYPASS_WIDTH_M / 2)).buffer(
                        BYPASS_WIDTH_M / 2, cap_style="square"
                    )
                )
                for side in (-1, 1)
            ):
                continue
        elif not slot.buffer(CONTACT_TOLERANCE_M).covers(stair.footprint):
            continue
        return stair, lower, upper


def shared_floor(passage, fits):
    """Find landing pairs reachable by a full-width disc on the proposed floor."""
    if not fits:
        return passage, {}
    proposed = shapely.union_all([passage, *(lower for _, lower, _ in fits)])
    shafts = shapely.union_all([stair.footprint for stair, _, _ in fits])
    floor = proposed.difference(shafts)
    centres = floor.buffer(-WALK_WIDTH_M / 2 + CONTACT_TOLERANCE_M)
    support = floor.buffer(CONTACT_TOLERANCE_M)
    shapely.prepare(support)
    components = shapely.STRtree(shapely.get_parts(centres))
    groups = defaultdict(list)
    for i, (stair, lower, _) in enumerate(fits):
        if not support.covers(lower):
            continue
        bottom, top = (np.asarray(port.point) for port in stair.ports)
        outward = bottom - top
        centre = bottom + outward * (WALK_WIDTH_M / 2 / np.linalg.norm(outward))
        for k in components.query(
            shapely.Point(centre), "dwithin", CONTACT_TOLERANCE_M
        ):
            groups[k].append(i)
    reachable = {
        i: [j for j in group if i != j] for group in groups.values() for i in group
    }
    return floor, reachable


def seated_deck(platform, openings):
    """Refill selected slots, cut fitted shafts and seat all lips on one deck."""
    deck = shapely.union_all([platform.footprint, *(slot for slot, _ in openings)])
    cuts = []
    landings = []
    for _, stair in openings:
        low, high = stair.ports
        direction = np.subtract(high.point, low.point)
        end = high.point + direction * (GROUND_LANDING_M / np.linalg.norm(direction))
        approach = shapely.LineString([high.point, end])
        if not deck.contains_properly(stair.footprint) or any(
            stair.footprint.intersects(g) for g in cuts
        ):
            return None
        cuts.append(stair.footprint)
        landings.append(
            PlatformLanding(high.edge, high.elevation, GROUND_LANDING_M, approach)
        )
    outline = deck.difference(shapely.union_all(cuts))
    supported = outline.buffer(CONTACT_TOLERANCE_M)
    if outline.geom_type != "Polygon" or not all(
        supported.covers(landing.approach.buffer(WALK_WIDTH_M / 2, cap_style="flat"))
        for landing in landings
    ):
        return None
    fitted = replace(
        platform, footprint=outline, landings=(*platform.landings, *landings)
    )
    return patch_mesh(
        outline, fitted.heights, np.zeros(2), WALK_WIDTH_M / 2, breaks=fitted.breaks
    )


def edge_errors(mesh, openings):
    if mesh is None:
        return [None] * len(openings)
    index = surface_index(mesh)
    errors = []
    for _, stair in openings:
        top = stair.ports[1]
        profile = pavement_edge_profile(mesh, index, shapely.LineString(top.edge))
        errors.append(
            None
            if profile is None
            else float(np.max(np.abs(np.asarray(profile.coords)[:, 2] - top.elevation)))
        )
    return errors


@dataclass
class Transfer:
    source: str
    level: float
    floor: float
    footprint: shapely.Geometry
    passage: shapely.Geometry
    entries: tuple
    results: list
    destinations: dict


def fitted_passages(view):
    platforms = view.local.architecture.surface_platforms
    if "rail ballast" not in view.local:
        return
    if len(platforms) < 2:
        return
    vertices, faces = view.local["rail ballast"]
    bed = WallGround.from_triangles(vertices[faces])
    for source, (level, passage, entries) in plans(view.source.features, platforms):
        ceiling = bed.minimum(passage)
        if not np.isfinite(ceiling):
            continue
        floor = ceiling - COVER_M - HEADROOM_M
        results = [
            trial(
                slot,
                line,
                platforms[i],
                floor,
                passage,
                bed=bed,
                extend=source == "paired",
            )
            for i, slot, line in entries
        ]
        fitted = [i for i, result in enumerate(results) if result]
        footprint, links = shared_floor(passage, [results[i] for i in fitted])
        destinations = {
            fitted[i]: sorted({int(entries[fitted[j]][0]) for j in others})
            for i, others in links.items()
        }
        yield Transfer(
            source,
            level,
            floor,
            footprint,
            passage,
            tuple(entries),
            results,
            destinations,
        )


def review(view):
    platforms = view.local.architecture.surface_platforms
    reports = []
    contacts = defaultdict(list)
    for group, transfer in enumerate(fitted_passages(view)):
        for index, ((i, slot, _), result) in enumerate(
            zip(transfer.entries, transfer.results, strict=True)
        ):
            report = {
                "group": group,
                "source": transfer.source,
                "seated_edge_error_m": None,
                "unseated_edge_error_m": round(
                    float(
                        np.max(
                            np.abs(
                                platforms[i].heights(result[0].ports[1].edge)
                                - result[0].ports[1].elevation
                            )
                        )
                    ),
                    6,
                )
                if result
                else None,
                "shaft_infill_m2": round(slot.difference(result[0].footprint).area, 4)
                if result
                else None,
                "shaft_extension_m2": round(
                    result[0].footprint.difference(slot).area, 4
                )
                if result
                else None,
                "level": transfer.level,
                "platform": int(i),
                "linked_platforms": [
                    j for j in transfer.destinations.get(index, ()) if j != i
                ],
                "floor_m": round(transfer.floor, 3),
                "opening": slot.wkt,
                "stair": result[0].footprint.wkt if result else None,
                "risers": int(np.count_nonzero(np.diff(result[0].heights)))
                if result
                else None,
                "upper_infill_m2": round(result[2].intersection(slot).area, 4)
                if result
                else None,
                "lower_extension_m2": round(
                    result[1].difference(transfer.passage).area, 4
                )
                if result
                else None,
                "lower": result[1].wkt if result else None,
                "upper": result[2].wkt if result else None,
            }
            reports.append(report)
            if result:
                contacts[i].append((report, (slot, result[0])))
    for i, platform_contacts in contacts.items():
        records, openings = zip(*platform_contacts, strict=True)
        mesh = seated_deck(platforms[i], openings)
        for report, error in zip(records, edge_errors(mesh, openings), strict=True):
            report["seated_edge_error_m"] = error
    yield from reports


def shot_view(description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("shot", type=Path)
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    args = parser.parse_args()
    with Image.open(args.shot) as image:
        params = json.loads(image.info["Outshine.Render"])
    cfg = params["config"] | {"source_cache": str(args.cache.resolve())}
    return prepare_view(params["place"], cfg)


if __name__ == "__main__":
    print(json.dumps(list(review(shot_view(__doc__)))))
