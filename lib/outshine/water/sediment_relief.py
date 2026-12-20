"""World-anchored sediment relief on shallow, inferred beds."""

from dataclasses import dataclass
from math import log

import numpy as np
import shapely

from outshine.geometry.triangulation import split_edges
from outshine.materials.detail_coordinates import DetailFrame
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import ShoreProtection, smoothstep

SHORE_REACH_M = 19.0
CONTACT_CLEARANCE_M = 3.0
STILL_WATER_RELIEF_M = 0.065
MIN_DIFFUSE_LIGHT = (0.08, 0.27)
MIN_STILL_WATER_WEIGHT = 0.04
MIN_MAPPED_SAND_WEIGHT = 0.008


@dataclass(frozen=True, slots=True)
class SedimentRelief:
    protected: shapely.Geometry | ShoreProtection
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
        if len(active) and isinstance(self.protected, ShoreProtection):
            clearance = self.protected.gaps(xy[active])
        elif len(active) and not self.protected.is_empty:
            clearance = shapely.distance(self.protected, shapely.points(xy[active]))
        else:
            clearance = None
        if clearance is not None:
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
        scale = 0.13 if lagoon is not None else STILL_WATER_RELIEF_M
        offset = scale * (1.05 * (broad - 0.5) + 0.52 * rolls)
        result = base.copy()
        result[rows] -= weights[rows] * np.clip(offset, -0.4 * base[rows], 0.4 * base[rows])
        return result

    def refine(self, source, xy, faces, coast, lagoon, *, depth_profile, diffuse_extinction):
        minimum_weight = (
            MIN_MAPPED_SAND_WEIGHT if lagoon is not None else MIN_STILL_WATER_WEIGHT
        )
        for minimum_light in MIN_DIFFUSE_LIGHT:
            centres = xy[faces].mean(axis=1)
            points = shapely.points(centres)
            close = np.flatnonzero(shapely.dwithin(points, coast, SHORE_REACH_M))
            distance = shapely.distance(points[close], coast)
            # Reserve heights without changing tessellation when the local
            # infrastructure crop changes around the same geographic cell.
            weight = self.habitat_weight(source, centres[close], distance, lagoon)
            detailed = weight > minimum_weight
            if diffuse_extinction is not None and diffuse_extinction > 0:
                depth_limit = (
                    -log(minimum_light) / diffuse_extinction + 1.05 * STILL_WATER_RELIEF_M
                )
                if depth_limit < depth_profile(SHORE_REACH_M):
                    radius = np.linalg.norm(
                        xy[faces[close]] - centres[close, None], axis=-1
                    ).max(axis=1)
                    # Distance to the shore varies by at most the face radius.
                    nearest_shore = np.maximum(0, distance - radius)
                    detailed &= depth_profile(nearest_shore) <= depth_limit
            xy, faces = split_edges(xy, faces, close[detailed])
        return xy, faces


def geographic_bed_grid(source, grid):
    frame = DetailFrame.from_source(source)
    scale = frame.scale[:2]
    return grid / scale, -frame.offset(grid)[:2] / scale
