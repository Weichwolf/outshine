"""Join a rising aisle to an indoor parking floor around its ramp well."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import MeshBuffers, add_polygon_cap, index_triangles

from .drive_inlet import DriveInlet
from .drive_profile import DriveProfile, strip_polygon


@dataclass(frozen=True)
class DriveLanding:
    deck: shapely.Polygon
    well: shapely.Polygon
    vertices: np.ndarray
    triangles: np.ndarray
    surface_faces: int


def _closed_slab(deck, ramp, thickness, inlet):
    if inlet is not None:
        ramp = ramp[inlet.section :].copy()
        ramp[:, :, 2] += inlet.seam[:, 2].max() - ramp[0, 0, 2]
        ramp[0] = inlet.seam[[0, -1]]
        ramp[1:, :, 2] += np.pad(
            inlet.lift, (0, len(ramp) - 1 - len(inlet.lift)), mode="edge"
        )[:, None]
    meshes = MeshBuffers()
    top = ramp[-1, 0, 2]
    add_polygon_cap(meshes, "road", deck, lambda xy: top)
    pairs = np.arange(len(ramp) - 1)[:, None] * 2
    faces = (pairs + [0, 2, 1, 2, 3, 1]).reshape(-1, 3)
    if inlet is not None:
        # Split the first triangle at every change of slope on the approach.
        apex = len(inlet.seam)
        fan = np.arange(apex - 1)
        meshes.add(
            "road",
            np.vstack([inlet.seam, ramp[1, 0]]),
            np.column_stack([fan, np.full_like(fan, apex), fan + 1]),
        )
        faces = faces[1:]
    meshes.add("road", ramp.reshape(-1, 3), faces)
    meshes.pack()
    vertices, triangles = index_triangles(*meshes["road"])
    # Only the outer ring and well need fascias. The shared ramp lip is internal.
    edges = triangles[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    _, first, count = np.unique(
        np.sort(edges, axis=1), axis=0, return_index=True, return_counts=True
    )
    boundary = edges[first[count == 1]]
    n = len(vertices)
    a, b = boundary.T
    sides = np.column_stack((b, a, a + n, b, a + n, b + n)).reshape(-1, 3)
    return (
        np.vstack((vertices, vertices - [0, 0, thickness])),
        np.vstack((triangles, triangles[:, ::-1] + n, sides)),
        len(triangles),
    )


def fit_landing(
    building,
    profile: DriveProfile,
    exit_axis,
    *,
    thickness,
    headroom,
    inlet: DriveInlet | None = None,
):
    """Preserve the courtyard and support the whole upper aisle to its indoor end."""
    if not (
        thickness > 0 and headroom > 0 and np.isfinite([thickness, headroom]).all()
    ):
        raise ValueError("positive finite headroom and slab thickness required")
    edges = profile.sections
    start, stop = profile.lower_end, profile.upper_start
    if edges[-1, 0, 2] - edges[0, 0, 2] < thickness + headroom:
        return None
    if not building.covers(exit_axis) or exit_axis.is_empty:
        return None
    xy = edges[:, :, :2]
    landing = xy[-1]
    if not np.allclose(landing.mean(axis=0), exit_axis.coords[0], rtol=0, atol=1e-6):
        return None
    half_width = np.linalg.norm(landing[1] - landing[0]) / 2
    well = strip_polygon(xy[start : stop + 1])
    if not well.is_valid or not building.contains_properly(well):
        return None
    upper = strip_polygon(xy[stop:])
    aisle = exit_axis.buffer(half_width, cap_style="flat")
    support = upper.union(aisle)
    if support.intersection(well).area > 0:
        return None
    # Allow the aisle to cantilever over a courtyard edge without sealing
    # the opening, splitting it or consuming its centre.
    deck = building.union(support).difference(well)
    if (
        deck.geom_type != "Polygon"
        or len(deck.interiors) != len(building.interiors) + 1
    ):
        return None
    for ring in building.interiors:
        void = shapely.Polygon(ring).difference(support)
        if (
            void.is_empty
            or void.geom_type != "Polygon"
            or not void.contains(shapely.Polygon(ring).representative_point())
        ):
            return None
    return DriveLanding(
        deck, well, *_closed_slab(deck, edges[: stop + 1], thickness, inlet)
    )
