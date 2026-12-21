"""Water stages at mapped open canal connections and lake inlets."""

from collections import defaultdict
from dataclasses import dataclass, replace

import numpy as np
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from outshine.geometry.geodesy import local_metric
from outshine.sources.tiles import AnyTag

WATER_CONTROL_LAYERS = ("landuse", "poi")
WATER_CONTROLS = frozenset(
    ("dam", "weir", "lock", "lock_gate", "sluice_gate", "waterfall")
)
STILL_WATER = frozenset(("lake", "pond", "reservoir"))
OPEN_CHANNEL = frozenset(("river", "canal", "stream"))
CONTACT_GRID_M = 1e-6
# The inferred inlet can gain at most 0.10 m of head per 100 m from its mouth.
BACKWATER_GRADE = 0.001


is_water_control = AnyTag((
    ("lock", frozenset((1, "1", "yes"))),
    *((key, WATER_CONTROLS) for key in ("class", "subclass", "waterway", "man_made", "barrier")),
))


def is_water_feature(name, tags):
    return name in ("water", "waterway") or is_water_control(tags)


def is_intermittent(tags):
    return tags.get("intermittent") in (1, "1", "yes")


def dry_still_water(feature, observed_dry_ids):
    tags = feature["properties"]
    return (
        tags.get("class") in STILL_WATER
        and is_intermittent(tags)
        and str(tags.get("id", feature.get("id", ""))) in observed_dry_ids
    )


def is_open_waterway(tags, *, classes=OPEN_CHANNEL, include_intermittent=False):
    no = (None, "", 0, "0", "no")
    return (
        tags.get("class", tags.get("waterway")) in classes
        and tags.get("layer") in (None, 0, "0")
        and all(tags.get(key) in no for key in ("brunnel", "covered", "tunnel"))
        and (
            tags.get("intermittent") in no
            or (include_intermittent and is_intermittent(tags))
        )
    )


@dataclass(frozen=True)
class InletProfile:
    origin: np.ndarray
    metres: np.ndarray
    mouth: shapely.Geometry
    rise: float

    def offset(self, lonlat):
        xy = local_metric(*lonlat.T, self.origin, self.metres)
        distance = shapely.distance(shapely.points(xy), self.mouth)
        return np.minimum(self.rise, BACKWATER_GRADE * distance)


def open_axes(features):
    groups = defaultdict(list)
    axes = []
    for geometry, tags in features:
        for line in shapely.get_parts(geometry):
            if line.geom_type != "LineString" or line.length <= CONTACT_GRID_M:
                continue
            if "id" in tags:
                groups[tags["id"]].append(line)
            else:
                axes.append(line)
    for lines in groups.values():
        if len(lines) == 1:
            axes.extend(lines)
        else:
            parts = shapely.set_precision(lines, CONTACT_GRID_M, mode="pointwise")
            merged = shapely.line_merge(shapely.multilinestrings(parts), directed=True)
            axes.extend(shapely.get_parts(merged))
    return shapely.STRtree(axes)


def enters_lake(axis, channel, lake):
    return channel.covers(shapely.get_point(axis, 0)) and lake.covers(
        shapely.get_point(axis, -1)
    )


def fit_open_canals(bodies, waterways, controls, measure_stage=None):
    axes = open_axes(
        [
            (geometry, tags)
            for geometry, tags in waterways
            if tags.get("class") == "canal"
        ]
    )
    if not len(axes):
        return bodies
    obstructions = shapely.STRtree(controls)
    channels = np.array(
        [
            body.water_class in {"canal", "river"}
            and body.control is None
            and body.profile is None
            and not body.intermittent
            and not len(obstructions.query(body.footprint, predicate="intersects"))
            for body in bodies
        ],
        dtype=bool,
    )
    if channels.sum() < 2:
        return bodies
    index = shapely.STRtree([body.footprint.boundary for body in bodies])
    first, second = index.query(
        index.geometries, predicate="dwithin", distance=CONTACT_GRID_M
    )
    ordered = first < second
    first, second = first[ordered], second[ordered]
    seams = shapely.intersection(
        index.geometries[first], index.geometries[second], grid_size=CONTACT_GRID_M
    )
    wet = shapely.length(seams) > CONTACT_GRID_M
    candidate = np.flatnonzero(wet & channels[first] & channels[second])
    matched, _ = axes.query(seams[candidate], predicate="crosses")
    links = candidate[np.unique(matched)]
    if not len(links):
        return bodies
    graph = coo_matrix(
        (np.ones(len(links)), (first[links], second[links])),
        shape=(len(bodies), len(bodies)),
    )
    _, labels = connected_components(graph, directed=False)
    groups = defaultdict(list)
    for member, label in enumerate(labels):
        groups[label].append(member)
    _attach_terminal_reaches(
        bodies, waterways, first[wet], second[wet], channels, labels, groups
    )
    for group in groups.values():
        if len(group) < 2:
            continue
        estimates = [(bodies[i].level, bodies[i].footprint.area) for i in group]
        if measure_stage is not None:
            observed = [
                (stage, bodies[i].footprint.area)
                for i in group
                if (stage := measure_stage(bodies[i].footprint)) is not None
            ]
            if observed:
                estimates = observed
        heights, areas = np.asarray(sorted(estimates)).T
        total = np.cumsum(areas)
        stage = heights[np.searchsorted(total, total[-1] / 2)]
        for i in group:
            if bodies[i].level != stage:
                bodies[i] = replace(bodies[i], level=stage)
    return bodies


def _attach_terminal_reaches(
    bodies, waterways, first, second, channels, labels, groups
):
    mapped = open_axes(waterways)
    connected = np.bincount(labels)[labels] > 1
    degree = np.bincount(np.r_[first, second], minlength=len(bodies))
    ends = channels & (degree == 1) & ~connected
    for a, b in zip(np.r_[first, second], np.r_[second, first], strict=True):
        if not ends[a] or not connected[b]:
            continue
        wet = bodies[a].footprint
        candidates = mapped.geometries[mapped.query(wet, predicate="intersects")]
        if not shapely.relate_pattern(wet, candidates, "T********").any():
            groups[labels[b]].append(a)
            groups[labels[a]].clear()


def fit_open_inlets(bodies, waterways, controls, source):
    if source is None or not waterways:
        return bodies
    axes = open_axes(waterways)
    obstructions = shapely.STRtree(controls)
    inlets = [
        i
        for i, body in enumerate(bodies)
        if body.water_class in OPEN_CHANNEL and body.control is None
    ]
    channels = shapely.STRtree([bodies[i].footprint for i in inlets])
    mouths = defaultdict(list)
    for lake in bodies:
        if lake.water_class not in STILL_WATER or lake.control is not None:
            continue
        for row in channels.query(lake.footprint, predicate="intersects"):
            i = inlets[row]
            channel = bodies[i]
            seam = shapely.intersection(
                lake.footprint.boundary,
                channel.footprint.boundary,
                grid_size=CONTACT_GRID_M,
            )
            if seam.length <= CONTACT_GRID_M:
                continue
            crossings = axes.geometries[axes.query(seam, predicate="crosses")]
            if not any(
                enters_lake(axis, channel.footprint, lake.footprint)
                for axis in crossings
            ):
                continue
            if not len(obstructions.query(channel.footprint, predicate="intersects")):
                mouths[i].append((lake.level, seam))
    for i, connections in mouths.items():
        level = connections[0][0]
        if any(height != level for height, _ in connections):
            continue
        body = bodies[i]
        mouth = shapely.union_all([seam for _, seam in connections])
        profile = InletProfile(
            np.array([source.lon, source.lat]),
            np.asarray(source.metres),
            mouth,
            max(0.0, body.level - level),
        )
        bodies[i] = replace(body, level=level, profile=profile)
    return bodies
