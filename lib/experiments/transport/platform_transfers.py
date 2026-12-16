"""Probe shared lower passages and stair fits inside existing platform openings."""

import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import shapely
from outshine.architecture.buildings.platform_underpass import (
    COVER_M,
    HEADROOM_M,
    MARGIN_M,
    WALK_WIDTH_M,
)
from outshine.architecture.transport.platform_surfaces import (
    PLATFORM_NOSING_WIDTH_M,
    PLATFORM_WARNING_WIDTH_M,
)
from outshine.architecture.transport.route_class import NON_PUBLIC, route_storey
from outshine.architecture.transport.stairs import (
    GROUND_FLIGHT_LIMIT,
    GROUND_LANDING_M,
    fit_stairway_with_rest,
)
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.wall_ground import WallGround
from outshine.world.scene import prepare_view
from PIL import Image


def corridors(features):
    stairs, lower = set(), defaultdict(set)
    for layer, shape, tags in features:
        if layer != "transportation" or tags.get("class") != "path":
            continue
        if any(tags.get(key) in NON_PUBLIC for key in ("access", "foot")):
            continue
        kind = tags.get("subclass")
        storey, indoor = route_storey(tags)
        level = storey or str(tags.get("layer", 0))
        if (
            kind == "steps"
            and not storey
            and not tags.get("brunnel")
            and tags.get("layer") in (None, "", 0, "0", "0.0")
        ):
            target = stairs
        elif (indoor or tags.get("brunnel") == "tunnel") and kind in {
            "corridor",
            "footway",
            "path",
            "pedestrian",
        }:
            try:
                floor = float(level)
            except ValueError:
                continue
            if not np.isfinite(floor) or floor >= 0:
                continue
            target = lower[floor]
        else:
            continue
        target.update(
            part.normalize()
            for part in shapely.get_parts(shape)
            if part.geom_type == "LineString"
            and part.is_simple
            and not part.is_ring
            and part.length > 0
        )
    flights = shapely.STRtree(sorted(stairs, key=lambda g: g.wkb))
    for level, lines in sorted(lower.items()):
        area = shapely.union_all(
            shapely.buffer(sorted(lines, key=lambda g: g.wkb), WALK_WIDTH_M / 2)
        )
        for passage in shapely.get_parts(area):
            nearby = flights.query(passage, "intersects")
            if len(nearby) >= 2:
                yield level, passage, flights.geometries[np.sort(nearby)]


def candidates(features, platforms):
    slots = [
        (i, shapely.Polygon(ring))
        for i, platform in enumerate(platforms)
        for ring in platform.footprint.interiors
    ]
    if len(slots) < 2:
        return
    index = shapely.STRtree([hole for _, hole in slots])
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


def trial(slot, flight, platform, floor, passage, *, bed=None):
    """Size a replacement shaft and two flat landings before any terrain cuts."""
    edge = shapely.union_all(platform.boarding_edges)
    warning = edge.buffer(PLATFORM_NOSING_WIDTH_M + PLATFORM_WARNING_WIDTH_M)
    for start, end, along in _runs(slot, flight):
        landing = GROUND_LANDING_M * along
        upper = shapely.LineString([end, end + landing]).buffer(
            WALK_WIDTH_M / 2, cap_style="flat"
        )
        if not platform.footprint.union(slot).covers(upper):
            continue
        half = along[::-1] * [-1, 1] * WALK_WIDTH_M / 2
        exit_edge = shapely.LineString([end + landing - half, end + landing + half])
        if warning.intersects(upper) or not platform.footprint.covers(exit_edge):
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
        stair = fit_stairway_with_rest(
            shapely.LineString([start, end]),
            WALK_WIDTH_M,
            floor,
            top,
            "station terrazzo",
            rest_depth=GROUND_LANDING_M,
            max_risers=GROUND_FLIGHT_LIMIT,
        )
        if stair and slot.buffer(CONTACT_TOLERANCE_M).covers(stair.footprint):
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


def review(view):
    platforms = view.local.architecture.surface_platforms
    if "rail ballast" not in view.local:
        return
    if len(platforms) < 2:
        return
    vertices, faces = view.local["rail ballast"]
    bed = WallGround.from_triangles(vertices[faces])
    for group, (level, passage, entries) in enumerate(
        candidates(view.source.features, platforms)
    ):
        ceiling = bed.minimum(passage)
        if not np.isfinite(ceiling):
            continue
        floor = ceiling - COVER_M - HEADROOM_M
        results = [
            trial(slot, line, platforms[i], floor, passage, bed=bed)
            for i, slot, line in entries
        ]
        fitted = [i for i, result in enumerate(results) if result]
        _, links = shared_floor(passage, [results[i] for i in fitted])
        destinations = {
            fitted[i]: sorted({int(entries[fitted[j]][0]) for j in others})
            for i, others in links.items()
        }
        for index, ((i, slot, _), result) in enumerate(
            zip(entries, results, strict=True)
        ):
            yield {
                "group": group,
                "level": level,
                "platform": int(i),
                "linked_platforms": [j for j in destinations.get(index, ()) if j != i],
                "floor_m": round(floor, 3),
                "opening": slot.wkt,
                "stair": result[0].footprint.wkt if result else None,
                "risers": int(np.count_nonzero(np.diff(result[0].heights)))
                if result
                else None,
                "upper_infill_m2": round(result[2].intersection(slot).area, 4)
                if result
                else None,
                "lower_extension_m2": round(result[1].difference(passage).area, 4)
                if result
                else None,
                "lower": result[1].wkt if result else None,
                "upper": result[2].wkt if result else None,
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shot", type=Path)
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    args = parser.parse_args()
    with Image.open(args.shot) as image:
        params = json.loads(image.info["Outshine.Render"])
    cfg = params["config"] | {"source_cache": str(args.cache.resolve())}
    print(json.dumps(list(review(prepare_view(params["place"], cfg)))))


if __name__ == "__main__":
    main()
