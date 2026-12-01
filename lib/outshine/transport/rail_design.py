"""Source-backed railway dimensions selected by mapped way membership."""

from collections import defaultdict
from dataclasses import dataclass, field
from math import isfinite

import numpy as np
import shapely

from .rail_hardware import RailRecipe, rail_recipe_from_tags
from .rail_parameters import MAXIMUM_RAIL_GRADE
from .route_tiles import geography

SOURCE_CONTACT_M = 4e-6


@dataclass(frozen=True, slots=True)
class RailDesign:
    track: RailRecipe = field(default_factory=RailRecipe)
    maximum_bore_grade: float = MAXIMUM_RAIL_GRADE


DEFAULT_RAIL_DESIGN = RailDesign()


def default_rail_design(_axis, *, ways=None):
    return DEFAULT_RAIL_DESIGN


def rail_designs_by_way(records):
    by_way = {}
    for record in records:
        ways = record["ways"]
        gauge = record["gauge_mm"]
        grade = record["maximum_bore_grade"]
        if (
            not ways
            or any(type(way) is not int or way <= 0 for way in ways)
            or type(gauge) is not int
            or not isfinite(grade)
            or not 0 < grade < 1
            or not record["references"]
        ):
            raise ValueError(
                "rail design requires mapped ways, dimensions and references"
            )
        design = RailDesign(RailRecipe(gauge_m=gauge / 1000), grade)
        for way in ways:
            if by_way.setdefault(way, design) != design:
                raise ValueError(f"Conflicting rail designs for OSM way {way}")
    return by_way


def index_rail_designs(by_way, graph, project):
    ribbons = defaultdict(list)
    for path in graph.paths:
        if path.attributes.domain != ("rail", 0, "", "", False):
            continue
        design = by_way.get(path.source[1])
        configured = design is not None
        if not configured:
            tags = dict(path.attributes.tags)
            if "gauge" not in tags:
                continue
            recipe = rail_recipe_from_tags(tags)
            design = None if recipe is None else RailDesign(recipe)
        coordinates = np.array([geography(node.point) for node in path.nodes])
        axis = shapely.LineString(project(*coordinates.T))
        ribbons[configured, design].append(axis.buffer(SOURCE_CONTACT_M))
    designs = tuple(ribbons)
    footprints = [shapely.union_all(ribbons[design]) for design in designs]
    index = shapely.STRtree(footprints)

    def resolve(axis, *, ways=None):
        if ways is not None:
            observed = {by_way.get(way) for way in ways}
            if observed == {None} or not observed:
                return DEFAULT_RAIL_DESIGN
            return next(iter(observed)) if len(observed) == 1 else None
        matches = [
            match
            for match in index.query(axis, predicate="intersects")
            if axis.intersection(footprints[match]).length > 0.01
        ]
        selected = [i for i in matches if designs[i][0]]
        if selected:
            if len(selected) == 1 and footprints[selected[0]].covers(axis):
                return designs[selected[0]][1]
            return None
        observed = {designs[i][1] for i in matches}
        if not observed:
            return DEFAULT_RAIL_DESIGN
        return observed.pop() if len(observed) == 1 else None

    return resolve
