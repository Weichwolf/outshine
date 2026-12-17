"""Locate a camera on finished surfaces and derive its sight line."""

import math
from dataclasses import dataclass

import numpy as np

from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    ROUTE_MATERIALS,
    SOIL_MATERIALS,
)
from outshine.terrain.regional_tessellation import TerrainProjection
from outshine.water.optics import SubmergedView, body_optics, water_contact
from outshine.water.water_surface import WaterBody

CAMERA_CLIP_FAR_M = 240000.0
DEFAULT_CLIP_NEAR_M = 0.05

SUPPORT_MATERIALS = {
    "ground": ("ground", "forest floor", "grass"),
    "sidewalk": ("sidewalk", "paving", "unpaved path"),
    "street": ("sidewalk", "paving", "unpaved path", *CARRIAGEWAY_MATERIALS),
    "road": CARRIAGEWAY_MATERIALS,
}


@dataclass(frozen=True, slots=True, eq=False)
class Projection:
    fov_deg: float
    focal_pixels: float
    look: np.ndarray

    @classmethod
    def from_camera(cls, place, config):
        fov = place.get("vertical_fov_deg", config["vertical_fov_deg"])
        return cls(
            fov,
            360 / math.tan(math.radians(fov) / 2),
            direction(place["heading_deg"], place["pitch_deg"]),
        )

    def terrain_projection(self, place, eye, relief_anchor=None):
        """Use the pinned regional sampling camera for a replay, when supplied."""
        if (camera := place.get("regional_terrain_camera")) is not None:
            view = self.from_camera(camera, {"vertical_fov_deg": self.fov_deg})
            return TerrainProjection.from_view(
                np.asarray(camera["eye_m"], dtype=float), view.look, view.focal_pixels,
            )
        if relief_anchor is not None:
            eye = np.array([*relief_anchor.xy, relief_anchor.provisional_height])
        return TerrainProjection.from_view(eye, self.look, self.focal_pixels)


@dataclass(frozen=True, slots=True)
class CameraAnchor:
    xy: tuple[float, float]
    provisional_height: float
    fixed_height: bool
    water: tuple[float, WaterBody] | None


def direction(bearing, altitude):
    yaw, pitch = np.deg2rad([bearing, altitude])
    return np.array(
        [np.sin(yaw) * np.cos(pitch), np.cos(yaw) * np.cos(pitch), np.sin(pitch)]
    )


def support_height(mesh, xy=(0.0, 0.0)):
    vertices, faces = mesh
    if not len(faces):
        return np.empty(0)
    tri = np.asarray(vertices)[np.asarray(faces, dtype=int)]
    a, b, c = tri.transpose(1, 0, 2)
    edge = b - a
    side = c - a
    cross = lambda p, q: p[:, 0] * q[:, 1] - p[:, 1] * q[:, 0]
    det = cross(edge, side)
    keep = abs(det) > 1e-12
    point = np.asarray(xy) - a[keep, :2]
    w = cross(point, side[keep]) / det[keep]
    v = cross(edge[keep], point) / det[keep]
    hits = (w >= -1e-7) & (v >= -1e-7) & (w + v <= 1 + 1e-7)
    return (a[keep, 2] + w * edge[keep, 2] + v * side[keep, 2])[hits]


def locate_camera(place, eye_height, source, water_plan):
    xy = tuple(place.get("offset_east_north_m", (0.0, 0.0)))
    contact = water_contact(source, water_plan, xy)
    water_offset = place.get("water_eye_offset_m")
    if water_offset is not None:
        if (
            contact is None
            or not math.isfinite(water_offset)
            or "absolute_eye_m" in place
        ):
            raise ValueError(
                f"{place['id']}: water-relative camera needs a water contact"
            )
        return CameraAnchor(xy, contact[0] + water_offset, True, contact)
    if "absolute_eye_m" in place:
        return CameraAnchor(xy, place["absolute_eye_m"] - source.datum, True, contact)
    z = source.height(np.array([xy]))[0] + eye_height
    return CameraAnchor(xy, z, False, contact)


def camera_support(anchor, place, eye_height, surfaces):
    if anchor.fixed_height:
        return anchor.provisional_height, "absolute station"
    support = place.get("support")
    names = (
        SUPPORT_MATERIALS.get(support, (support,))
        if support is not None
        else (*SOIL_MATERIALS, *ROUTE_MATERIALS, "bridge deck", "water")
    )
    hits = [
        (h, name)
        for name in names
        if name in surfaces
        for h in support_height(surfaces[name], anchor.xy)
    ]
    if not hits and support is None and "tram slab" in surfaces:
        hits = [
            (h, "tram slab") for h in support_height(surfaces["tram slab"], anchor.xy)
        ]
    if not hits:
        raise ValueError(f"{place['id']}: no walkable surface under camera")
    z, support = max(hits)
    return z + eye_height, support


def submerged_view(anchor, source, z, optics):
    contact = anchor.water
    if contact is None or z >= contact[0]:
        return None
    level, body = contact
    probes = np.asarray(anchor.xy) + np.array(
        ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0))
    )
    grades = body.heights(source, probes).reshape(2, 2)
    slope = tuple(0.5 * (grades[:, 0] - grades[:, 1]))
    return SubmergedView(level - z, body_optics(body, optics), slope)
