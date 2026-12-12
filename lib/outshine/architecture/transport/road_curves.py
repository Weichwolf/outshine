"""Fit tangent arcs to isolated road bends before laying out pavement and paint."""

import numpy as np
import shapely

from outshine.terrain.ground_surface import at_grade_width

from .horizontal import tangent_arcs
from .rail_parameters import BALLAST_WIDTH

SHIFT_FRACTION = 1 / 12
THROUGH_ROADS = {"motorway", "trunk", "primary", "secondary", "tertiary", "minor"}


def _fit(line, width, owner, obstacles, margins, max_margin, radius):
    if line.is_empty or len(line.coords) < 3 or line.is_closed or not line.is_simple:
        return line
    xy = shapely.get_coordinates(line)
    preferred_radius = 20 * width
    locked = np.max(abs(xy), axis=1) > radius + preferred_radius
    locked[[0, -1]] = True
    shift = width * SHIFT_FRACTION
    pieces = []
    start = 0
    for index, turn in tangent_arcs(
        xy,
        locked,
        preferred_radius=preferred_radius,
        minimum_radius=2 * width,
        max_shift=shift,
        error=0.005,
        guard=width,
    ):
        bend = shapely.LineString([turn[0], xy[index], turn[-1]])
        reach = width / 2 + shift
        near = obstacles.query(bend, "dwithin", reach + max_margin)
        near = near[near != owner]
        if len(near) and np.any(
            shapely.distance(obstacles.geometries[near], bend) <= reach + margins[near]
        ):
            continue
        pieces.extend((xy[start:index], turn))
        start = index + 1
    if not pieces:
        return line
    fitted = shapely.LineString(np.vstack([*pieces, xy[start:]]))
    return fitted if fitted.is_simple else line


def fit_road_curves(features, radius):
    parts = []
    widths = []
    roads = []
    for i, (layer, geom, tags) in enumerate(features):
        if layer not in {"transportation", "building", "water", "waterway"}:
            continue
        width = at_grade_width(tags) if layer == "transportation" else None
        if layer == "transportation" and tags.get("class") in {"rail", "transit"}:
            width = BALLAST_WIDTH
        first = len(parts)
        parts.extend(geom.geoms if geom.geom_type.startswith("Multi") else (geom,))
        widths.extend([width or 0.0] * (len(parts) - first))
        if (
            width
            and tags.get("class") in THROUGH_ROADS
            and not tags.get("junction")
            and not tags.get("brunnel")
            and tags.get("id") is not None
            and geom.geom_type.endswith("LineString")
        ):
            roads.append((i, first, len(parts), width))
    if not roads:
        return features
    obstacles = shapely.STRtree(parts)
    margins = np.asarray(widths) * (0.5 + SHIFT_FRACTION)
    max_margin = margins.max()
    fitted = list(features)
    for i, first, end, width in roads:
        layer, geom, tags = features[i]
        lines = [
            _fit(parts[j], width, j, obstacles, margins, max_margin, radius)
            for j in range(first, end)
        ]
        if any(line is not parts[j] for j, line in enumerate(lines, first)):
            fitted[i] = (
                layer,
                lines[0]
                if geom.geom_type == "LineString"
                else shapely.MultiLineString(lines),
                tags,
            )
    return fitted
