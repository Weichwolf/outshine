"""Jointed outcrops on the same fitted surface that carries the sediment."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import smoothstep

OUTCROP_BED_MATERIAL = "submerged mixed bed"
EDGE_FADE_M = 5.0
DEPTH_FADE_M = 64.0


@dataclass(frozen=True, slots=True)
class BedOutcrop:
    height_m: float
    depth_fade_m: tuple[float, float]

    def __post_init__(self):
        near, far = self.depth_fade_m
        if not (0 < self.height_m < np.inf and 0 <= near < far < np.inf):
            raise ValueError(
                "outcrops require finite positive relief and ordered depths"
            )

    @classmethod
    def from_recipe(cls, row):
        return cls(float(row["relief_m"]), tuple(map(float, row["depth_fade_m"])))


def outcrop_regions(source, habitats, exclusion):
    return tuple(
        (footprint, habitat.outcrop)
        for habitat in habitats
        if habitat.outcrop is not None
        if not (footprint := habitat.footprint(source).difference(exclusion)).is_empty
    )


def joint_fields(source, xy, seed):
    origin = np.array([source.lon, source.lat])
    # A fixed geographic frame makes the ledges stable when the local crop changes.
    metric = (origin + xy / source.metres) * [109000, 111100]
    warp = patch_density(source, xy, seed ^ 0x617C, scale=0.86) - 0.5
    strike = (metric @ [0.53, 0.85]) / 10.7 + 0.47 * warp
    cross = (metric @ [-0.85, 0.53]) / 7.3 - 0.24 * warp
    seam = np.maximum(
        1 - smoothstep(np.minimum(1, np.abs(np.sin(np.pi * strike)) / 0.56)),
        0.71 * (1 - smoothstep(np.minimum(1, np.abs(np.sin(np.pi * cross)) / 0.61))),
    )
    block = smoothstep(np.clip((np.cos(2 * np.pi * strike) + 0.47) / 1.22, 0, 1))
    return seam, block


def outcrop_sites(xy, regions):
    points = shapely.points(xy)
    unused = np.ones(len(xy), dtype=bool)
    for footprint, outcrop in regions:
        rows = np.flatnonzero(unused & shapely.contains_xy(footprint, *xy.T))
        if len(rows):
            unused[rows] = False
            edge = shapely.distance(footprint.boundary, points[rows])
            yield rows, outcrop, smoothstep(np.clip(edge / EDGE_FADE_M, 0, 1))


def outcrop_depths(source, xy, distance, fallback, regions, seed):
    depth = fallback.copy()
    points = shapely.points(xy)
    for footprint, outcrop in regions:
        rows = np.flatnonzero(shapely.dwithin(footprint, points, DEPTH_FADE_M))
        if len(rows):
            offset = shapely.distance(footprint, points[rows])
            offshore = np.minimum(0.30 * distance[rows], outcrop.depth_fade_m[1] + 4)
            additional = np.maximum(0, offshore - fallback[rows])
            depth[rows] = np.maximum(
                depth[rows],
                fallback[rows] + (1 - smoothstep(offset / DEPTH_FADE_M)) * additional,
            )
    for rows, outcrop, influence in outcrop_sites(xy, regions):
        near, far = outcrop.depth_fade_m
        wet_edge = smoothstep(np.clip((distance[rows] - 0.25) / 3.5, 0, 1))
        fade = 1 - smoothstep(np.clip((depth[rows] - near) / (far - near), 0, 1))
        seam, block = joint_fields(source, xy[rows], seed)
        # Cut joints into the floor while the exposed ledges stay above the cuts.
        depth[rows] += (
            influence
            * fade
            * wet_edge
            * outcrop.height_m
            * (0.35 * (1 - block) + 0.65 * seam)
        )
    return depth


def outcrop_weights(source, body, vertices, regions, seed):
    xy = vertices[:, :2]
    depth = body.heights(source, xy) - vertices[:, 2]
    weights = np.zeros(len(xy), dtype="f4")
    for rows, outcrop, influence in outcrop_sites(xy, regions):
        near, far = outcrop.depth_fade_m
        fade = 1 - smoothstep(np.clip((depth[rows] - near) / (far - near), 0, 1))
        seam, block = joint_fields(source, xy[rows], seed)
        weights[rows] = influence * fade * (0.91 + 0.09 * block) * (1 - 0.66 * seam)
    return weights
