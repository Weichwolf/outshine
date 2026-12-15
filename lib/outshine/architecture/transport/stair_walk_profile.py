"""Grade an unbranched side walk from a stair landing to its free end."""

from dataclasses import dataclass

import numpy as np
import shapely

from .passage_pavement import MAXIMUM_GRADE
from .stair_branches import StairApron

MAX_CUT_FILL_M = 1.2


@dataclass(frozen=True)
class WalkVerge(StairApron):
    pavement: str


@dataclass(frozen=True)
class WalkPanel(StairApron):
    start: np.ndarray
    gradient: np.ndarray
    rim: shapely.Geometry

    @property
    def retaining_edge(self):
        return self.rim

    def heights(self, ground):
        return self.elevation + (ground[:, :2] - self.start) @ self.gradient


def landing_sections(line, width):
    xy = np.asarray(line.coords)
    along = np.diff(xy, axis=0)
    along /= np.linalg.norm(along, axis=1)[:, None]
    side = along[:, ::-1] * [1, -1] * (width / 2)
    divisor = 1 + (along[:-1] * along[1:]).sum(axis=1)
    if np.any(divisor < 0.25):
        return None
    shift = np.vstack((side[0], (side[:-1] + side[1:]) / divisor[:, None], side[-1]))
    return np.stack((xy + shift, xy - shift), axis=1)


def _sections(line, width):
    # Level the full turn between the perpendicular cuts on either side
    # of a bend. Only the straight runs contribute to the available rise.
    xy = np.asarray(line.coords)
    delta = np.diff(xy, axis=0)
    length = np.linalg.norm(delta, axis=1)
    if np.any(length <= width):
        return
    along = delta / length[:, None]
    side = along[:, ::-1] * [1, -1] * (width / 2)
    bends = landing_sections(line, width)
    if bends is None:
        return
    offset = bends[:, 0] - xy
    for i, direction in enumerate(along):
        yield xy[i], offset[i], 0
        left = width if i == 0 else width / 2
        right = length[i] if i == len(length) - 1 else length[i] - width / 2
        if right <= left:
            return
        cuts = np.linspace(left, right, 1 + int(np.ceil((right - left) / (2 * width))))
        for cut, run in zip(cuts, np.diff(cuts, prepend=left), strict=True):
            yield xy[i] + cut * direction, side[i], run


def grade_side_walk(line, width, stair, apron, height, domain):
    """Keep the landing fixed and fit the terminal height from both directions."""
    sections = list(_sections(line, width))
    if not sections or not np.allclose(sections[-1][0], line.coords[-1], rtol=0):
        return ()
    centres, offsets, runs = map(np.asarray, zip(*sections, strict=True))
    edges = np.stack([centres + offsets, centres - offsets], axis=1)
    if not shapely.covers(domain, shapely.points(edges.reshape(-1, 2))).all():
        return ()
    levels = np.array(height(centres), dtype=float)
    if not np.isfinite(levels).all():
        return ()
    levels[0] = apron.elevation
    # Stay within reach of the terminal level even before the last descent.
    limits = MAXIMUM_GRADE * runs
    remaining = np.cumsum(limits[::-1])[::-1]
    target = levels[-1]
    if abs(target - levels[0]) > remaining[0]:
        return ()
    for i in range(1, len(levels)):
        reach = remaining[i] - limits[i]
        z = np.clip(levels[i], target - reach, target + reach)
        levels[i] = levels[i - 1] + np.clip(z - levels[i - 1], -limits[i], limits[i])

    areas = shapely.polygons(np.concatenate((edges[:-1], edges[1:, ::-1]), axis=1))
    if not shapely.is_valid(areas).all():
        return ()
    areas[0] = areas[0].difference(stair.footprint, grid_size=1e-6)
    if areas[0].geom_type != "Polygon" or not areas[0].buffer(2e-6).covers(apron.edge):
        return ()
    footprint = shapely.union_all(areas, grid_size=1e-6)
    if (
        not domain.covers(footprint)
        or footprint.geom_type != "Polygon"
        or footprint.area < shapely.area(areas).sum() - 1e-5
    ):
        return ()
    # Reject excessive cut/fill and leave ordinary gentle walks alone.
    ground = height(edges.reshape(-1, 2)).reshape(-1, 2)
    if (
        not np.isfinite(ground).all()
        or np.max(abs(ground - levels[:, None])) > MAX_CUT_FILL_M
    ):
        return ()
    if np.max(np.ptp(ground, axis=1)) <= width * MAXIMUM_GRADE:
        return ()
    # Return the ground to its native height outside the final section.
    # A vertical wall here can close the last stride on the uphill side.
    terminal = shapely.LineString(edges[-1])
    forward = centres[-1] - centres[-2]
    far = edges[-1] + forward * (width / 2) / np.linalg.norm(forward)
    verge = shapely.Polygon(np.vstack((edges[-1], far[::-1])))
    if (
        not domain.covers(verge)
        or verge.intersection(footprint, grid_size=1e-6).area > 1e-6
    ):
        return ()
    rim = footprint.boundary.difference(apron.edge, grid_size=1e-6).difference(
        terminal, grid_size=1e-6
    )
    panels = []
    for i, area in enumerate(areas):
        delta = centres[i + 1] - centres[i]
        slope = (levels[i + 1] - levels[i]) / (delta @ delta)
        panels.append(
            WalkPanel(
                area,
                apron.edge if not i else shapely.LineString(),
                levels[i],
                runs[i + 1],
                apron.material,
                centres[i],
                delta * slope,
                area.boundary.intersection(rim, grid_size=1e-6),
            )
        )
    panels.append(
        WalkVerge(verge, terminal, target, width / 2, "ground", apron.material)
    )
    return tuple(panels)
