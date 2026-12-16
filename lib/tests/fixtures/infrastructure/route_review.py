"""Replay pinned development geometry and screen support along observed route legs."""

import argparse
import json
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.tram_rails import (
    FLANGEWAY_DEPTH_M,
    RAIL_HEAD_RISE_M,
    RAIL_HEAD_SPACING_M,
)
from outshine.architecture.transport.viaducts import local_viaducts
from outshine.sources.tiles import acquire
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world import sources
from outshine.world.mesh import assemble, rehearse_hall
from shapely.ops import substring

from .bridge_review import (
    bridge_strip,
    covered_walk_grades,
    deck_geometry,
    outline_review,
)
from .catalog import CONTINENTS, family
from .stair_review import (
    bank_cycleway_review,
    bank_head_review,
    bank_turn_review,
    platform_stair_profile,
    river_walk_review,
    stair_profile,
)

HERE = Path(__file__).parent
ENDPOINT_TOLERANCE_M = 0.02
SAMPLE_SPACING_M = 0.5
RAIL_LEVEL_TOLERANCE_M = 0.05
MATERIALS = {
    "road": ("road", "unpaved road"),
    "rail": ("rail ballast",),
    "tram": ("tram slab",),
    "path": ("sidewalk", "unpaved path", "paving", "station terrazzo"),
    "steps": ("sidewalk", "paving", "station terrazzo"),
    "waterway": ("water",),
}


def _offline(spec, cache, *, pins, optional=False, **_):
    if spec[2] not in pins:
        raise ValueError(f"Unpinned {spec[0]} tile {spec[1]}")
    record = acquire(spec, cache, optional=optional, pins=pins)
    if record.get("sha256") != pins[spec[2]]:
        raise ValueError(f"Changed {spec[0]} tile {spec[1]}")
    return record


def _assemble(
    case,
    snapshot,
    pins,
    cache,
    *,
    planned_tunnels=None,
    planned_connections=None,
    revise_decks=None,
    automatic_overpasses=False,
    hall_selector=None,
):
    lat, lon = case["at"]
    radius = case["radius_m"]
    extent = shapely.box(-radius, -radius, radius, radius)
    with patch.object(sources, "acquire", partial(_offline, pins=pins)):
        source = sources.LocalScene(
            {"latitude": lat, "longitude": lon},
            snapshot,
            cache,
            radius,
            pins=pins,
            optimize_bridge_surfaces=False,
        )
        decks = local_viaducts(
            source.features,
            extent,
            source.covered_height,
            lower_context=lambda: source.road_bridge_context[1],
            suspension_designs=source.suspension_designs,
            datum=source.datum,
            project=source.metric,
            rail_courses=lambda: source.viaduct_rail_courses,
            water_bridge_profiles=source.water_bridge_profiles,
            bridge_context=lambda: source.viaduct_context,
        )
        planned = (
            () if planned_connections is None else planned_connections(source, decks)
        )
        extra = ()
        if revise_decks is not None:
            decks, extra = revise_decks(source, decks)
        roads = {}
        if planned_connections is not None or extra or not automatic_overpasses:
            roads["planned_road_connections"] = (*planned, *extra)
        build = assemble if hall_selector is None else partial(rehearse_hall, select=hall_selector)
        local = build(
            source,
            radius,
            decks,
            planned_road_tunnels=()
            if planned_tunnels is None
            else planned_tunnels(source),
            **roads,
        )
    return source, local


def _source_axes(case, features):
    observed = {(layer, way) for _, layer, way, _ in case["evidence"]}
    lines = defaultdict(set)
    for layer, geometry, tags in features:
        way = tags.get("id")
        if (layer, way) not in observed or not geometry.geom_type.endswith(
            "LineString"
        ):
            continue
        kind = family(layer, tags)
        surface = family(layer, tags | {"brunnel": None}) if kind == "bridge" else kind
        if surface == "rail" and tags.get("subclass") in {"tram", "light_rail"}:
            surface = tags["subclass"]
        lines[kind, surface, way, tags.get("layer", 0)].update(
            shapely.normalize(part)
            for part in shapely.get_parts(geometry)
            if part.length > ENDPOINT_TOLERANCE_M
        )
    return {
        key: tuple(
            shapely.get_parts(
                shapely.line_merge(
                    shapely.MultiLineString(sorted(parts, key=lambda part: part.wkb))
                )
            )
        )
        for key, parts in lines.items()
    }


def _observed_traces(axes, mode, layer, start, stop):
    for (kind, surface, way, source_layer), lines in axes.items():
        if kind != mode or layer != source_layer:
            continue
        for line in lines:
            if not (
                line.dwithin(start, ENDPOINT_TOLERANCE_M)
                and line.dwithin(stop, ENDPOINT_TOLERANCE_M)
            ):
                continue
            part = substring(line, line.project(start), line.project(stop))
            if part.geom_type == "LineString" and part.length > ENDPOINT_TOLERANCE_M:
                yield surface, way, part, line


def _support(trace, sampler, *, profile=False):
    spacing = 0.05 if profile else SAMPLE_SPACING_M
    stations = np.linspace(0.0, trace.length, 1 + int(np.ceil(trace.length / spacing)))
    xy = shapely.get_coordinates(shapely.line_interpolate_point(trace, stations))
    heights = sampler(xy)
    covered = np.isfinite(heights)
    transitions = np.flatnonzero(
        np.diff(np.r_[False, ~(covered[:-1] & covered[1:]), False])
    )
    longest = max(stations[transitions[1::2]] - stations[transitions[::2]], default=0.0)
    result = {
        "length_m": round(trace.length, 3),
        "samples": len(xy),
        "supported_samples": int(covered.sum()),
        "longest_support_gap_m": round(longest, 3),
    }

    if profile:
        result["max_sampled_grade"] = (
            round(float(np.max(abs(np.diff(heights) / np.diff(stations)))), 7)
            if covered.all()
            else None
        )
    return result


def _rail_support(support, surface, xy):
    # Ballast rises toward the groove floor as it meets a paved crossing.
    beds = []
    if surface != "tram":
        beds.append((MATERIALS["rail"], FLANGEWAY_DEPTH_M, RAIL_TOP_ABOVE_BED))
    if surface != "rail":
        beds.append((MATERIALS["tram"], RAIL_HEAD_RISE_M, RAIL_HEAD_RISE_M))
    rise = RAIL_HEAD_RISE_M if surface == "tram" else 0.0
    for materials in (MATERIALS["road"], MATERIALS["path"]):
        beds.append((materials, rise, rise))

    tangent = np.gradient(xy, axis=0)
    normal = tangent[:, ::-1] * [-1, 1]
    length = np.linalg.norm(normal, axis=1)
    located = length > 0
    normal[located] *= RAIL_HEAD_SPACING_M / (2 * length[located, None])
    levels = np.full(len(xy), -np.inf)
    for materials, low, high in beds:
        bed = support(materials, xy)
        active = located & np.isfinite(bed) & (bed > levels)
        if not active.any():
            continue
        axis, offset = xy[active], normal[active]
        floor = bed[active] + low - RAIL_LEVEL_TOLERANCE_M
        ceiling = bed[active] + high + RAIL_LEVEL_TOLERANCE_M
        left = support(("rail head",), axis - offset, ceiling=ceiling)
        right = support(("rail head",), axis + offset, ceiling=ceiling)
        supported = np.minimum(left, right) >= floor
        supported &= np.isclose(left, right, atol=2 * RAIL_LEVEL_TOLERANCE_M, rtol=0)
        levels[active] = np.where(supported, bed[active], levels[active])
    return levels


def _crossing_support(support, materials, xy):
    """Count a flush rail or groove only between two supported approaches."""
    levels = support(materials, xy)
    valid = np.isfinite(levels)
    gaps = np.flatnonzero(valid[:-2] & ~valid[1:-1] & valid[2:]) + 1
    if not len(gaps):
        return levels
    before, after = levels[gaps - 1], levels[gaps + 1]
    floor = np.maximum(before, after) - RAIL_LEVEL_TOLERANCE_M
    ceiling = np.minimum(before, after) + RAIL_LEVEL_TOLERANCE_M
    head = support(("rail head",), xy[gaps], ceiling=ceiling)
    groove = support(("tram flangeway",), xy[gaps], ceiling=ceiling - FLANGEWAY_DEPTH_M)
    surface = np.maximum(head, groove + FLANGEWAY_DEPTH_M)
    levels[gaps] = np.where(surface >= floor, surface, -np.inf)
    return levels


def _route_support(support, surface, xy):
    if surface in {"rail", "tram", "light_rail"}:
        return _rail_support(support, surface, xy)
    if surface in {"road", "path"}:
        return _crossing_support(support, MATERIALS[surface], xy)
    return support(MATERIALS[surface], xy)


def _sampler(mesh):
    samplers = {}

    def support(materials, xy, *, ceiling=None):
        heights = np.full(len(xy), -np.inf)
        for name in materials:
            if name not in mesh or not len(mesh[name][1]):
                continue
            if name not in samplers:
                samplers[name] = indexed_surface_elevations(mesh[name])
            np.maximum(heights, samplers[name](xy, ceiling=ceiling), out=heights)
        return heights

    return support


def _bridge_probe(mesh, case, trace, way, surface, layer):
    tags = next(
        tags
        for _, name, key, tags in case["evidence"]
        if name == "transportation" and key == way
    )
    # Source legs encode an omitted layer as zero. The generator defaults
    # a carried route to the first raised layer.
    deck_layer = layer if "layer" in tags else 1
    if surface not in MATERIALS and surface != "light_rail":
        return {"status": "unsupported bridge surface"}
    deck = deck_geometry(mesh, deck_layer, trace.buffer(2))
    sample = partial(_route_support, _sampler(deck), surface)
    result = _support(trace, sample, profile=True)
    result["deck_layer"] = deck_layer
    result["unfitted_overlap_m"] = round(
        shapely.union_all(
            [item.footprint for item in mesh.unfitted_routes if item.source_id == way]
        )
        .intersection(trace)
        .length,
        4,
    )
    if surface == "road":
        result["grade_limit"] = GRADE_LIMITS.get(tags["class"])
    if surface in ("road", "path"):
        result["strip"] = bridge_strip(
            mesh, trace, deck_layer, surface, MATERIALS[surface]
        )
    if surface == "path":
        routes = dict.fromkeys(
            walk.route
            for walk in getattr(mesh.architecture, "covered_walks", ())
            if walk.cover is not None
            and walk.properties.get("id") == way
            and walk.corridor.intersects(trace)
        )
        if routes:
            result["covered_routes"] = [
                {
                    "length_m": round(route.length, 4),
                    **covered_walk_grades(mesh, route, deck_layer, MATERIALS[surface]),
                    "strip": bridge_strip(
                        mesh, route, deck_layer, surface, MATERIALS[surface]
                    ),
                }
                for route in routes
            ]
    return result


def replay(case, *, snapshot, pins, cache, rail_journeys=False):
    row = {"id": case["id"], "family": case["family"]}
    try:
        if rail_journeys:
            from .rail_journeys import review

            return row | review(case, partial(_assemble, case, snapshot, pins, cache))
        source, mesh = _assemble(case, snapshot, pins, cache)
    except (ValueError, FileNotFoundError) as failure:
        return row | {"error": str(failure)}
    river_walks = [
        river_walk_review(mesh, deck, MATERIALS["path"])
        for deck in getattr(mesh.architecture, "pedestrian_overpasses", ())
        if deck.river_outline is not None
    ]
    if river_walks:
        row["river_walks"] = river_walks
    if rides := getattr(mesh.architecture, "bank_cycleways", ()):
        row["bank_cycleways"] = [
            bank_cycleway_review(mesh, ride, MATERIALS["path"]) for ride in rides
        ]
    if stairs := getattr(mesh.architecture, "bank_head_stairs", ()):
        row["bank_head_stairs"] = [
            bank_head_review(mesh, stair, source.features, MATERIALS["path"])
            for stair in stairs
        ]
    if turns := getattr(mesh.architecture, "stair_bank_turns", ()):
        row["stair_bank_turns"] = [
            bank_turn_review(mesh, turn, flight, MATERIALS["path"])
            for turn, flight in turns
        ]
    if stairs := getattr(mesh.architecture, "platform_side_stairs", ()):
        row["platform_stairs"] = [
            platform_stair_profile(mesh, stair, MATERIALS["path"]) for stair in stairs
        ]
    if unresolved := getattr(mesh.architecture, "unresolved_platform_stairs", ()):
        row["unresolved_platform_stairs"] = len(unresolved)
    axes = _source_axes(case, source.features)
    support = _sampler(mesh)
    if case["family"] == "bridge" and not case["links"]:
        return row | outline_review(case, source.features, mesh)
    legs = []
    for mode, a, b, _, _, layer in case["links"]:
        result = {"mode": mode, "source_layer": layer}
        if mode != "bridge" and mode not in MATERIALS:
            legs.append(result | {"status": "unsupported check"})
            continue
        start, stop = shapely.points(source.metric(*np.asarray((a, b)).T[::-1]))
        traces = []
        for surface, way, trace, axis in _observed_traces(
            axes, mode, layer, start, stop
        ):
            if mode == "bridge":
                probe = _bridge_probe(mesh, case, trace, way, surface, layer)
            else:
                probe = _support(trace, partial(_route_support, support, surface))
            if surface == "steps":
                # The pinned leg may start halfway up a continuous flight.
                probe["stair_axis"] = {"length_m": round(axis.length, 3)}
                radius = case["radius_m"]
                if shapely.box(-radius, -radius, radius, radius).covers(axis):
                    probe["stair_axis"].update(
                        stair_profile(mesh, axis, MATERIALS[surface])
                    )
                else:
                    probe["stair_axis"]["status"] = "outside review window"
            traces.append({"source_way": way, "surface": surface} | probe)
        status = "probed" if traces else "no observed trace"
        legs.append(result | {"status": status, "traces": traces})
    crossings = [
        {
            "walk_way": section.source
            if isinstance(section.source, (int, str))
            else None,
            "road_way": section.road if isinstance(section.road, (int, str)) else None,
            "centreline_grade": round(section.centreline_grade, 5),
        }
        for section in mesh.architecture.ground_crosswalks
    ]
    return row | {
        "faces": sum(len(faces) for _, faces in mesh.values()),
        "legs": legs,
        "crosswalks": crossings,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--family", action="append", default=[])
    parser.add_argument("--continent", choices=CONTINENTS, action="append", default=[])
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--rail-journeys", action="store_true")
    args = parser.parse_args()
    catalog = json.loads((HERE / "cases.json").read_text())
    cases = [
        case
        for case in catalog["cases"]
        if case["split"] == "development"
        and (not args.rail_journeys or case["family"] in {"turnout", "crossing"})
        and (not args.family or case["family"] in args.family)
        and (not args.continent or case["continent"] in args.continent)
        and (not args.case or case["id"] in args.case)
    ]
    if not cases or set(args.case) - {case["id"] for case in cases} or args.jobs < 1:
        parser.error("Select development cases and at least one worker")
    pins = {
        source["url"]: source["sha256"]
        for group in catalog["sources"].values()
        for source in group
    }
    run = partial(
        replay,
        snapshot=catalog["source_snapshot"],
        pins=pins,
        cache=args.cache,
        rail_journeys=args.rail_journeys,
    )
    errors = False
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for report in pool.map(run, cases):
            print(json.dumps(report), flush=True)
            errors |= "error" in report
    return int(errors)


if __name__ == "__main__":
    raise SystemExit(main())
