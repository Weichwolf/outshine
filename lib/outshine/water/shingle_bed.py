"""Continue observed beach gravel onto the adjacent shallow bed."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.triangulation import split_edges
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import ShoreProtection, smoothstep

SHINGLE_BED = "sediment with shore shingle"
WET_SHINGLE = "submerged shore shingle"
SHINGLE_REACH_M = 6.0


@dataclass(frozen=True, slots=True)
class ShingleBed:
    contact: shapely.Geometry
    protection: ShoreProtection

    def refine(self, vertices, faces):
        """Sample the material falloff more closely on the existing bed planes."""
        for _ in range(2):
            corners = vertices[faces, :2]
            centres = corners.mean(axis=1)
            radius = np.linalg.norm(corners - centres[:, None], axis=-1).max(axis=1)
            close = shapely.dwithin(shapely.points(centres), self.contact, SHINGLE_REACH_M + radius)
            selected = np.flatnonzero(close & (radius > 0.32))
            if not len(selected):
                break
            vertices, faces = split_edges(vertices, faces, selected, prefer_compact=True)
        return vertices, faces

    def sample(self, source, body, vertices, seed):
        xy = vertices[:, :2]
        points = shapely.points(xy)
        distance = shapely.distance(points, self.contact)
        selected = distance < SHINGLE_REACH_M
        coverage = np.zeros(len(vertices), dtype="f4")
        if not selected.any():
            return coverage
        xy, points, distance = xy[selected], points[selected], distance[selected]
        depth = body.heights(source, xy) - vertices[selected, 2]
        patches = patch_density(source, xy, seed ^ 0xB91A, scale=1.3)
        reach = 4.7 + 1.3 * patches
        horizontal = smoothstep(np.clip((reach - distance) / (reach - 1), 0, 1))
        shoal = smoothstep(np.clip((1.55 - depth) / 1.15, 0, 1))
        coverage[selected] = horizontal * shoal * self.protection.weight(points, xy, distance)
        return coverage


def shingle_beds(shore, deposit):
    """Use the fitted wet contact of each natural water body as the source edge."""
    if deposit is None:
        return {}
    beds = {}
    for body, line in zip(shore.bodies, shore.contacts, strict=True):
        if body.water_class not in ("ocean", "lake", "pond"):
            continue
        contact = line.intersection(deposit.apron).difference(shore.protection.footprint)
        if contact.length > 0:
            beds[body.water_class, body.source_id] = ShingleBed(contact, shore.protection)
    return beds
