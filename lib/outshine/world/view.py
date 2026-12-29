"""Locate a camera on finished surfaces and derive its sight line."""

import math
from dataclasses import dataclass

import numpy as np
import shapely

from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    ROUTE_MATERIALS,
    SOIL_MATERIALS,
)
from outshine.terrain.regional_tessellation import TerrainProjection
from outshine.water.optics import SubmergedView, body_optics, water_contact
from outshine.water.water_surface import WaterBody
from outshine.world import LOCAL_RADIUS_M

CAMERA_CLIP_FAR_M = 240000.0
DEFAULT_CLIP_NEAR_M = 0.05
SUPPORT_WEIGHT_TOLERANCE = 1e-7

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
    tol = SUPPORT_WEIGHT_TOLERANCE
    hits = (w >= -tol) & (v >= -tol) & (w + v <= 1 + tol)
    return (a[keep, 2] + w * edge[keep, 2] + v * side[keep, 2])[hits]


def locate_camera(place, eye_height, source, water_plan, *, water_index=None):
    xy = tuple(place.get("offset_east_north_m", (0.0, 0.0)))
    contact = water_contact(source, water_plan, xy, index=water_index)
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


class SupportWindow:
    """Keep nearby faces of each immutable support mesh for a walking camera."""

    def __init__(self):
        self.center = None
        self.meshes = {}

    def heights(self, mesh, xy):
        vertices, faces = mesh
        if len(faces) < 128:
            return support_height(mesh, xy)
        radius = 4.0
        if self.center is None or max(abs(xy[i] - self.center[i]) for i in range(2)) > radius:
            self.center = tuple(xy)
            self.meshes.clear()
        key = id(vertices), id(faces)
        if key not in self.meshes:
            x, y = self.center
            u, v = np.asarray(vertices, dtype=float)[:, :2].T
            # Two barycentric weights may each undershoot zero.
            pad = radius + 2 * SUPPORT_WEIGHT_TOLERANCE * max(np.ptp(u), np.ptp(v))
            codes = (u < x - pad).astype(np.uint8)
            codes |= (u > x + pad).astype(np.uint8) << 1
            codes |= (v < y - pad).astype(np.uint8) << 2
            codes |= (v > y + pad).astype(np.uint8) << 3
            indices = np.asarray(faces, dtype=int)
            a, b, c = indices.T
            # Reject only if all three vertices lie beyond the same side.
            keep = (codes[a] & codes[b] & codes[c]) == 0
            self.meshes[key] = vertices, indices[keep]
        return support_height(self.meshes[key], xy)


def camera_support(anchor, place, eye_height, surfaces, heights=support_height):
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
        for h in heights(surfaces[name], anchor.xy)
    ]
    if not hits and support is None and "tram slab" in surfaces:
        hits = [
            (h, "tram slab") for h in heights(surfaces["tram slab"], anchor.xy)
        ]
    if not hits and support in (None, "street", "sidewalk"):
        contacts = getattr(getattr(surfaces, "support", None), "rail_walk_contacts", ())
        hits = [
            (h, "sidewalk")
            for mesh in contacts
            for h in heights((mesh.vertices, mesh.triangles), anchor.xy)
        ]
    if not hits:
        raise ValueError(f"{place['id']}: no walkable surface under camera")
    z, support = max(hits)
    return z + eye_height, support


def fitted_support(world, anchor, place, heights=support_height):
    if world.coastal_stacks and "support" not in place:
        station = shapely.Point(anchor.xy)
        for stack in world.coastal_stacks:
            if stack.footprint.covers(station):
                place = place | {"support": stack.material}
                break
    return camera_support(anchor, place, world.eye_height_m, world.local, heights)


def overlay_height(world, xy, z, support):
    for overlay in world.walkable_overlays(support):
        hits = support_height(overlay, xy)
        if len(hits):
            z = max(z, hits.max() + world.eye_height_m)
    return z


def resident_eye(world, place, offset_east_north_m, heights=support_height):
    """Fit a local camera step to the same finished surfaces as the starting view."""
    xy = np.asarray(offset_east_north_m, dtype=float)
    if xy.shape != (2,) or not np.isfinite(xy).all() or np.max(np.abs(xy)) > LOCAL_RADIUS_M:
        raise ValueError("Expected finite east and north offsets inside the fitted scene")
    if world.submerged is not None:
        raise ValueError("Underwater travel requires a new water volume")
    anchor = locate_camera(
        place | {"offset_east_north_m": tuple(xy)}, world.eye_height_m, world.source, world.water_plan,
        water_index=getattr(world, "water_index", None),
    )
    z, support = fitted_support(world, anchor, place, heights)
    z = overlay_height(world, xy, z, support)
    if anchor.water is not None and z < anchor.water[0]:
        raise ValueError("Entering water requires a new water volume")
    return np.array([*xy, z]), support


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
