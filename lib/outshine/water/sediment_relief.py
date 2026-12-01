"""World-anchored sediment relief on shallow, inferred beds."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.triangulation import split_edges
from outshine.materials.detail_coordinates import DetailFrame
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import smoothstep

SHORE_REACH_M = 19.0
CONTACT_CLEARANCE_M = 3.0


@dataclass(frozen=True, slots=True)
class SedimentRelief:
    protected: shapely.Geometry
    excluded_bodies: frozenset = frozenset()

    def applies(self, body, lagoon):
        return (
            body.control is None
            and body.profile is None
            and (body.water_class, body.source_id) not in self.excluded_bodies
            and (lagoon is not None or body.water_class in ("lake", "pond"))
        )

    def habitat_weight(self, source, xy, distance, lagoon):
        shore = smoothstep(np.clip((distance - 0.30) / 1.4, 0, 1))
        offshore = smoothstep(np.clip((SHORE_REACH_M - distance) / 7.0, 0, 1))
        weights = shore * offshore
        if lagoon is not None:
            active = np.flatnonzero(weights > 0)
            weights[active] *= lagoon.sand_fraction(source, xy[active])
        return weights

    def depth(self, source, xy, distance, base, lagoon, seed):
        weights = self.habitat_weight(source, xy, distance, lagoon)
        active = np.flatnonzero(weights > 0)
        if len(active) and not self.protected.is_empty:
            clearance = shapely.distance(self.protected, shapely.points(xy[active]))
            weights[active] *= smoothstep(
                np.clip((clearance - CONTACT_CLEARANCE_M) / 2.0, 0, 1)
            )
        # The local survey class selects sediment, while the bedforms are inferred.
        rows = np.flatnonzero((weights > 0) & (base > 0))
        points = xy[rows]
        broad = patch_density(source, points, seed ^ 0x62BD, scale=0.77)
        across = patch_density(source, points, seed ^ 0x346F, scale=0.46)
        envelope = patch_density(source, points, seed ^ 0xEC55, scale=1.23)
        phase = distance[rows] / 3.35 + 1.30 * across
        rolls = np.sin(2 * np.pi * phase) * (0.28 + 0.72 * envelope)
        scale = 0.13 if lagoon is not None else 0.065
        offset = scale * (1.05 * (broad - 0.5) + 0.52 * rolls)
        result = base.copy()
        result[rows] -= weights[rows] * np.clip(offset, -0.4 * base[rows], 0.4 * base[rows])
        return result

    def refine(self, source, xy, faces, coast, lagoon):
        for _ in range(2):
            centres = xy[faces].mean(axis=1)
            points = shapely.points(centres)
            close = np.flatnonzero(shapely.dwithin(points, coast, SHORE_REACH_M))
            distance = shapely.distance(points[close], coast)
            # Reserve heights without changing tessellation when the local
            # infrastructure crop changes around the same geographic cell.
            weight = self.habitat_weight(source, centres[close], distance, lagoon)
            xy, faces = split_edges(xy, faces, close[weight > 0.04])
        return xy, faces


def geographic_bed_grid(source, grid):
    frame = DetailFrame.from_source(source)
    scale = frame.scale[:2]
    return grid / scale, -frame.offset(grid)[:2] / scale
