"""Bind a fitted bridge approach to the ground way it replaces."""

from collections import defaultdict

import numpy as np
import shapely

from outshine.terrain.ground_surface import (
    MINIMUM_CARRIED_AXIS_OVERLAP_M,
    ROAD_AXIS_SNAP_M,
    GroundRouteReplacement,
    at_grade_width,
    ground_route_source,
)

from .road_grades import GRADE_LIMITS


def _segments(geometry):
    return [
        part
        for part in shapely.get_parts(geometry)
        if part.geom_type == "LineString"
        and part.length >= MINIMUM_CARRIED_AXIS_OVERLAP_M
    ]


def _source_order(item):
    source, _ = item
    if isinstance(source, shapely.LineString):
        return 1, source.wkb
    return 0, repr(source)


def approach_evidence(layer, mouths, approaches):
    return tuple(
        source
        for mouth in mouths
        if (approach := approaches.get((layer, tuple(np.round(mouth.coords[0], 6)))))
        for source in approach.sources
    )


class GroundRoadTransfers:
    def __init__(self, roads):
        ways = {}
        for geometry, tags in roads:
            if tags.get("class") not in GRADE_LIMITS or at_grade_width(tags) is None:
                continue
            for axis in shapely.get_parts(geometry):
                if axis.geom_type != "LineString" or axis.is_empty:
                    continue
                key = ground_route_source(axis, tags)
                ways[key, shapely.normalize(axis)] = (key, axis)
        self.ways = tuple(ways.values())
        self.sources = frozenset(key for key, _ in self.ways)
        self.index = shapely.STRtree([line for _, line in self.ways])

    def _matching(self, band):
        matching = defaultdict(list)
        for i in self.index.query(band, "intersects"):
            source, axis = self.ways[i]
            matching[source].extend(_segments(axis.intersection(band)))
        return {
            source: shapely.union_all(axes) for source, axes in matching.items() if axes
        }

    def replacements(self, extensions, evidence=()):
        claims = defaultdict(list)
        for extension in extensions:
            band = extension.buffer(ROAD_AXIS_SNAP_M, cap_style="flat")
            identified = []
            for observation in evidence:
                known = _segments(observation.axis.intersection(band))
                if known:
                    claims[observation.source].extend(known)
                    identified.extend(known)
                    if observation.source not in self.sources:
                        aliases = self._matching(
                            shapely.union_all(known).buffer(
                                ROAD_AXIS_SNAP_M, cap_style="flat"
                            )
                        )
                        if len(aliases) == 1:
                            ((alias, line),) = aliases.items()
                            if isinstance(alias, shapely.LineString):
                                claims[alias].extend(_segments(line))
            uncertain = band.difference(
                shapely.union_all(identified).buffer(ROAD_AXIS_SNAP_M, cap_style="flat")
            )
            hits = self._matching(uncertain)
            if len(hits) <= 1:
                for source, line in hits.items():
                    claims[source].extend(_segments(line))
                continue
            for source, line in hits.items():
                others = shapely.union_all(
                    [axis for other, axis in hits.items() if other != source]
                )
                claimed = line.difference(
                    others.buffer(ROAD_AXIS_SNAP_M, cap_style="flat")
                )
                claims[source].extend(_segments(claimed))
        return tuple(
            GroundRouteReplacement(source, axis)
            for source, axes in sorted(claims.items(), key=_source_order)
            for axis in sorted(
                map(
                    shapely.normalize,
                    _segments(shapely.line_merge(shapely.union_all(axes))),
                ),
                key=lambda line: line.wkb,
            )
        )
