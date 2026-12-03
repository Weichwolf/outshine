"""Tapered material samples on a fitted bed around observed stations."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.materials.evaporite_mat import EVAPORITE_MAT, EVAPORITE_MAT_BED
from outshine.water.shore_grade import smoothstep

BENTHIC_MATERIALS = {EVAPORITE_MAT: EVAPORITE_MAT_BED}


@dataclass(frozen=True)
class BenthicCover:
    material: str
    lon_lat: tuple[float, float]
    radius_m: tuple[float, float]
    depth_m: tuple[float, float]

    def __post_init__(self):
        lon, lat = self.lon_lat
        core, radius = self.radius_m
        shallow, deep = self.depth_m
        if not (
            abs(lon) <= 180 and abs(lat) <= 90
            and 0 <= core < radius < np.inf and 0 <= shallow < deep < np.inf
        ):
            raise ValueError("invalid benthic cover position, radii or depth range")

    def weights(self, source, body, vertices):
        anchor = (np.asarray(self.lon_lat) - [source.lon, source.lat]) * source.metres
        weights = np.zeros(len(vertices), dtype="f4")
        if not shapely.intersects_xy(body.footprint, *anchor):
            return weights
        xy = vertices[:, :2]
        distance = np.linalg.norm(xy - anchor, axis=1)
        core, radius = self.radius_m
        rows = np.flatnonzero(distance < radius)
        if not len(rows):
            return weights
        path = shapely.linestrings(
            np.stack((np.broadcast_to(anchor, (len(rows), 2)), xy[rows]), axis=1)
        )
        rows = rows[shapely.covered_by(path, body.footprint) | (distance[rows] == 0)]
        shallow, deep = self.depth_m
        depth = body.heights(source, xy[rows]) - vertices[rows, 2]
        horizontal = 1 - smoothstep(np.clip((distance[rows] - core) / (radius - core), 0, 1))
        vertical = 1 - smoothstep(np.clip((depth - shallow) / (deep - shallow), 0, 1))
        weights[rows] = horizontal * vertical * (depth > 0)
        return weights


def benthic_covers(records):
    by_body = {}
    for record in records:
        key = record["water_class"], str(record["source_id"])
        cover = BenthicCover(
            BENTHIC_MATERIALS[record["material"]],
            tuple(map(float, record["lon_lat"])),
            tuple(map(float, record["radius_m"])),
            tuple(map(float, record["depth_m"])),
        )
        patches = by_body.setdefault(key, [])
        if patches and cover.material != patches[0].material:
            raise ValueError("a fitted bed supports one observed cover material per water body")
        patches.append(cover)
    return by_body
