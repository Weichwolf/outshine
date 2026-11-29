"""Mapped dry lake beds and their transition to windblown sand."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import box

from outshine.materials.aeolian_sand import SAND_PROFILES
from outshine.materials.dry_clay import DRY_CLAY
from outshine.places.sources import decode_vector
from outshine.terrain.ground_surface import (
    margin_weights,
    partition_triangles,
    terrain_triangles,
)

from .regional import tile_rect

NAMIB_SAND = SAND_PROFILES[103]
PAN_EDGE_M = 12.0
PAN_SURFACES = {
    "ground",
    "regional soil",
    "wetland",
    "sand",
    "unpaved path",
    NAMIB_SAND.sand,
    NAMIB_SAND.tread,
}


@dataclass(frozen=True)
class DryPan:
    footprint: shapely.Geometry
    edge: shapely.Geometry
    inner_edge: shapely.Geometry

    def local_surfaces(self, name, vertices, faces):
        # Local terrain is cut at both pan edges before route materials are assigned.
        if name not in PAN_SURFACES or len(faces) == 0:
            yield name, vertices, faces
            return
        triangles = np.asarray(faces)
        centres = np.asarray(vertices)[triangles, :2].mean(axis=1)
        clay = shapely.contains_xy(self.footprint, *centres.T)
        if clay.any():
            yield DRY_CLAY, vertices, triangles[clay]
        if (~clay).any():
            yield name, vertices, triangles[~clay]

    def regional_surfaces(self, name, vertices, faces):
        if name not in PAN_SURFACES or len(faces) == 0:
            yield name, vertices, faces
            return
        xyz = np.asarray(vertices)
        faces = np.asarray(faces)
        xy = xyz[faces, :2]
        low, high = np.asarray(self.footprint.bounds).reshape(2, 2)
        nearby = ((xy.max(axis=1) >= low) & (xy.min(axis=1) <= high)).all(axis=1)
        if (~nearby).any():
            yield name, vertices, faces[~nearby]
        if not nearby.any():
            return
        triangles = faces[nearby]
        if triangles.shape[1] == 4:
            triangles = terrain_triangles(triangles)
        yield from partition_triangles(
            xyz,
            triangles,
            np.zeros(len(triangles), dtype=int),
            (name, DRY_CLAY),
            {1: self.footprint},
            breaks=(self.inner_edge,),
        )

    def sand_weights(self, vertices):
        return margin_weights(self.edge, vertices, PAN_EDGE_M)


def mapped_dry_pan(source, receipts, tile_ids):
    parts = []
    for receipt in receipts:
        if receipt["kind"] != "vector" or receipt.get("missing"):
            continue
        ids = tile_ids.get(tuple(receipt["tile"]))
        if not ids:
            continue
        cover = decode_vector(receipt, layers=("landcover",)).get("landcover", {})
        features = [
            feature
            for feature in cover.get("features", ())
            if feature.get("id") in ids
            and feature["properties"].get("class") == "wetland"
        ]
        if not features:
            continue
        layer = {"landcover": cover | {"features": features}}
        nw, se = tile_rect(source, receipt["tile"])
        tile = box(nw[0], se[1], se[0], nw[1])
        for _, geometry, _ in source.metric_features(receipt, ("landcover",), layer):
            valid = shapely.make_valid(geometry)
            parts.extend(
                area.intersection(tile)
                for area in shapely.get_parts(valid)
                if area.area > 0
            )
    if not parts:
        return None
    footprint = shapely.union_all(parts, grid_size=1e-6)
    if footprint.is_empty:
        return None
    return DryPan(footprint, footprint.boundary, footprint.buffer(-PAN_EDGE_M).boundary)
