"""Combine compatible low building masses before fitting their envelopes."""

from collections import defaultdict

import shapely

from outshine.contracts import SourceFeature

from .building_footprints import BuildingFootprintAlias
from .building_foundations import SINK_M, building_foundations
from .entrances import LOW_FRONT_MAX_HEIGHT_M

PLAIN_TAGS = frozenset({"id", "render_height", "render_min_height"})


def _eligible(footprint, tags, foundation):
    return (
        foundation is not None
        and foundation.apron_m > 0
        and tags.get("id")
        and tags.keys() <= PLAIN_TAGS
        and 0 < tags["render_height"] <= LOW_FRONT_MAX_HEIGHT_M
        and not footprint.interiors
    )


def _attachments(footprints, foundations):
    candidates = [
        (polygon, tags)
        for polygon, tags in footprints
        if _eligible(polygon, tags, foundations.get(polygon))
    ]
    if not candidates:
        return
    shapes, tags = zip(*candidates, strict=True)
    areas = shapely.area(shapes)
    tree = shapely.STRtree(shapes)
    annexes, hosts = tree.query(shapes, "touches")
    matches = defaultdict(list)
    for a, b in zip(annexes, hosts, strict=True):
        if tags[a] != tags[b] or 3 * areas[a] > areas[b]:
            continue
        annex, host = shapes[a], shapes[b]
        shared = annex.intersection(host).length
        if 5 * shared >= annex.length:
            matches[a].append((b, shared))
    by_host = defaultdict(list)
    for a, receivers in matches.items():
        if len(receivers) != 1:
            continue
        ((receiver, shared),) = receivers
        if receiver not in matches:
            by_host[receiver].append((a, shared))
    for b, options in by_host.items():
        for a, _ in sorted(
            options, key=lambda row: (-row[1], -areas[row[0]], shapes[row[0]].wkb)
        ):
            yield shapes[a], shapes[b], tags[b]


def combine_attached_buildings(
    footprints, foundations, height, transport, water, extent
):
    pads = {pad.footprint: pad for pad in foundations}
    pairs = tuple(_attachments(footprints, pads))
    if not pairs:
        return footprints, foundations, ()
    routes = shapely.STRtree([axis for axis, _ in transport])
    replaced, used, aliases = {}, set(), []
    for annex, host, tags in pairs:
        if host in replaced:
            continue
        outline = shapely.orient_polygons(
            shapely.normalize(annex.union(host).simplify(0))
        )
        if (
            outline.geom_type != "Polygon"
            or not extent.covers(outline)
            or (water is not None and water.intersects(outline))
        ):
            continue
        nearby = routes.geometries[routes.query(outline)]
        if shapely.relate_pattern(outline, nearby, "T********").any():
            continue
        old = (pads[annex], pads[host])
        if abs(old[0].platform_m - old[1].platform_m) > SINK_M:
            continue
        fitted = building_foundations((outline,), height)
        if not fitted or fitted[0].apron_m == 0:
            continue
        (foundation,) = fitted
        if any(abs(foundation.platform_m - prior.platform_m) > SINK_M for prior in old):
            continue
        replaced[host] = (outline, tags)
        used.update((annex, host))
        pads[host] = foundation
        del pads[annex]
        for footprint in (annex, host):
            aliases.append(
                BuildingFootprintAlias(
                    SourceFeature(f"building:{tags['id']}", footprint, tags),
                    outline,
                )
            )
    if not aliases:
        return footprints, foundations, ()
    selected = tuple(
        replaced.get(polygon, (polygon, tags))
        for polygon, tags in footprints
        if polygon not in used or polygon in replaced
    )
    return selected, tuple(pads.values()), tuple(aliases)
